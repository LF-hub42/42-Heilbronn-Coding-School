"""Integration and error-path tests for the non-executing CLI pipeline."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import __main__ as cli
from src.constrained_decoding import DecodingExhaustedError
from src.models import (
    FunctionCallResult,
    FunctionDefinition,
    FunctionDefinitionError,
    ParameterValidationError,
    load_function_definitions,
    validate_parameters,
)
from src.vocab import VocabularyError


class CliTests(unittest.TestCase):
    """Exercise real input, validation and output around model boundaries."""

    def setUp(self) -> None:
        """Prepare isolated input and output files."""
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.functions = self.root / "functions.json"
        self.requests = self.root / "requests.json"
        self.output = self.root / "nested" / "results.json"
        self.definition = {
            "name": "configure_profile",
            "description": "Configure a profile, without executing it.",
            "parameters": {
                "label": {"type": "string"},
                "offset": {"type": "number"},
                "active": {"type": "boolean"},
            },
        }
        self.functions.write_text(json.dumps([self.definition]))
        self.requests.write_text(json.dumps([
            {"prompt": "Configure Ada with offset -7.5 and enable it."},
            {"prompt": "Configure Bob with offset 2 and disable it."},
        ]))
        self.argv = [
            "--functions_definition", str(self.functions),
            "--input", str(self.requests), "--output", str(self.output),
        ]
        self.stderr = io.StringIO()
        self.stdout = io.StringIO()

    def run_cli(self) -> int:
        """Capture the CLI's deterministic status and messages."""
        with contextlib.redirect_stderr(self.stderr):
            with contextlib.redirect_stdout(self.stdout):
                return cli.main(self.argv)

    def test_multiple_requests_preserve_shape_order_and_types(self) -> None:
        """Preserve request order and exact output keys for multiple calls."""
        values = [
            {"label": "Ada", "offset": -7.5, "active": True},
            {"label": "Bob", "offset": 2, "active": False},
        ]
        with patch.object(cli, "load_model") as load:
            with patch.object(
                cli, "select_function_name_constrained",
                return_value="configure_profile",
            ) as select:
                with patch.object(
                    cli, "generate_parameters_object_constrained",
                    side_effect=values,
                ) as generate:
                    self.assertEqual(self.run_cli(), 0)
        load.assert_called_once()
        self.assertEqual(select.call_count, 2)
        self.assertEqual(generate.call_count, 2)
        results = json.loads(self.output.read_text())
        requests = json.loads(self.requests.read_text())
        for index, result in enumerate(results):
            self.assertEqual(set(result), {"prompt", "name", "parameters"})
            self.assertEqual(result["prompt"], requests[index]["prompt"])
            self.assertEqual(result["name"], "configure_profile")
            self.assertEqual(result["parameters"], values[index])
        self.assertEqual(self.stderr.getvalue(), "")

    def test_zero_parameter_function(self) -> None:
        """Serialize empty parameters without parameter-value inference."""
        self.definition["parameters"] = {}
        self.functions.write_text(json.dumps([self.definition]))
        with patch.object(cli, "load_model"):
            with patch.object(
                cli, "select_function_name_constrained",
                return_value="configure_profile",
            ):
                self.assertEqual(self.run_cli(), 0)
        self.assertTrue(all(
            result["parameters"] == {}
            for result in json.loads(self.output.read_text())
        ))

    def test_empty_requests_do_not_load_model(self) -> None:
        """Write an empty result list without loading the model."""
        self.requests.write_text("[]")
        with patch.object(cli, "load_model") as load:
            self.assertEqual(self.run_cli(), 0)
        load.assert_not_called()
        self.assertEqual(json.loads(self.output.read_text()), [])

    def test_invalid_requests_fail_before_model_loading(self) -> None:
        """Reject malformed requests before any model initialization."""
        for content in ("{", "{}", "[{}]", '[{"prompt":7}]',
                        '[{"prompt":"ok","extra":1}]'):
            with self.subTest(content=content):
                self.requests.write_text(content)
                with patch.object(cli, "load_model") as load:
                    self.assertEqual(self.run_cli(), 1)
                load.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_missing_input_is_reported(self) -> None:
        """Report a missing request file without loading the model."""
        self.requests.unlink()
        with patch.object(cli, "load_model") as load:
            self.assertEqual(self.run_cli(), 1)
        load.assert_not_called()
        self.assertIn("Input file not found", self.stderr.getvalue())

    def test_invalid_encoding_is_reported(self) -> None:
        """Report invalid text encoding in either input file."""
        for path in (self.requests, self.functions):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(b"\xff")
                with patch.object(cli, "load_model") as load:
                    self.assertEqual(self.run_cli(), 1)
                load.assert_not_called()
                path.write_bytes(original)

    def test_invalid_definitions_fail_before_model_loading(self) -> None:
        """Reject malformed function definitions before inference."""
        for content in ("{", "{}", "[]", "[{}]",
                        json.dumps([self.definition, self.definition]),
                        '[{"name":"","description":"empty"}]',
                        '[{"name":"bad","description":"bad",'
                        '"parameters":{"x":{"type":"array"}}}]',
                        '[{"name":"bad","description":"bad",'
                        '"parameters":{"x":{"type":"number",'
                        '"enum":[true]}}}]'):
            with self.subTest(content=content):
                self.functions.write_text(content)
                with patch.object(cli, "load_model") as load:
                    self.assertEqual(self.run_cli(), 1)
                load.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_missing_definitions_are_reported(self) -> None:
        """Report unavailable function definitions through the CLI."""
        self.functions.unlink()
        with self.assertRaises(FunctionDefinitionError):
            load_function_definitions(self.functions)
        with patch.object(cli, "load_model") as load:
            self.assertEqual(self.run_cli(), 1)
        load.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_sdk_load_failure(self) -> None:
        """Report SDK initialization failures without a traceback."""
        for error in (
            RuntimeError("model unavailable"),
            ImportError("model unavailable"),
        ):
            with self.subTest(error=error):
                with patch.object(cli, "load_model", side_effect=error):
                    self.assertEqual(self.run_cli(), 1)
        self.assertIn("model unavailable", self.stderr.getvalue())
        self.assertNotIn("Traceback", self.stderr.getvalue())

    def test_decoding_errors_preserve_existing_output(self) -> None:
        """Leave prior results unchanged when request resolution fails."""
        self.output.parent.mkdir()
        self.output.write_text("old results\n")
        for error in (
            DecodingExhaustedError("safety cap"),
            VocabularyError("invalid vocabulary"),
            RuntimeError("inference failed"),
        ):
            with self.subTest(error=error):
                with patch.object(cli, "load_model"):
                    with patch.object(
                        cli, "select_function_name_constrained",
                        side_effect=error,
                    ):
                        self.assertEqual(self.run_cli(), 1)
                self.assertEqual(self.output.read_text(), "old results\n")

    def test_invalid_generated_parameters_are_rejected(self) -> None:
        """Reject incomplete model-generated parameter objects."""
        with patch.object(cli, "load_model"):
            with patch.object(
                cli, "select_function_name_constrained",
                return_value="configure_profile",
            ):
                with patch.object(
                    cli, "generate_parameters_object_constrained",
                    return_value={"label": "Ada"},
                ):
                    self.assertEqual(self.run_cli(), 1)
        self.assertFalse(self.output.exists())
        self.assertIn("Missing required parameter", self.stderr.getvalue())

    def test_output_directory_failure_is_reported(self) -> None:
        """Report an unwritable output location clearly."""
        self.requests.write_text("[]")
        self.output.parent.write_text("not a directory")
        self.assertEqual(self.run_cli(), 1)
        self.assertIn("Could not write output", self.stderr.getvalue())

    def test_serialization_failure_preserves_output(self) -> None:
        """Preserve old results and remove temporary files after failure."""
        self.output.parent.mkdir()
        self.output.write_text("old results")
        result = FunctionCallResult(
            prompt="bad", name="bad", parameters={"value": float("inf")}
        )
        with self.assertRaises(OSError):
            cli.write_results(self.output, [result])
        self.assertEqual(self.output.read_text(), "old results")
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_selection_prompt_uses_dynamic_signatures(self) -> None:
        """Include names and signatures from the supplied definitions."""
        function = FunctionDefinition.model_validate(self.definition)
        prompt = cli.build_function_selection_prompt(
            "Configure me", [function]
        )
        self.assertIn(function.name, prompt)
        self.assertIn(function.signature(), prompt)

    def test_selection_prompt_includes_each_function_description(self) -> None:
        """Give the LLM semantic context even for opaque function names."""
        functions = [
            FunctionDefinition.model_validate({
                "name": "tool_one", "description": "Reverse a string.",
                "parameters": {"value": {"type": "string"}},
            }),
            FunctionDefinition.model_validate({
                "name": "tool_two", "description": "Greet a person.",
                "parameters": {"value": {"type": "string"}},
            }),
        ]
        prompt = cli.build_function_selection_prompt("Greet Ada", functions)
        for function in functions:
            self.assertIn(
                f"- {function.name}: {function.signature()}\n"
                f"  Description: {function.description}",
                prompt,
            )
        self.assertIn("User request:\nGreet Ada", prompt)

    def test_schema_rejects_wrong_names_types_and_enum_values(self) -> None:
        """Enforce parameter names, scalar types and enum constraints."""
        function = FunctionDefinition.model_validate({
            "name": "choose", "description": "Choose a scalar.",
            "parameters": {"value": {"type": "number", "enum": [1, 2]}},
        })
        validate_parameters(function, {"value": 1})
        for parameters in (
            {}, {"wrong": 1}, {"value": 1, "extra": 2},
            {"value": True}, {"value": "1"}, {"value": 3},
            {"value": float("inf")}, {"value": float("nan")},
        ):
            with self.subTest(parameters=parameters):
                with self.assertRaises(ParameterValidationError):
                    validate_parameters(function, parameters)

    def test_subject_default_paths_and_custom_output(self) -> None:
        """Use the required output filename without altering CLI options."""
        arguments = cli.parse_arguments([])
        self.assertEqual(
            arguments.functions_definition,
            Path("data/input/functions_definition.json"),
        )
        self.assertEqual(
            arguments.input, Path("data/input/function_calling_tests.json")
        )
        self.assertEqual(
            arguments.output,
            Path("data/output/function_calls.json"),
        )
        for option in ("--output", "-output"):
            with self.subTest(option=option):
                arguments = cli.parse_arguments([option, str(self.output)])
                self.assertEqual(arguments.output, self.output)


if __name__ == "__main__":
    unittest.main()
