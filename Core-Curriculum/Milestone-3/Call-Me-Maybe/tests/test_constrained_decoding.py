"""Regression tests for model-driven decoding and validated grammar data."""

import json
import unittest
from dataclasses import FrozenInstanceError

from pydantic import ValidationError
from pydantic.dataclasses import is_pydantic_dataclass

from src import constrained_decoding
from src.constrained_decoding import (
    DecodingExhaustedError,
    _TokenTextIndex,
    build_schema_parameters_prompt,
    generate_boolean_constrained,
    generate_parameters_object_constrained,
    select_function_name_constrained,
)
from src.models import (
    FunctionDefinition,
    ParameterRequirement,
    get_parameter_requirements,
    validate_parameters,
)
from src.vocab import Vocabulary


class ScriptedCharacterModel:
    """Minimal public-SDK-shaped model with deterministic character logits."""

    def __init__(
        self, choices: str, invalid_preference: str | None = None
    ) -> None:
        """Prepare scripted logits and a cached character vocabulary."""
        self._choices = iter(choices)
        self._invalid_preference = invalid_preference

        id_to_text = {token_id: chr(token_id) for token_id in range(32, 127)}
        first_char_buckets = {
            text: [token_id] for token_id, text in id_to_text.items()
        }
        constrained_decoding._TOKEN_TEXT_INDEX_CACHE[id(self)] = (
            _TokenTextIndex(
                id_to_text=id_to_text,
                first_char_buckets=first_char_buckets,
                eos_token_id=0,
            )
        )

    def encode(self, text: str) -> list[list[int]]:
        """Return character ids in the SDK's batch-shaped format."""
        return [[ord(character) for character in text]]

    def decode(self, ids: list[int]) -> str:
        """Decode character ids without loading a tokenizer."""
        return "".join(chr(token_id) for token_id in ids)

    def get_logits_from_input_ids(self, input_ids: list[int]) -> list[float]:
        """Prefer the scripted token while exposing an invalid alternative."""
        del input_ids
        logits = [-100.0] * 128
        if self._invalid_preference is not None:
            logits[ord(self._invalid_preference)] = 100.0
        try:
            logits[ord(next(self._choices))] = 90.0
        except StopIteration as exc:
            raise AssertionError(
                "Decoder requested an unexpected model choice"
            ) from exc
        return logits

    def get_path_to_vocab_file(self) -> str:
        """Reject unexpected vocabulary loading in a cached-model test."""
        raise AssertionError("Character vocabulary is already cached")

    def get_path_to_merges_file(self) -> str:
        """Reject unexpected BPE-file loading in a character-model test."""
        raise AssertionError("Character vocabulary needs no merge file")

    def get_path_to_tokenizer_file(self) -> str:
        """Reject unexpected tokenizer loading in a cached-model test."""
        raise AssertionError("Character vocabulary is already cached")


def parameter(name: str, type_name: str) -> ParameterRequirement:
    """Build a typed parameter requirement for a scalar grammar test."""
    return ParameterRequirement(name=name, type=type_name)


class ScriptedTokenModel(ScriptedCharacterModel):
    """Expose fused tokens with escaped quotes as the fallback continuation."""

    def __init__(
        self, choices: list[str], invalid_preference: str | None = None,
    ) -> None:
        """Index whole-token choices alongside the character vocabulary."""
        super().__init__("")
        token_index = constrained_decoding._TOKEN_TEXT_INDEX_CACHE[id(self)]
        token_ids = {
            text: token_id
            for token_id, text in token_index.id_to_text.items()
        }
        texts = [*choices, '\\"']
        if invalid_preference is not None:
            texts.append(invalid_preference)
        for text in texts:
            if text not in token_ids:
                token_id = 128 + len(token_ids)
                token_ids[text] = token_id
                token_index.id_to_text[token_id] = text
                token_index.first_char_buckets.setdefault(
                    text[0], []
                ).append(token_id)
        self._token_choices = iter(token_ids[text] for text in choices)
        self._preferred_token = (
            token_ids[invalid_preference]
            if invalid_preference is not None else None
        )
        self._escape_token = token_ids['\\"']
        self._logits_size = max(token_ids.values()) + 1
        self.contexts: list[list[int]] = []

    def get_logits_from_input_ids(self, input_ids: list[int]) -> list[float]:
        """Rank fused completion above escape continuation and a bare quote."""
        self.contexts.append(input_ids.copy())
        logits = [-100.0] * self._logits_size
        logits[ord('"')] = 70.0
        logits[self._escape_token] = 80.0
        logits[next(self._token_choices)] = 90.0
        if self._preferred_token is not None:
            logits[self._preferred_token] = 100.0
        return logits


