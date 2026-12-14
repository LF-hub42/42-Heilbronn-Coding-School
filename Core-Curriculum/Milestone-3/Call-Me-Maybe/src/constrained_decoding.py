# ABOUTME: Prefix-constrained, logits-driven decoder that picks exactly one
# ABOUTME: function name or parameter scalar value from a dynamic grammar.

"""Constrained decoding of a function name and (now) scalar parameter values.

The decoder performs prefix-constrained, token-by-token greedy generation:
at every step only token ids that can still continue at least one surviving
candidate (function name, "true"/"false", or a JSON string/number grammar
state) are considered, and the model's own next-token logits (restricted to
those ids, via the public ``Small_LLM_Model`` SDK) pick the next token. The
LLM therefore always decides between the currently valid alternatives; no
keyword/heuristic/string-similarity/regex-on-the-prompt selection is ever
used to pick a final value.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import (
    Any, Callable, Mapping, Optional, Protocol, Sequence, cast,
)

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from .models import ParameterRequirement
from .vocab import load_vocabulary


class LLMModel(Protocol):
    """Describe the public SDK operations required by constrained decoding."""

    def encode(self, text: str) -> Any:
        """Return SDK tensor ids or equivalent batch-shaped test ids."""
        ...

    def decode(self, ids: list[int]) -> str:
        """Decode token ids through the public tokenizer interface."""
        ...

    def get_logits_from_input_ids(self, input_ids: list[int]) -> list[float]:
        """Return next-token logits for the given context."""
        ...

    def get_path_to_vocab_file(self) -> str:
        """Return the vocabulary JSON path."""
        ...

    def get_path_to_merges_file(self) -> str:
        """Return the BPE merge-rules path."""
        ...

    def get_path_to_tokenizer_file(self) -> str:
        """Return the tokenizer metadata path."""
        ...


class ConstrainedDecodingError(Exception):
    """Base class for all constrained function-name decoding failures."""


class InvalidFunctionNameListError(ConstrainedDecodingError):
    """Raised when function-name candidates are empty or duplicated."""


class CandidateTokenizationError(ConstrainedDecodingError):
    """Raised when a candidate has no usable token continuation."""


class AmbiguousCandidatesError(ConstrainedDecodingError):
    """Raised when two or more candidates tokenize to an identical sequence."""


class UnexpectedLogitsError(ConstrainedDecodingError):
    """Raised when the model's logits do not cover an allowed next token id."""


class UnsupportedParameterTypeError(ConstrainedDecodingError):
    """Raised when a parameter type has no supported scalar grammar."""


class ScalarValidationError(ConstrainedDecodingError):
    """Raised when a generated scalar literal fails final JSON validation."""


class DecodingExhaustedError(ConstrainedDecodingError):
    """Raised when generation exceeds the maximum number of allowed steps."""


def _to_id_list(sequence: object) -> list[int]:
    """Normalize a 1-D tensor-like or list of ids into a plain ``list[int]``.

    Accepts anything exposing ``.tolist()`` (e.g. a ``torch.Tensor`` row, as
    returned by the SDK's public ``encode``) or a plain iterable of
    integers. Torch itself is never imported here.
    """
    if hasattr(sequence, "tolist"):
        sequence = sequence.tolist()
    if not isinstance(sequence, Iterable):
        raise TypeError("Encoded token ids must be an iterable sequence.")
    return [int(cast(Any, token_id)) for token_id in sequence]


def encode_to_ids(model: LLMModel, text: str) -> list[int]:
    """Encode ``text`` into a flat ``list[int]`` using the public ``encode``.

    ``Small_LLM_Model.encode`` returns a 2-D, batch-size-1 sequence; this
    takes the first (only) row and normalizes it via :func:`_to_id_list`.
    """
    encoded = model.encode(text)
    return _to_id_list(encoded[0])


def _candidate_continuation_ids(
    model: LLMModel,
    prompt: str,
    prompt_ids: list[int],
    name: str,
) -> list[int]:
    """Derive the token ids that continue ``prompt`` with ``name`` appended.

    Reuse joint tokenization only when it preserves all prompt ids.
    A BPE merge across the boundary would replace the prompt's last token,
    which append-only generation cannot do. In that case encode only the
    continuation: it may be a noncanonical tokenization of the combined
    text, but it does not repeat or rewrite any part of the fixed prompt.
    """
    joint_ids = encode_to_ids(model, prompt + name)
    if joint_ids[:len(prompt_ids)] == prompt_ids:
        return joint_ids[len(prompt_ids):]
    return encode_to_ids(model, name)


def tokenize_candidates(
    model: LLMModel,
    prompt: str,
    prompt_ids: list[int],
    function_names: list[str],
) -> dict[str, list[int]]:
    """Tokenize every candidate name relative to the exact prompt boundary.

    Args:
        model: Loaded SDK model, used only through its public ``encode``.
        prompt: The exact prompt text generation will continue from.
        prompt_ids: ``encode_to_ids(model, prompt)``, precomputed once.
        function_names: Candidate function names (expected to already be
            validated as non-empty and duplicate-free by the caller).

    Returns:
        A mapping of function name to its non-empty continuation token ids.

    Raises:
        CandidateTokenizationError: A candidate name tokenizes to an empty
            continuation (indistinguishable from the prompt itself).
    """
    continuations: dict[str, list[int]] = {}
    for name in function_names:
        continuation = _candidate_continuation_ids(
            model, prompt, prompt_ids, name
        )
        if not continuation:
            raise CandidateTokenizationError(
                f"Candidate function name {name!r} tokenizes to an empty "
                "continuation relative to the prompt boundary."
            )
        continuations[name] = continuation
    return continuations


def _validate_function_names(function_names: list[str]) -> None:
    """Reject an empty or duplicate-containing candidate list up front."""
    if not function_names:
        raise InvalidFunctionNameListError(
            "No candidate function names were supplied."
        )

    seen: set[str] = set()
    duplicates: set[str] = set()
    for name in function_names:
        if name in seen:
            duplicates.add(name)
        seen.add(name)

    if duplicates:
        raise InvalidFunctionNameListError(
            f"Duplicate candidate function name(s): {sorted(duplicates)}"
        )


