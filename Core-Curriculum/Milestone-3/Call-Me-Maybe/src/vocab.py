# ABOUTME: Loads the raw vocabulary/merges/special-token data exposed by the
# ABOUTME: llm_sdk tokenizer files, for later use by constrained decoding.

import json
from dataclasses import field
from pathlib import Path

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass


class VocabularyError(Exception):
    """Raised when vocabulary/tokenizer files are unavailable or malformed."""


@dataclass(config=ConfigDict(strict=True))
class Vocabulary:
    """Raw tokenizer vocabulary data, exactly as declared in its source files.

    The stored token strings are the tokenizer's own raw representation
    (e.g. a byte-level BPE vocabulary). No transformation, decoding, or
    assumption about their relationship to human-readable text is applied
    here; that must be verified separately against ``model.decode(...)``.

    Attributes:
        token_to_id: Mapping of raw base-vocabulary token string to id.
        id_to_token: Inverse of ``token_to_id``.
        special_tokens: Mapping of id to content for added/special tokens
            (e.g. ``<|endoftext|>``), as declared separately from the base
            vocabulary.
        merges: Ordered list of ``(left, right)`` BPE merge pairs, lowest
            rank (applied first) to highest.
    """

    token_to_id: dict[str, int]
    id_to_token: dict[int, str]
    special_tokens: dict[int, str] = field(default_factory=dict)
    merges: list[tuple[str, str]] = field(default_factory=list)

    @property
    def size(self) -> int:
        """Return the number of base-vocabulary entries (excludes specials)."""
        return len(self.token_to_id)

    def get_token(self, token_id: int) -> str | None:
        """Return the raw vocabulary representation for a token id, if any.

        Checks the base vocabulary first, then special tokens.
        """
        if token_id in self.id_to_token:
            return self.id_to_token[token_id]
        return self.special_tokens.get(token_id)


def _load_json(path: Path, label: str) -> object:
    """Read and parse a JSON file, raising VocabularyError on failure."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise VocabularyError(f"{label} file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise VocabularyError(
            f"{label} file is not valid JSON: {path} ({exc})"
        ) from exc
    except OSError as exc:
        raise VocabularyError(
            f"Could not read {label} file: {path} ({exc})"
        ) from exc


def _load_base_vocab(vocab_file_path: Path) -> dict[str, int]:
    """Load the flat token-string -> id mapping from a vocab.json file."""
    raw_data = _load_json(vocab_file_path, "Vocabulary")

    if not isinstance(raw_data, dict):
        raise VocabularyError(
            "Unexpected vocabulary structure (not a JSON object): "
            f"{vocab_file_path}"
        )

    token_to_id: dict[str, int] = {}
    for token, token_id in raw_data.items():
        if not isinstance(token, str) or not isinstance(token_id, int):
            raise VocabularyError(
                "Unexpected vocabulary entry in "
                f"{vocab_file_path}: {token!r} -> {token_id!r}"
            )
        token_to_id[token] = token_id

    return token_to_id


def _load_merges(merges_file_path: Path) -> list[tuple[str, str]]:
    """Load BPE merge rules from a merges.txt file."""
    try:
        lines = merges_file_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise VocabularyError(
            f"Merges file not found: {merges_file_path}"
        ) from exc
    except OSError as exc:
        raise VocabularyError(
            f"Could not read merges file: {merges_file_path} ({exc})"
        ) from exc

    merges: list[tuple[str, str]] = []
    for line in lines:
        if not line or line.startswith("#"):
            continue
        parts = line.split(" ")
        if len(parts) != 2:
            raise VocabularyError(
                f"Unexpected merge rule line in {merges_file_path}: {line!r}"
            )
        merges.append((parts[0], parts[1]))

    return merges


def _load_special_tokens(tokenizer_file_path: Path) -> dict[int, str]:
    """Load the id -> content mapping for added/special tokens, if present."""
    raw_data = _load_json(tokenizer_file_path, "Tokenizer")

    if not isinstance(raw_data, dict):
        raise VocabularyError(
            "Unexpected tokenizer file structure (not a JSON object): "
            f"{tokenizer_file_path}"
        )

    added_tokens = raw_data.get("added_tokens", [])
    if not isinstance(added_tokens, list):
        raise VocabularyError(
            f"Unexpected 'added_tokens' structure in {tokenizer_file_path}"
        )

    special_tokens: dict[int, str] = {}
    for entry in added_tokens:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("id"), int)
            or not isinstance(entry.get("content"), str)
        ):
            raise VocabularyError(
                f"Unexpected added-token entry in {tokenizer_file_path}: "
                f"{entry!r}"
            )
        special_tokens[entry["id"]] = entry["content"]

    return special_tokens


def load_vocabulary(
    vocab_file_path: str | Path,
    merges_file_path: str | Path,
    tokenizer_file_path: str | Path,
) -> Vocabulary:
    """Load tokenizer vocabulary data from the llm_sdk-provided file paths.

    Args:
        vocab_file_path: Path returned by ``get_path_to_vocab_file()`` (the
            SDK returns ``str``; it is converted to a ``Path`` here).
        merges_file_path: Path returned by ``get_path_to_merges_file()``.
        tokenizer_file_path: Path returned by ``get_path_to_tokenizer_file()``.

    Returns:
        A :class:`Vocabulary` combining the base vocabulary, BPE merges, and
        special tokens declared across the three files.

    Raises:
        VocabularyError: If any file is missing, unreadable, not valid JSON,
            or does not match the expected structure.
    """
    token_to_id = _load_base_vocab(Path(vocab_file_path))
    merges = _load_merges(Path(merges_file_path))
    special_tokens = _load_special_tokens(Path(tokenizer_file_path))

    id_to_token = {token_id: token for token, token_id in token_to_id.items()}

    return Vocabulary(
        token_to_id=token_to_id,
        id_to_token=id_to_token,
        special_tokens=special_tokens,
        merges=merges,
    )