class DataclassValidationTests(unittest.TestCase):
    """Verify Pydantic validation while preserving dataclass behavior."""

    def test_all_data_dataclasses_use_pydantic(self) -> None:
        """Ensure all three application data dataclasses are validated."""
        for cls in (
            Vocabulary, _TokenTextIndex, constrained_decoding._ClosingState
        ):
            self.assertTrue(is_pydantic_dataclass(cls))

    def test_vocabulary_preserves_defaults_lookup_and_mutability(self) -> None:
        """Keep positional construction and independent mutable defaults."""
        first = Vocabulary({"a": 1}, {1: "a"})
        second = Vocabulary({}, {})
        first.special_tokens[2] = "<special>"
        self.assertEqual(first.size, 1)
        self.assertEqual(first.get_token(1), "a")
        self.assertEqual(first.get_token(2), "<special>")
        self.assertIsNone(first.get_token(3))
        self.assertEqual(second.special_tokens, {})
        self.assertEqual(second.merges, [])

    def test_invalid_fields_are_rejected_without_coercion(self) -> None:
        """Reject incompatible field types rather than silently converting."""
        for cls, arguments in (
            (Vocabulary, ("invalid", {})),
            (_TokenTextIndex, ({}, {}, "0")),
            (constrained_decoding._ClosingState, ("1",)),
        ):
            with self.subTest(cls=cls):
                with self.assertRaises(ValidationError):
                    cls(*arguments)

    def test_grammar_state_remains_frozen_and_hashable(self) -> None:
        """Keep positional state construction, equality and immutability."""
        state = constrained_decoding._ClosingState(1)
        self.assertEqual(
            {state: "closed"}[constrained_decoding._ClosingState(1)], "closed"
        )
        with self.assertRaises(FrozenInstanceError):
            setattr(state, "index", 2)
        index = _TokenTextIndex({}, {}, 0)
        with self.assertRaises(FrozenInstanceError):
            setattr(index, "eos_token_id", 1)


class BoundaryMergeModel(ScriptedCharacterModel):
    """Simulate BPE merges across function and forced-quote boundaries."""

    def __init__(self, choices: str) -> None:
        """Record every model context while using character logits."""
        super().__init__(choices)
        self.contexts: list[str] = []
        self.merges = {":f": 128, ' "': 129}

    def encode(self, text: str) -> list[list[int]]:
        """Merge selected pairs when they occur in jointly encoded text."""
        ids: list[int] = []
        index = 0
        while index < len(text):
            pair = text[index:index + 2]
            if pair in self.merges:
                ids.append(self.merges[pair])
                index += 2
            else:
                ids.append(ord(text[index]))
                index += 1
        return [ids]

    def decode(self, ids: list[int]) -> str:
        """Recover text from characters and merged tokens."""
        merged_text = {
            token_id: text for text, token_id in self.merges.items()
        }
        return "".join(
            merged_text[token_id] if token_id in merged_text else chr(token_id)
            for token_id in ids
        )

    def get_logits_from_input_ids(self, input_ids: list[int]) -> list[float]:
        """Capture the actual decoding context before returning logits."""
        self.contexts.append(self.decode(input_ids))
        return super().get_logits_from_input_ids(input_ids)