def _select_from_candidates(
    model: LLMModel,
    prompt: str,
    candidates: list[str],
    max_steps: int,
) -> str:
    """Choose one candidate via prefix-constrained, logit-driven decoding.

    Shared core used both for function-name selection and for closed-set
    scalar grammars (e.g. JSON booleans: ``["true", "false"]``). At every
    step, only token ids that can still continue at least one surviving
    candidate are allowed; the model's own logits (restricted to those ids)
    select the next token. Callers must include a completion delimiter for
    candidates that can prefix one another, so finishing a shorter value
    competes with extending it through the model's logits. Function names
    use a newline; enumerated values include their JSON closing delimiter.
    A completed sequence is accepted only when it is the sole survivor.

    Raises:
        CandidateTokenizationError: A candidate has an empty continuation
            relative to the prompt boundary.
        AmbiguousCandidatesError: Two or more candidates share an identical
            token sequence and cannot be disambiguated by further decoding.
        UnexpectedLogitsError: The logits returned by the model do not
            cover an allowed token id.
        DecodingExhaustedError: Generation exceeded ``max_steps`` without
            resolving to exactly one candidate.
    """
    prompt_ids = encode_to_ids(model, prompt)
    continuations = tokenize_candidates(model, prompt, prompt_ids, candidates)

    candidate_names = list(continuations.keys())
    candidate_seqs = [continuations[name] for name in candidate_names]

    generated: list[int] = []

    for step_index in range(max_steps + 1):
        survivors = [
            index
            for index, seq in enumerate(candidate_seqs)
            if seq[: len(generated)] == generated
        ]

        if not survivors:
            raise ConstrainedDecodingError(
                "No surviving candidate matches the generated token prefix; "
                "this indicates inconsistent candidate tokenization."
            )

        if (
            len(survivors) == 1
            and len(candidate_seqs[survivors[0]]) == len(generated)
        ):
            return candidate_names[survivors[0]]

        if step_index == max_steps:
            break

        pending = [
            index for index in survivors
            if len(candidate_seqs[index]) > len(generated)
        ]

        if not pending:
            # Every surviving candidate is already "complete" at this
            # length, yet more than one remains: they tokenize identically.
            completed_names = [candidate_names[index] for index in survivors]
            raise AmbiguousCandidatesError(
                "Multiple candidates tokenize identically and cannot be "
                f"disambiguated: {completed_names}"
            )

        allowed_next_ids = sorted(
            {candidate_seqs[index][len(generated)] for index in pending}
        )

        logits = model.get_logits_from_input_ids(prompt_ids + generated)

        if any(
            token_id < 0 or token_id >= len(logits)
            for token_id in allowed_next_ids
        ):
            raise UnexpectedLogitsError(
                "Model logits do not cover one of the allowed next token ids "
                f"(logits length={len(logits)}, allowed={allowed_next_ids})."
            )

        # Equivalent to masking all disallowed logits to -inf and taking the
        # argmax: plain Python indexing/max over only the allowed ids.
        chosen_token_id = max(
            allowed_next_ids, key=lambda token_id: logits[token_id]
        )
        generated.append(chosen_token_id)

    raise DecodingExhaustedError(
        f"Constrained decoding did not resolve to a single candidate within "
        f"{max_steps} steps."
    )


def select_function_name_constrained(
    model: LLMModel,
    prompt: str,
    function_names: list[str],
    max_steps: int = 64,
) -> str:
    """Choose one function name via constrained, logit-driven decoding.

    Each candidate includes a newline completion delimiter. The model can
    therefore finish a shorter name or continue to a longer name sharing
    its prefix. The delimiter is removed from the returned function name.

    Args:
        model: Loaded SDK model.
        prompt: Prompt the model continues from to produce the function name.
        function_names: Dynamically loaded, non-empty, duplicate-free list
            of valid function names.
        max_steps: Hard safety cap, including the completion delimiter.

    Returns:
        One of the supplied ``function_names``, chosen entirely by the
        model's logits among the currently allowed tokens.

    Raises:
        InvalidFunctionNameListError: ``function_names`` is empty or has
            duplicates.
        CandidateTokenizationError: A candidate name has an empty
            continuation relative to the prompt boundary.
        AmbiguousCandidatesError: Two or more candidates share an identical
            token sequence and cannot be disambiguated by further decoding.
        UnexpectedLogitsError: The logits returned by the model do not
            cover an allowed token id.
        DecodingExhaustedError: Generation exceeded ``max_steps`` without
            resolving to exactly one candidate.
    """
    _validate_function_names(function_names)
    selected = _select_from_candidates(
        model, prompt, [name + "\n" for name in function_names], max_steps
    )
    return selected.removesuffix("\n")


def generate_boolean_constrained(
    model: LLMModel,
    prompt: str,
    max_steps: int = 8,
) -> bool:
    """Generate a JSON boolean (`true`/`false`) via constrained decoding.

    Reuses the same candidate-trie core as function-name selection: the
    model's logits choose between exactly the two literal continuations
    ``"true"`` and ``"false"``; no keyword/heuristic logic is involved.

    Args:
        model: Loaded SDK model.
        prompt: Prompt the model continues from to produce the value.
        max_steps: Hard safety cap on the number of generation steps.

    Returns:
        ``True`` or ``False``, chosen entirely by the model's logits.

    Raises:
        CandidateTokenizationError: A literal has an empty continuation
            relative to the prompt boundary.
        UnexpectedLogitsError: The logits returned by the model do not
            cover an allowed token id.
        DecodingExhaustedError: Generation exceeded ``max_steps`` without
            resolving to exactly one candidate.
    """
    selected = _select_from_candidates(
        model, prompt, ["true", "false"], max_steps
    )
    return selected == "true"


# ---------------------------------------------------------------------------
# Open-ended scalar grammars (JSON string / number literals).
#
# Unlike function-name/boolean selection (a small fixed candidate set),
# strings and numbers are unbounded: there is no finite list of
# continuations to build a trie from. Instead, every base-vocabulary token
# is decoded once (via the public ``model.decode``) into its actual text,
# and at each generation step only tokens whose decoded text keeps a small
# character-level grammar state machine valid are allowed.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, config=ConfigDict(strict=True))
class _TokenTextIndex:
    """Precomputed, decoded text for every base-vocabulary token id.

    Attributes:
        id_to_text: Base-vocabulary token id -> its ``model.decode([id])``
            text (empty/whitespace-only specials excluded).
        first_char_buckets: First character of each token's text -> list of
            token ids starting with it. Used to cheaply skip the vast
            majority of the vocabulary at each grammar step.
        eos_token_id: The model's end-of-text special token id, used as a
            synthetic "stop generating now" signal for grammars (like JSON
            numbers) that have no natural closing character.
    """

    id_to_text: dict[int, str]
    first_char_buckets: dict[str, list[int]]
    eos_token_id: int


_TOKEN_TEXT_INDEX_CACHE: dict[int, _TokenTextIndex] = {}


def _build_token_text_index(model: LLMModel) -> _TokenTextIndex:
    """Decode the full base vocabulary once and locate the end-of-text token.

    Uses only public SDK surface: the file paths from
    ``get_path_to_vocab_file`` / ``get_path_to_merges_file`` /
    ``get_path_to_tokenizer_file`` (already consumed generically by
    :mod:`src.vocab`) to enumerate token ids, and ``model.decode`` — the
    authoritative public decoding behavior — to obtain each token's actual
    text. No private tokenizer/model attribute is ever touched.

    Raises:
        ConstrainedDecodingError: No ``"<|endoftext|>"`` special token could
            be found to serve as the synthetic stop marker.
    """
    vocabulary = load_vocabulary(
        model.get_path_to_vocab_file(),
        model.get_path_to_merges_file(),
        model.get_path_to_tokenizer_file(),
    )

    id_to_text: dict[int, str] = {}
    first_char_buckets: dict[str, list[int]] = {}
    for token_id in vocabulary.id_to_token:
        text = model.decode([token_id])
        if not text:
            continue
        id_to_text[token_id] = text
        first_char_buckets.setdefault(text[0], []).append(token_id)

    eos_token_id = next(
        (
            token_id
            for token_id, content in vocabulary.special_tokens.items()
            if content == "<|endoftext|>"
        ),
        None,
    )
    if eos_token_id is None:
        raise ConstrainedDecodingError(
            "Could not find an '<|endoftext|>' special token to use as the "
            "scalar-generation stop marker."
        )

    return _TokenTextIndex(
        id_to_text=id_to_text,
        first_char_buckets=first_char_buckets,
        eos_token_id=eos_token_id,
    )


def _get_token_text_index(model: LLMModel) -> _TokenTextIndex:
    """Return the (cached) decoded-vocabulary index for ``model``."""
    cache_key = id(model)
    if cache_key not in _TOKEN_TEXT_INDEX_CACHE:
        _TOKEN_TEXT_INDEX_CACHE[cache_key] = _build_token_text_index(model)
    return _TOKEN_TEXT_INDEX_CACHE[cache_key]


# A grammar state is an opaque, hashable value (here always a short str
# label); `step` returns the next state or None if `ch` is invalid there.
_StepFn = Callable[[Any, str], Optional[Any]]
_IsTerminalFn = Callable[[Any], bool]


@dataclass(frozen=True, config=ConfigDict(strict=True))
class _ClosingState:
    """Marks that a structural closing delimiter is being consumed.

    ``index`` is how many characters of the delimiter have been matched so
    far; the state becomes terminal once ``index`` reaches the delimiter's
    full length.
    """

    index: int


def _wrap_grammar_with_closing_delimiter(
    step: _StepFn,
    is_terminal: _IsTerminalFn,
    is_value_complete: _IsTerminalFn,
    closing_text: str,
) -> tuple[_StepFn, _IsTerminalFn, _IsTerminalFn]:
    """Let a fixed structural delimiter terminate an open-ended grammar.

    Without this, a grammar like JSON numbers has no closing character of
    its own, so completion can only be offered as a synthetic end-of-text
    choice competing against further digits - and a small model frequently
    ranks "one more digit" above that synthetic token, never stopping
    naturally (see the JSON number grammar's known termination problem).

    Wrapping the grammar instead exposes the *real* next structural
    character (e.g. the ``"}"`` that would close ``{"value":42}``) as an
    ordinary, genuinely tokenized continuation once the underlying grammar
    reaches a value-complete state. The model's own logits then choose
    between continuing the value or starting the delimiter - exactly like
    any other grammar choice, with no forced cutoff.

    Once the delimiter has started, it is consumed deterministically
    (there is no real alternative mid-delimiter); reaching its final
    character makes the wrapped grammar terminal.

    Args:
        step: The underlying grammar's own transition function.
        is_terminal: The underlying grammar's own hard-terminal predicate.
        is_value_complete: The underlying grammar's own
            "valid value, optionally extendable" predicate.
        closing_text: The literal structural text that may terminate
            generation once a value is complete (e.g. ``"}"``).

    Returns:
        A ``(step, is_terminal, is_value_complete)`` triple with the same
        signatures as the inputs, usable as a drop-in replacement.
    """

    def wrapped_step(state: object, ch: str) -> Optional[object]:
        """Advance either the value grammar or its structural delimiter."""
        if isinstance(state, _ClosingState):
            if (
                state.index < len(closing_text)
                and ch == closing_text[state.index]
            ):
                return _ClosingState(state.index + 1)
            return None
        new_state: object | None = step(state, ch)
        if new_state is not None:
            return new_state
        if is_value_complete(state) and closing_text and ch == closing_text[0]:
            return _ClosingState(1)
        return None

    def wrapped_is_terminal(state: object) -> bool:
        """Check whether the value or closing delimiter is finished."""
        if isinstance(state, _ClosingState):
            return state.index == len(closing_text)
        return is_terminal(state)

    def wrapped_is_value_complete(state: object) -> bool:
        """Check value completion before delimiter consumption starts."""
        if isinstance(state, _ClosingState):
            return False
        return is_value_complete(state)

    return wrapped_step, wrapped_is_terminal, wrapped_is_value_complete