class FunctionSelectionTests(unittest.TestCase):
    """Verify model-driven choices and append-only token contexts."""

    def test_shorter_prefix_name_can_terminate(self) -> None:
        """Allow the model to finish a name rather than extend its prefix."""
        for names in (["fn", "fn_long"], ["fn_long", "fn"]):
            with self.subTest(names=names):
                model = ScriptedCharacterModel("fn\n")
                self.assertEqual(
                    select_function_name_constrained(
                        model, "Function:", names
                    ),
                    "fn",
                )

    def test_longer_prefix_name_remains_selectable(self) -> None:
        """Allow continuation instead of forcing the shortest candidate."""
        model = ScriptedCharacterModel("fn_long\n")
        self.assertEqual(
            select_function_name_constrained(
                model, "Function:", ["fn", "fn_long"]
            ),
            "fn_long",
        )

    def test_unrelated_names_and_invalid_tokens(self) -> None:
        """Preserve ordinary selection and mask undeclared continuations."""
        model = ScriptedCharacterModel("other\n", invalid_preference="!")
        self.assertEqual(
            select_function_name_constrained(
                model, "Function:", ["fn", "other"]
            ),
            "other",
        )

    def test_selection_can_finish_at_exact_step_limit(self) -> None:
        """Count the terminating token within the explicit step budget."""
        self.assertEqual(
            select_function_name_constrained(
                ScriptedCharacterModel("fn\n"), "Function:",
                ["fn", "fn_long"], max_steps=3,
            ),
            "fn",
        )
        with self.assertRaises(DecodingExhaustedError):
            select_function_name_constrained(
                ScriptedCharacterModel("fn"), "Function:",
                ["fn", "fn_long"], max_steps=2,
            )

    def test_boundary_merge_does_not_duplicate_prompt_suffix(self) -> None:
        """Keep the prompt intact when joint encoding merges its last token."""
        model = BoundaryMergeModel("fn\n")
        prompt = "Function:"
        prompt_ids = constrained_decoding.encode_to_ids(model, prompt)
        continuations = constrained_decoding.tokenize_candidates(
            model, prompt, prompt_ids, ["fn"]
        )
        self.assertEqual(
            model.decode(prompt_ids + continuations["fn"]), prompt + "fn"
        )
        self.assertEqual(
            select_function_name_constrained(model, prompt, ["fn", "other"]),
            "fn",
        )
        self.assertEqual(
            model.contexts, [prompt, prompt + "f", prompt + "fn"]
        )

    def test_forced_string_quote_preserves_prompt_context(self) -> None:
        """Apply the same boundary fix to deterministic scalar prefixes."""
        model = BoundaryMergeModel('"')
        literal = constrained_decoding._generate_json_string_literal(
            model, "Value: ", max_chars=10
        )
        self.assertEqual(literal, '""')
        self.assertEqual(model.contexts, ['Value: "'])


class BooleanDecodingTests(unittest.TestCase):
    """Exercise closed boolean choices and explicit step budgets."""

    def test_false_can_use_five_single_character_tokens(self) -> None:
        """Decode false even when the tokenizer uses five tokens."""
        model = ScriptedCharacterModel("false")

        self.assertFalse(generate_boolean_constrained(model, "Value:"))

    def test_explicit_step_limit_is_still_enforced(self) -> None:
        """Report failure when the boolean does not fit the step budget."""
        model = ScriptedCharacterModel("fals")

        with self.assertRaises(DecodingExhaustedError):
            generate_boolean_constrained(model, "Value:", max_steps=4)