def _simulate_token(
    token_text: str,
    state: object,
    step: _StepFn,
    is_terminal: _IsTerminalFn,
    terminal_suffix: Optional[str] = None,
) -> Optional[tuple]:
    """Apply a whole token's text to a grammar state.

    A token is atomic: it is either fully consumed or not used at all, so a
    terminal state (e.g. a JSON string's closing quote) normally may only
    occur at the token's very last character. If ``terminal_suffix`` is
    supplied, the remainder may instead be exactly that suffix followed
    by optional JSON whitespace. No partial token is accepted.

    Returns:
        ``(new_state, stopped)`` if the whole token is a valid continuation
        (``stopped`` means a terminal state was reached), or ``None`` if the
        token is invalid from ``state``.
    """
    current = state
    last_index = len(token_text) - 1
    for index, ch in enumerate(token_text):
        current = step(current, ch)
        if current is None:
            return None
        if is_terminal(current) and index != last_index:
            remainder = token_text[index + 1:]
            if (
                not terminal_suffix
                or not remainder.startswith(terminal_suffix)
                or any(
                    ch not in " \t\r\n"
                    for ch in remainder[len(terminal_suffix):]
                )
            ):
                return None
            return current, True
    return current, is_terminal(current)


def _collect_allowed_tokens(
    token_index: _TokenTextIndex,
    state: object,
    step: _StepFn,
    is_terminal: _IsTerminalFn,
    terminal_suffix: Optional[str] = None,
) -> dict[int, tuple]:
    """Map valid token ids to their next grammar state and stop flag.

    Only vocabulary buckets whose first character is itself a valid
    transition from ``state`` are fully simulated, which skips the large
    majority of an ~150k-entry vocabulary for narrow grammars like numbers.
    """
    options: dict[int, tuple] = {}
    for first_char, token_ids in token_index.first_char_buckets.items():
        if step(state, first_char) is None:
            continue
        for token_id in token_ids:
            result = _simulate_token(
                token_index.id_to_text[token_id], state, step, is_terminal,
                terminal_suffix,
            )
            if result is not None:
                options[token_id] = result
    return options


def _generate_grammar_constrained_literal(
    model: LLMModel,
    prompt: str,
    *,
    forced_prefix: str,
    initial_state: object,
    step: _StepFn,
    is_terminal: _IsTerminalFn,
    is_value_complete: _IsTerminalFn,
    max_chars: int,
    closing_text: Optional[str] = None,
    terminal_suffix: Optional[str] = None,
) -> str:
    """Generate a literal token-by-token under a character-level grammar.

    At each step, every base-vocabulary token is checked (via
    :func:`_collect_allowed_tokens`) against the current grammar state; only
    tokens that keep the literal within the grammar are offered to the
    model's logits. Completion is grammar-driven, never a fixed token count:

    - If the grammar has a hard terminal state (e.g. a JSON string's closing
      quote, flagged by ``is_terminal``), generation stops with that token.
      Only an explicitly allowed ``terminal_suffix`` and JSON whitespace
      may follow that state within the same token.
    - Otherwise, states that are merely "a complete value so far, but still
      extendable" (e.g. JSON numbers: ``1`` can still become ``1.5``) are
      flagged by ``is_value_complete``. By default (``closing_text=None``)
      a synthetic end-of-text token is added to the allowed set whenever
      such a state is reached, and the model's own logits pick between
      stopping now and extending further. When ``closing_text`` is given
      instead, the grammar is wrapped (see
      :func:`_wrap_grammar_with_closing_delimiter`) so that real structural
      text (e.g. the ``"}"`` closing a JSON object) becomes a genuinely
      tokenized competing continuation at value-complete states, and no
      synthetic end-of-text token is offered at all. Either way, stopping
      is never assumed just because the prefix already parses.

    Args:
        forced_prefix: Literal text with no actual alternative (e.g. a JSON
            string's opening quote) applied deterministically before any
            model choice is made.
        initial_state: The grammar's starting state (before ``forced_prefix``).
        step: ``step(state, ch) -> new_state | None``.
        is_terminal: Whether a state is a hard, nothing-may-follow terminal.
        is_value_complete: Whether a state already represents a valid,
            optionally-stoppable value (ignored once ``is_terminal`` fires).
        max_chars: Safety cap on the number of generated characters.
        closing_text: Optional fixed structural text (e.g. ``"}"``) that
            may terminate generation, as a real tokenized alternative, once
            the grammar reaches a value-complete state. When given, the
            returned text includes this suffix; the caller is responsible
            for stripping it back off.
        terminal_suffix: Optional structural suffix accepted within the
            same token after a hard terminal, followed only by JSON
            whitespace. Included in the returned text when selected.

    Returns:
        The generated literal text (including ``forced_prefix`` and, if
        selected, the full ``closing_text`` suffix).

    Raises:
        ConstrainedDecodingError: No valid continuation token exists for the
            current grammar state (inconsistent grammar/vocabulary), or an
            internal ``forced_prefix`` consistency check failed.
        UnexpectedLogitsError: The logits returned by the model do not cover
            an allowed token id.
        DecodingExhaustedError: Generation exceeded ``max_chars`` characters
            without completing.
    """
    if closing_text:
        step, is_terminal, is_value_complete = (
            _wrap_grammar_with_closing_delimiter(
                step, is_terminal, is_value_complete, closing_text
            )
        )

    token_index = _get_token_text_index(model)

    state = initial_state
    for ch in forced_prefix:
        state = step(state, ch)
        if state is None:
            raise ConstrainedDecodingError(
                "Internal error: forced_prefix is not valid for the "
                "supplied grammar."
            )

    prompt_ids = encode_to_ids(model, prompt)
    generated_ids = (
        _candidate_continuation_ids(model, prompt, prompt_ids, forced_prefix)
        if forced_prefix
        else []
    )
    text = forced_prefix

    if is_terminal(state):
        return text

    chars_generated = 0
    while True:
        if chars_generated >= max_chars:
            raise DecodingExhaustedError(
                f"Scalar generation exceeded {max_chars} characters without "
                "completing."
            )

        grammar_options = _collect_allowed_tokens(
            token_index, state, step, is_terminal, terminal_suffix
        )
        remaining_chars = max_chars - chars_generated
        options = {
            token_id: option
            for token_id, option in grammar_options.items()
            if len(token_index.id_to_text[token_id]) <= remaining_chars
        }
        # The synthetic end-of-text stop is only meaningful without a real
        # structural delimiter: with one, stopping is just picking the
        # delimiter's own (already-included-in-options) first token.
        allow_stop = closing_text is None and is_value_complete(state)

        allowed_next_ids = list(options.keys())
        if allow_stop:
            allowed_next_ids.append(token_index.eos_token_id)

        if not allowed_next_ids:
            if grammar_options:
                raise DecodingExhaustedError(
                    f"Scalar generation exceeded {max_chars} characters "
                    "without completing."
                )
            raise ConstrainedDecodingError(
                "No valid continuation token exists for the current grammar "
                "state; this indicates an inconsistent grammar or vocabulary."
            )

        logits = model.get_logits_from_input_ids(prompt_ids + generated_ids)

        if any(
            token_id < 0 or token_id >= len(logits)
            for token_id in allowed_next_ids
        ):
            raise UnexpectedLogitsError(
                "Model logits do not cover one of the allowed next token ids "
                f"(logits length={len(logits)}, allowed={allowed_next_ids})."
            )

        # Equivalent to masking all disallowed logits to -inf and taking the
        # argmax: plain Python indexing/max over only the allowed ids.
        chosen_token_id = max(
            allowed_next_ids, key=lambda token_id: logits[token_id]
        )

        if allow_stop and chosen_token_id == token_index.eos_token_id:
            return text

        new_state, stopped = options[chosen_token_id]
        chosen_text = token_index.id_to_text[chosen_token_id]
        text += chosen_text
        chars_generated += len(chosen_text)
        generated_ids.append(chosen_token_id)
        state = new_state

        if stopped:
            return text


# --- JSON string grammar ----------------------------------------------------

_STRING_ESCAPES = {'"', "\\", "/", "b", "f", "n", "r", "t"}


def _string_step(state: str, ch: str) -> Optional[str]:
    """Token-level transition function for a JSON string literal grammar."""
    if state == "BEFORE_START":
        return "NORMAL" if ch == '"' else None
    if state == "FINISHED":
        return None
    if state == "ESCAPE":
        return "NORMAL" if ch in _STRING_ESCAPES else None
    # state == "NORMAL"
    if ch == '"':
        return "FINISHED"
    if ch == "\\":
        return "ESCAPE"
    if ord(ch) < 0x20:
        return None  # raw control characters are not valid unescaped
    return "NORMAL"


def _string_is_terminal(state: str) -> bool:
    """Check whether a JSON string's closing quote has been consumed."""
    return state == "FINISHED"


def _generate_json_string_literal(
    model: LLMModel,
    prompt: str,
    max_chars: int,
    closing_text: Optional[str] = None,
) -> str:
    """Generate a complete JSON string literal via constrained decoding.

    The opening quote is applied deterministically (it is the only valid
    first character; there is no real alternative to constrain between).
    From then on, every character is a genuine model choice among whatever
    the grammar allows, including the closing quote itself - completion is
    therefore intrinsic to the alphabet (choosing ``"`` ends the string),
    not a separately bolted-on stopping mechanism. Joint-object decoding
    may also accept the closing quote fused with ``closing_text`` and
    optional JSON whitespace; that structural suffix is stripped before
    returning the literal. Standalone strings accept no such suffix.
    """
    text = _generate_grammar_constrained_literal(
        model,
        prompt,
        forced_prefix='"',
        initial_state="BEFORE_START",
        step=_string_step,
        is_terminal=_string_is_terminal,
        is_value_complete=lambda state: False,
        max_chars=max_chars,
        terminal_suffix=closing_text,
    )
    if closing_text:
        text = text.rstrip(" \t\r\n").removesuffix(closing_text)
    return text


# --- JSON number grammar -----------------------------------------------------

_NUMBER_DIGITS = set("0123456789")
_NUMBER_COMPLETE_STATES = {"INT_ZERO", "INT_DIGITS", "DECIMAL_DIGITS"}


def _number_step(state: str, ch: str) -> Optional[str]:
    """Token-level transition function for a JSON number literal grammar.

    Supports optional leading ``-``, integers without redundant leading
    zeros (``0`` alone is fine, ``01`` is not), and an optional decimal
    point followed by at least one digit. Exponents are not supported (not
    required by this step).
    """
    if state == "START":
        if ch == "-":
            return "AFTER_SIGN"
        if ch == "0":
            return "INT_ZERO"
        if ch in _NUMBER_DIGITS:
            return "INT_DIGITS"
        return None
    if state == "AFTER_SIGN":
        if ch == "0":
            return "INT_ZERO"
        if ch in _NUMBER_DIGITS:
            return "INT_DIGITS"
        return None
    if state == "INT_ZERO":
        return "DECIMAL_POINT" if ch == "." else None
    if state == "INT_DIGITS":
        if ch in _NUMBER_DIGITS:
            return "INT_DIGITS"
        return "DECIMAL_POINT" if ch == "." else None
    if state == "DECIMAL_POINT":
        return "DECIMAL_DIGITS" if ch in _NUMBER_DIGITS else None
    if state == "DECIMAL_DIGITS":
        return "DECIMAL_DIGITS" if ch in _NUMBER_DIGITS else None
    return None


def _number_is_terminal(_state: str) -> bool:
    """Return false because numbers require a separate stop decision."""
    # Numbers have no hard-terminal character (no closing delimiter of their
    # own); stopping is instead offered as a synthetic choice whenever the
    # state is already a complete value. See _number_is_value_complete.
    return False


def _number_is_value_complete(state: str) -> bool:
    """Check whether the current number prefix is a complete JSON value."""
    return state in _NUMBER_COMPLETE_STATES


def _generate_json_number_literal(
    model: LLMModel,
    prompt: str,
    max_chars: int,
    closing_text: Optional[str] = None,
    integer_only: bool = False,
) -> str:
    """Generate a complete JSON number literal via constrained decoding.

    Unlike strings, JSON numbers have no closing character of their own, so
    "is this number finished?" must be resolved some other way once the
    digits generated so far already form a complete, valid number:

    - By default (``closing_text=None``), a synthetic stop-generating
      choice competes, via real logits, against digit/``.`` continuations.
      In practice this is a weak signal for this model: it very often
      ranks "one more digit" above the synthetic token and never stops
      (see module-level number-termination notes).
    - When ``closing_text`` is given (e.g. ``"}"``), ``prompt`` is expected
      to already end exactly at the point that delimiter would close
      (e.g. right after ``{"value":``). The delimiter then becomes a real,
      tokenized competing continuation instead of a synthetic one - this is
      the structural-boundary approach, and is the one actually used by
      :func:`generate_scalar_value_constrained`.

    Args:
        model: Loaded SDK model.
        prompt: Prompt to continue from; must end exactly where the number
            (and, if ``closing_text`` is given, the delimiter after it)
            should be generated.
        max_chars: Safety cap on generated character count.
        closing_text: Optional fixed structural text that may terminate
            generation once the digits so far form a complete number. When
            given, it is stripped back off before the number text is
            returned.
        integer_only: Disallow decimal points for integer parameters.

    Returns:
        The generated number literal, e.g. ``"42"`` or ``"-0.25"`` - never
        including ``closing_text``, even when one was used to terminate.
    """
    def step(state: str, ch: str) -> Optional[str]:
        """Advance the number grammar while enforcing integer-only mode."""
        return None if integer_only and ch == "." else _number_step(state, ch)

    text = _generate_grammar_constrained_literal(
        model,
        prompt,
        forced_prefix="",
        initial_state="START",
        step=step,
        is_terminal=_number_is_terminal,
        is_value_complete=_number_is_value_complete,
        max_chars=max_chars,
        closing_text=closing_text,
    )
    if closing_text and text.endswith(closing_text):
        text = text[: -len(closing_text)]
    return text