class ParametersObjectDecodingTests(unittest.TestCase):
    """Validate typed parameter objects and grammar constraints."""

    def test_fused_string_delimiters_and_json_whitespace(self) -> None:
        """Consume comma/brace suffixes once, including fused whitespace."""
        for whitespace in ("", " ", "\t", "\r", "\n", " \t\r\n"):
            with self.subTest(whitespace=repr(whitespace)):
                model = ScriptedTokenModel([
                    'Programming is fun",' + whitespace,
                    '[aeiou]",' + whitespace,
                    '*"}' + whitespace,
                ])
                result = generate_parameters_object_constrained(
                    model,
                    "Replace all vowels in 'Programming is fun' "
                    "with asterisks",
                    "fn_substitute_string_with_regex",
                    [
                        parameter("source_string", "string"),
                        parameter("regex", "string"),
                        parameter("replacement", "string"),
                    ],
                )
                self.assertEqual(result, {
                    "source_string": "Programming is fun",
                    "regex": "[aeiou]",
                    "replacement": "*",
                })
                self.assertTrue(model.decode(model.contexts[2]).endswith(
                    'Output: {"source_string": "Programming is fun", '
                    '"regex": "[aeiou]", "replacement": "'
                ))

    def test_schema_prompt_describes_function_once_with_copy_hint(
        self,
    ) -> None:
        """Describe the whole schema and the copy rule in a single prompt."""
        prompt = build_schema_parameters_prompt(
            "Greet shrek",
            "fn_greet",
            "Greet a person.",
            [parameter("name", "string"), parameter("times", "integer")],
        )
        self.assertTrue(prompt.startswith(
            "Function: fn_greet\nDescription: Greet a person.\n"
            "Parameters:\n- name (string)\n- times (integer)\n\n"
            "User request:\nGreet shrek\n\n"
        ))
        self.assertIn("copy it as written", prompt)
        self.assertIn("inferred from the request instead", prompt)
        self.assertTrue(prompt.endswith("Output: "))

    def test_schema_prompt_omits_empty_description(self) -> None:
        """Skip the description line when the function declares none."""
        prompt = build_schema_parameters_prompt(
            "Go", "fn_go", "", [parameter("a", "number")]
        )
        self.assertNotIn("Description:", prompt)

    def test_every_parameter_shares_one_schema_prompt(self) -> None:
        """Decode all values in one growing context, not per-parameter ones."""
        model = ScriptedTokenModel(['x",', 'y"}'])
        generate_parameters_object_constrained(
            model, "Do it", "fn_two",
            [parameter("p", "string"), parameter("q", "string")],
            function_description="Two strings.",
        )
        schema = build_schema_parameters_prompt(
            "Do it", "fn_two", "Two strings.",
            [parameter("p", "string"), parameter("q", "string")],
        )
        for context in model.contexts:
            self.assertTrue(model.decode(context).startswith(schema + "{"))

    def test_fused_closure_beats_escaped_quote_runaway(self) -> None:
        """Keep the real completion token rather than repeating escapes."""
        model = ScriptedTokenModel(["*"] + ['"}'] * 200)
        result = generate_parameters_object_constrained(
            model, "Use an asterisk.", "replace",
            [parameter("replacement", "string")],
        )
        self.assertEqual(result, {"replacement": "*"})

    def test_fused_endings_reject_wrong_delimiter(self) -> None:
        """Mask the wrong boundary without losing valid fused endings."""
        for delimiter, wrong in ((",", "}"), ("}", ",")):
            for whitespace in ("", "\n", " \t\r\n"):
                with self.subTest(
                    delimiter=delimiter, whitespace=repr(whitespace)
                ):
                    model = ScriptedTokenModel(
                        ["value", '"' + delimiter + whitespace],
                        invalid_preference='"' + wrong + whitespace,
                    )
                    literal = (
                        constrained_decoding._generate_json_string_literal(
                            model, "Value: ", max_chars=200,
                            closing_text=delimiter,
                        )
                    )
                    self.assertEqual(literal, '"value"')
                    self.assertEqual(len(model.contexts), 2)

    def test_repeated_regex_content_exhausts_with_valid_stops_available(
        self,
    ) -> None:
        """Keep the cap when model logits prefer content over valid closure."""
        source = "The cat sat on the mat with another cat"
        model = ScriptedTokenModel(
            [source + '",'] + ["cat", ".*"] * 40,
            invalid_preference='"}\n',
        )
        with self.assertRaisesRegex(
            DecodingExhaustedError,
            "Scalar generation exceeded 200 characters without completing",
        ):
            generate_parameters_object_constrained(
                model,
                "Substitute the word 'cat' with 'dog' in " + repr(source),
                "fn_substitute_string_with_regex",
                [
                    parameter("source_string", "string"),
                    parameter("regex", "string"),
                    parameter("replacement", "string"),
                ],
            )
        self.assertEqual(len(model.contexts), 81)

    def test_escaped_quotes_and_backslashes_before_fused_closure(self) -> None:
        """Only an unescaped quote starts the structural suffix."""
        model = ScriptedTokenModel(['a\\"b\\\\c",', 'done"}'])
        result = generate_parameters_object_constrained(
            model, "Use two labels.", "configure",
            [parameter("first", "string"), parameter("second", "string")],
        )
        self.assertEqual(result, {"first": 'a"b\\c', "second": "done"})
        model = ScriptedTokenModel(['\\"}', 'end"}'])
        result = generate_parameters_object_constrained(
            model, "Use a label.", "configure",
            [parameter("label", "string")],
        )
        self.assertEqual(result, {"label": '"}end'})

    def test_invalid_fused_string_suffixes_are_masked(self) -> None:
        """Reject wrong delimiters, extra content and invalid whitespace."""
        for suffix in (
            '",', '"}x', '"}}', '"},', '"}\nnext', '"}\v', '"}\u00a0',
            '"\n}',
        ):
            with self.subTest(suffix=repr(suffix)):
                model = ScriptedTokenModel(
                    ["ok", '"'], invalid_preference=suffix
                )
                result = generate_parameters_object_constrained(
                    model, "Use ok.", "configure",
                    [parameter("label", "string")],
                )
                self.assertEqual(result, {"label": "ok"})
        model = ScriptedTokenModel(["safe", '"'], invalid_preference='"}')
        self.assertEqual(
            constrained_decoding._generate_json_string_literal(
                model, "Value: ", max_chars=200, closing_text=","
            ),
            '"safe"',
        )

    def test_standalone_string_rejects_fused_object_suffix(self) -> None:
        """Leave standalone scalar-string termination unchanged."""
        model = ScriptedTokenModel(
            ["safe", '"'], invalid_preference='"}\n'
        )
        self.assertEqual(
            constrained_decoding._generate_json_string_literal(
                model, "Value: ", max_chars=200
            ),
            '"safe"',
        )

    def test_zero_parameter_function_returns_empty_object(self) -> None:
        """Avoid inference for a function without parameters."""
        model = ScriptedCharacterModel("")

        result = generate_parameters_object_constrained(
            model, "Check the service.", "check_service", []
        )

        self.assertEqual(result, {})

    def test_multiple_numbers_preserve_order_sign_and_decimal(self) -> None:
        """Preserve parameter order and exact numeric literals."""
        model = ScriptedCharacterModel("-7.5,3}")
        requirements = [
            parameter("offset", "number"),
            parameter("scale", "number"),
        ]

        result = generate_parameters_object_constrained(
            model,
            "Set offset to -7.5 and scale to 3.",
            "configure",
            requirements,
        )

        self.assertEqual(result, {"offset": -7.5, "scale": 3})
        self.assertEqual(list(result), ["offset", "scale"])

    def test_empty_string_is_supported(self) -> None:
        """Accept an immediately closed empty JSON string."""
        model = ScriptedCharacterModel('"')

        result = generate_parameters_object_constrained(
            model,
            "Use an empty label.",
            "set_label",
            [parameter("label", "string")],
        )

        self.assertEqual(result, {"label": ""})

    def test_string_escaping_is_parsed_to_the_runtime_value(self) -> None:
        """Decode escaped quotes and backslashes into their runtime value."""
        model = ScriptedCharacterModel('a\\\\\\"b"')

        result = generate_parameters_object_constrained(
            model,
            'Use the label a\\"b.',
            "set_label",
            [parameter("label", "string")],
        )

        self.assertEqual(result, {"label": 'a\\"b'})

    def test_mixed_schema_returns_json_compatible_typed_values(self) -> None:
        """Generate a schema-valid object with mixed scalar types."""
        model = ScriptedCharacterModel('Ada"-0.25,false')
        function = FunctionDefinition.model_validate(
            {
                "name": "configure",
                "description": "Configure a profile.",
                "parameters": {
                    "name": {"type": "string"},
                    "threshold": {"type": "number"},
                    "enabled": {"type": "boolean"},
                },
            }
        )

        result = generate_parameters_object_constrained(
            model,
            "Configure Ada with threshold -0.25 and disable it.",
            function.name,
            get_parameter_requirements(function),
        )

        validate_parameters(function, result)
        self.assertEqual(
            result, {"name": "Ada", "threshold": -0.25, "enabled": False}
        )
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_invalid_model_continuation_is_masked(self) -> None:
        """Exclude a preferred raw control character from a JSON string."""
        model = ScriptedCharacterModel('"', invalid_preference="\n")

        result = generate_parameters_object_constrained(
            model,
            "Use an empty label.",
            "set_label",
            [parameter("label", "string")],
        )

        self.assertEqual(result, {"label": ""})

    def test_fused_token_within_character_budget(self) -> None:
        """Allow fused tokens that fit the remaining character budget."""
        model = ScriptedTokenModel(["ab", 'c"'])

        literal = constrained_decoding._generate_json_string_literal(
            model, "Value: ", max_chars=5
        )

        self.assertEqual(literal, '"abc"')

    def test_fused_terminal_token_at_character_limit(self) -> None:
        """Allow a terminal token that exactly fills the character cap."""
        model = ScriptedTokenModel(['ab"'])

        literal = constrained_decoding._generate_json_string_literal(
            model, "Value: ", max_chars=3
        )

        self.assertEqual(literal, '"ab"')

    def test_fused_token_over_character_limit_is_rejected(self) -> None:
        """Reject an overlong token when a shorter option fits."""
        model = ScriptedTokenModel(['ab"'])

        literal = constrained_decoding._generate_json_string_literal(
            model, "Value: ", max_chars=1
        )

        self.assertEqual(literal, '""')

    def test_overlong_only_continuation_fails_closed(self) -> None:
        """Fail closed when every grammar-valid token exceeds the cap."""
        model = ScriptedTokenModel(['abc"'])
        self.addCleanup(
            constrained_decoding._TOKEN_TEXT_INDEX_CACHE.pop, id(model), None
        )
        token_index = constrained_decoding._TOKEN_TEXT_INDEX_CACHE[id(model)]
        token_id = next(
            token_id
            for token_id, text in token_index.id_to_text.items()
            if text == 'abc"'
        )
        token_index.id_to_text.clear()
        token_index.id_to_text[token_id] = 'abc"'
        token_index.first_char_buckets.clear()
        token_index.first_char_buckets["a"] = [token_id]

        with self.assertRaises(DecodingExhaustedError):
            constrained_decoding._generate_json_string_literal(
                model, "Value: ", max_chars=2
            )

        self.assertEqual(model.contexts, [])

    def test_string_safety_cap_reports_incomplete_generation(self) -> None:
        """Reject unfinished strings rather than returning partial values."""
        model = ScriptedCharacterModel("aaaaa")

        with self.assertRaises(DecodingExhaustedError):
            generate_parameters_object_constrained(
                model,
                "Use a long label.",
                "set_label",
                [parameter("label", "string")],
                max_chars=3,
            )

    def test_integer_grammar_masks_decimal_point(self) -> None:
        """Prevent decimal continuation for integer parameters."""
        model = ScriptedCharacterModel("12}", invalid_preference=".")

        result = generate_parameters_object_constrained(
            model, "Use count 12.", "set_count",
            [parameter("count", "integer")],
        )

        self.assertEqual(result, {"count": 12})

    def test_enum_masks_non_declared_values(self) -> None:
        """Restrict model choices to the declared enumeration."""
        model = ScriptedCharacterModel('"blue"}', invalid_preference="x")
        requirement = ParameterRequirement(
            name="color", type="string", enum=["blue", "red"]
        )

        result = generate_parameters_object_constrained(
            model, "Choose blue.", "paint", [requirement]
        )

        self.assertEqual(result, {"color": "blue"})

    def test_numeric_enum_can_choose_shorter_prefix(self) -> None:
        """Allow shorter numeric values in prefix-sharing enumerations."""
        model = ScriptedCharacterModel("1}", invalid_preference="x")
        requirement = ParameterRequirement(
            name="level", type="number", enum=[1, 12]
        )

        result = generate_parameters_object_constrained(
            model, "Choose level 1.", "set_level", [requirement]
        )

        self.assertEqual(result, {"level": 1})


if __name__ == "__main__":
    unittest.main()