# --- Public scalar-value API -------------------------------------------------

_SUPPORTED_SCALAR_TYPES = {"string", "number", "integer", "boolean"}


def build_scalar_value_prompt(
    user_request: str,
    function_name: str,
    parameter: ParameterRequirement,
) -> str:
    """Build the generation context for one parameter's scalar value.

    Kept intentionally separate from function-selection prompt construction
    so the same building block can be reused once multi-parameter JSON
    object generation is implemented.

    Args:
        user_request: The original natural-language user prompt.
        function_name: The already-selected function's name.
        parameter: The parameter whose value is being generated.

    Returns:
        A prompt built purely from the given arguments - no demo-specific
        function/parameter names are ever hardcoded into it.
    """
    description_line = (
        f"Description: {parameter.description}\n"
        if parameter.description else ""
    )
    return f"""You are extracting one argument for a function call.

Function: {function_name}
Parameter: {parameter.name}
Type: {parameter.type}
{description_line}User request:
{user_request}

Value for {parameter.name}:"""


_NUMBER_EXTRACTION_GUIDANCE = (
    "Extract the exact numeric value of this parameter exactly as it "
    "appears in (or is implied by) the user request. Preserve its sign "
    '(a leading "-" for a negative value) and its decimal point if '
    "present; do not calculate, round, or substitute a different number.\n"
    'Example: user request "the discount is -7.5 percent", extracting '
    'parameter "amount" (type number) -> Output: {"amount":-7.5}\n'
    'Example: user request "set offset to 3", extracting parameter '
    '"offset" (type number) -> Output: {"offset":3}\n'
)


def build_structured_scalar_value_prompt(
    user_request: str,
    function_name: str,
    parameter: ParameterRequirement,
    all_parameter_names: Optional[Sequence[str]] = None,
    resolved_parameters: Optional[Mapping[str, Any]] = None,
) -> str:
    """Build a structured, parameter-object generation context for a value.

    Ends exactly at ``Output: {"<parameter.name>":``, i.e. the real decoding
    boundary for a single-key JSON object keyed by the *actual* parameter
    being extracted (e.g. ``{"a":``) - rather than a generic
    ``{"value":`` placeholder key or a bare "Value for X:" line. This gives
    grammars with no natural closing character of their own (currently:
    JSON numbers) a real structural delimiter (``"}"``) to offer as a
    tokenized competing continuation once the value is complete (see
    :func:`_wrap_grammar_with_closing_delimiter`), instead of relying on a
    synthetic end-of-text stop token.

    Framing the output as the real argument-object shape (the key the
    model is about to emit is the parameter it is actually filling in, as
    part of an eventual function call) was shown by step-5.3 investigation
    to materially reduce a small model's tendency to answer the user's
    request (e.g. compute a function's result) instead of extracting its
    input argument - compared to a generic ``{"value":`` placeholder shape,
    while remaining fully dynamic (the key is always ``parameter.name``,
    never a hardcoded demo name).

    For ``"number"`` parameters this also adds two dynamic pieces of
    semantic context that investigation showed materially improve
    extraction accuracy on a small model (see the step-5.2 diagnostic
    notes): a short, generic (non-demo-specific) illustration of the
    extraction task up front - emphasizing that sign and decimal point are
    significant - and a brief reminder, placed immediately before the
    decoding boundary (where it has the most influence on a small model),
    that the *raw* input value must be copied rather than the function's
    *computed* result. Both pieces are built purely from the generic
    concept of "extraction", never from any specific function/parameter
    name or expected value.

    Kept generic (not number-specific) so it can be reused once full
    multi-parameter JSON object generation is implemented.

    Args:
        user_request: The original natural-language user prompt.
        function_name: The already-selected function's name.
        parameter: The parameter whose value is being generated.
        all_parameter_names: The full, declared parameter-name list for
            ``function_name`` (any order), used only to let the model see
            that other sibling parameters exist so it can tell them apart
            (e.g. a two-argument function's first vs. second argument).
            Omitted from the prompt when there is only one parameter (or
            this is not given).
        resolved_parameters: Already-extracted ``{parameter_name: value}``
            pairs for *other* parameters of this same function call, if
            any (e.g. when generating the second of several parameters
            one at a time). Purely additional context for disambiguating
            which argument is being asked for now - never a rule used to
            compute ``parameter``'s value from it. Values are serialized
            with :func:`json.dumps` so arbitrary already-resolved scalar
            types (numbers, strings, booleans) render safely. Omitted
            entirely (no extra text) when empty or not given.

    Returns:
        A prompt built purely from the given arguments, ending in
        ``Output: {"<parameter.name>":`` with no trailing space.
    """
    description_line = (
        f"Description: {parameter.description}\n"
        if parameter.description else ""
    )
    guidance = (
        _NUMBER_EXTRACTION_GUIDANCE if parameter.type == "number" else ""
    )
    all_parameters_line = ""
    if all_parameter_names and len(all_parameter_names) > 1:
        all_parameters_line = (
            f"All parameters for {function_name}: "
            f"{', '.join(all_parameter_names)}\n"
        )
    resolved_parameters_line = ""
    if resolved_parameters:
        resolved_lines = "\n".join(
            f"- {name} = {json.dumps(value)}"
            for name, value in resolved_parameters.items()
        )
        resolved_parameters_line = (
            f"Already extracted arguments:\n{resolved_lines}\n"
        )
    reminder_line = (
        f'Copy the raw input value exactly as written in the user request - '
        f"do NOT compute {function_name}'s result.\n"
        if parameter.type == "number"
        else ""
    )
    parameter_key = json.dumps(parameter.name)
    return (
        f"{guidance}User request: {user_request}\n"
        f"Selected function: {function_name}\n"
        f"{all_parameters_line}{resolved_parameters_line}"
        f"Parameter being extracted now: {parameter.name}\n"
        f"Type: {parameter.type}\n"
        f"{description_line}{reminder_line}Output: {{{parameter_key}:"
    )


def generate_scalar_value_constrained(
    model: LLMModel,
    user_request: str,
    function_name: str,
    parameter: ParameterRequirement,
    max_chars: int = 200,
    all_parameter_names: Optional[Sequence[str]] = None,
    resolved_parameters: Optional[Mapping[str, Any]] = None,
) -> object:
    """Generate one constrained scalar value for ``parameter``.

    Supported types are string, number, integer, and boolean. Enumerated
    values use a closed candidate set. Every step restricts the next-token
    choice to ids that keep the generated literal within a valid JSON
    scalar grammar for that type; the model's own logits (via the public
    SDK) choose among those allowed alternatives only - the prompt text is
    never parsed with regex/keywords to produce the answer directly.

    Prompt construction is type-driven: ``"string"``/``"boolean"`` use the
    plain :func:`build_scalar_value_prompt` context (unchanged, verified
    working), while ``"number"`` uses the structured
    :func:`build_structured_scalar_value_prompt` context so its grammar can
    offer the real ``"}"`` delimiter as a termination choice instead of a
    synthetic end-of-text token (see :func:`_generate_json_number_literal`),
    and so it can include the dynamic semantic-extraction context
    (sign/decimal significance, raw-value-vs-computed-result, sibling
    parameter names) described there.

    Args:
        model: Loaded SDK model.
        user_request: The original natural-language user prompt.
        function_name: The already-selected function's name.
        parameter: The parameter whose value is being generated; its
            ``type`` drives both grammar and prompt-shape selection.
        max_chars: Safety cap on generated literal length (string/number).
        all_parameter_names: The full declared parameter-name list for
            ``function_name`` (e.g. from
            :attr:`~src.models.FunctionDefinition.parameter_names`), passed
            through to :func:`build_structured_scalar_value_prompt` for
            ``"number"`` parameters so the model can tell sibling
            parameters apart. Ignored for other types.
        resolved_parameters: Already-extracted ``{parameter_name: value}``
            pairs for other parameters of this same function call, if any.
            Passed through to :func:`build_structured_scalar_value_prompt`
            for ``"number"`` parameters as extra disambiguating context
            (never as a rule to compute ``parameter``'s value). Ignored
            for other types.

    Returns:
        ``str`` for ``"string"``, ``bool`` for ``"boolean"``, and ``int`` or
        ``float`` for ``"number"`` (matching the literal's own form).

    Raises:
        UnsupportedParameterTypeError: ``parameter.type`` is not one of the
            supported scalar types.
        ScalarValidationError: Generation produced text failing final JSON
            parsing (should be unreachable given the grammar, but guarded).
        ConstrainedDecodingError: A grammar or candidate primitive failed,
            including unexpected logits or exhausted generation.
    """
    if parameter.type not in _SUPPORTED_SCALAR_TYPES:
        raise UnsupportedParameterTypeError(
            "Unsupported parameter type for constrained scalar generation: "
            f"{parameter.type!r} "
            f"(supported: {sorted(_SUPPORTED_SCALAR_TYPES)})"
        )

    if parameter.enum is not None:
        prompt = build_structured_scalar_value_prompt(
            user_request, function_name, parameter,
            all_parameter_names, resolved_parameters,
        )
        return _generate_enum_value(model, prompt, parameter)

    if parameter.type == "boolean":
        prompt = build_scalar_value_prompt(
            user_request, function_name, parameter
        )
        return generate_boolean_constrained(model, prompt)

    if parameter.type == "string":
        prompt = build_scalar_value_prompt(
            user_request, function_name, parameter
        )
        literal = _generate_json_string_literal(
            model, prompt, max_chars=max_chars
        )
    else:  # "number"
        prompt = build_structured_scalar_value_prompt(
            user_request,
            function_name,
            parameter,
            all_parameter_names,
            resolved_parameters,
        )
        literal = _generate_json_number_literal(
            model, prompt, max_chars=max_chars, closing_text="}",
            integer_only=parameter.type == "integer",
        )

    try:
        return json.loads(literal)
    except json.JSONDecodeError as exc:
        raise ScalarValidationError(
            f"Generated scalar literal failed JSON validation: {literal!r}"
        ) from exc


# --- Joint multi-parameter object generation (diagnostic-justified) --------

_STRING_EXTRACTION_REMINDER = (
    "Extract the exact string value exactly as it appears in the user "
    "request. Do NOT transform, compute, reverse, or alter it in any way; "
    "copy it as written.\n"
)


_SCHEMA_PROMPT_SCOPE_NOTE = (
    "This applies to input values supplied by the request. Arguments that "
    "specify how the operation is performed are inferred from the request "
    "instead.\n"
)


def build_schema_parameters_prompt(
    user_request: str,
    function_name: str,
    function_description: str,
    parameters: Sequence[ParameterRequirement],
) -> str:
    """Build the single prompt for continuous parameters-object decoding.

    The prompt describes the whole function schema once (name, description,
    parameter names and types) followed by the request and the generic copy
    reminder. It ends at ``Output: ``; the object text generated so far is
    appended by the caller, so every value is decoded in the context of the
    model's own previously emitted tokens.

    Args:
        user_request: The original natural-language user prompt.
        function_name: The already-selected function's name.
        function_description: The function's declared description; the line
            is omitted when empty.
        parameters: The ordered parameter requirements of the function.

    Returns:
        A prompt built purely from the given arguments.
    """
    description_line = (
        f"Description: {function_description}\n"
        if function_description else ""
    )
    lines = "\n".join(f"- {p.name} ({p.type})" for p in parameters)
    return (
        f"Function: {function_name}\n{description_line}"
        f"Parameters:\n{lines}\n\nUser request:\n{user_request}\n\n"
        f"{_STRING_EXTRACTION_REMINDER}{_SCHEMA_PROMPT_SCOPE_NOTE}"
        "Return the function arguments as one JSON object.\nOutput: "
    )


def generate_parameters_object_constrained(
    model: LLMModel,
    user_request: str,
    function_name: str,
    parameters: Sequence[ParameterRequirement],
    max_chars: int = 200,
    function_description: str = "",
) -> dict[str, object]:
    """Jointly generate every parameter's value in one continuous decode.

    Diagnostic (step 6.0) comparison showed that generating each
    parameter's value through a separate, independent model call - even
    when the prompt *describes* previously-resolved values as text (step
    5.5) - leaves the model anchored on the first number mentioned in the
    request, regardless of which parameter is actually being asked for.
    Generating the complete ``{"p1":v1,"p2":v2,...}`` object in a single
    continuous decode instead - where each later value is generated with
    the model's own previously emitted tokens genuinely preceding it in
    context, rather than described in prose - resolved this reliably in
    that diagnostic.

    Every scalar type :func:`generate_scalar_value_constrained` supports is
    handled by dispatching each parameter's *value* grammar on its own
    declared ``type`` while keeping one continuously growing *object text*
    across all of them. A single schema prompt (see
    :func:`build_schema_parameters_prompt`) describes the function once;
    the JSON object text - carrying every previously generated value's
    actual tokens - then keeps growing without being reset or replaced by
    prose.

    - ``"number"``: :func:`_generate_json_number_literal`, with the real
      structural delimiter (``","``/``"}"``) offered as a genuine
      competing continuation (needed because JSON numbers have no natural
      terminal character - see step 5.1).
    - ``"string"``: :func:`_generate_json_string_literal`, which terminates
      at its closing quote and also accepts tokens fused with the expected
      structural delimiter and optional JSON whitespace. Any fused suffix
      is stripped, then the delimiter is appended exactly once as forced
      text, exactly like the keys between parameters.
    - ``"boolean"``: the same closed-candidate-set mechanism as
      :func:`generate_boolean_constrained` (``_select_from_candidates``
      over ``["true", "false"]``), which already self-terminates once one
      candidate uniquely survives; its structural delimiter is likewise
      appended as forced text afterward.

    In every case, all structural tokens (the opening ``{``, each
    parameter's quoted key, the ``:`` after it, the ``,`` between
    parameters, and the final ``}``) are forced, deterministic literal
    text built entirely from ``parameters`` - the model never chooses or
    is offered alternatives for them, and parameter order/keys always
    come from the dynamically loaded function definition. Only each
    parameter's *value* is a genuine model choice among whatever that
    type's grammar allows.

    Args:
        model: Loaded SDK model.
        user_request: The original natural-language user prompt.
        function_name: The already-selected function's name.
        parameters: The full, ordered list of parameter requirements for
            ``function_name``. Every type must be a supported scalar type;
            enumerated choices are enforced during decoding.
        max_chars: Safety cap on each generated number/string literal's
            length (ignored for ``"boolean"``, which is a fixed, small
            candidate set).
        function_description: The function's declared description, shown
            in the schema prompt when non-empty.

    Returns:
        A ``dict`` mapping each parameter name (in ``parameters`` order)
        to its generated value (``int``/``float`` for ``"number"``,
        ``str`` for ``"string"``, ``bool`` for ``"boolean"``).

    Raises:
        UnsupportedParameterTypeError: Any
            parameter's declared type is not one of the supported scalar
            types.
        ScalarValidationError: A generated value literal failed final JSON
            parsing (should be unreachable given the grammar, but guarded).
        ConstrainedDecodingError: A grammar or candidate primitive failed,
            including unexpected logits or exhausted generation.
    """
    if not parameters:
        return {}
    unsupported = [
        p.name for p in parameters if p.type not in _SUPPORTED_SCALAR_TYPES
    ]
    if unsupported:
        raise UnsupportedParameterTypeError(
            "generate_parameters_object_constrained only supports "
            f"{sorted(_SUPPORTED_SCALAR_TYPES)} parameters; got unsupported "
            f"types for: {unsupported!r}"
        )

    base_prompt = build_schema_parameters_prompt(
        user_request, function_name, function_description, parameters
    )
    values: dict[str, object] = {}
    object_text = "{"
    for index, parameter in enumerate(parameters):
        is_last = index == len(parameters) - 1
        closing_text = "}" if is_last else ","

        key = json.dumps(parameter.name)
        # A space after ":" is needed for string values, but regresses
        # number generation, so the separator is type-specific.
        separator = ": " if parameter.type == "string" else ":"
        prompt = f"{base_prompt}{object_text}{key}{separator}"

        if parameter.enum is not None:
            value_literal = json.dumps(
                _generate_enum_value(model, prompt, parameter),
                allow_nan=False,
            )
        elif parameter.type in {"number", "integer"}:
            value_literal = _generate_json_number_literal(
                model, prompt, max_chars=max_chars, closing_text=closing_text,
                integer_only=parameter.type == "integer",
            )
        elif parameter.type == "string":
            value_literal = _generate_json_string_literal(
                model, prompt, max_chars=max_chars, closing_text=closing_text
            )
        else:  # "boolean"
            value_literal = _select_from_candidates(
                model, prompt, ["true", "false"], max_steps=8
            )

        try:
            values[parameter.name] = json.loads(value_literal)
        except json.JSONDecodeError as exc:
            raise ScalarValidationError(
                f"Generated value literal for parameter {parameter.name!r} "
                f"failed JSON validation: {value_literal!r}"
            ) from exc

        object_text += key + separator + value_literal + closing_text
        if not is_last:
            object_text += " "

    return values


def _generate_enum_value(
    model: LLMModel,
    prompt: str,
    parameter: ParameterRequirement,
) -> object:
    """Choose a schema-enumerated JSON value using model logits only."""
    if not parameter.enum:
        raise ScalarValidationError("Parameter enum must not be empty")
    candidates = list(dict.fromkeys(
        json.dumps(value, allow_nan=False) for value in parameter.enum
    ))
    literal = _select_from_candidates(
        model, prompt, [candidate + "}" for candidate in candidates],
        max_steps=200,
    )
    value: object = json.loads(literal[:-1])
    return value
