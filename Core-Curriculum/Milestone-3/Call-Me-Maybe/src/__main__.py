"""Command-line entry point for constrained function-call generation."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

if TYPE_CHECKING:
    from llm_sdk import Small_LLM_Model

from .constrained_decoding import (
    ConstrainedDecodingError,
    generate_parameters_object_constrained,
    select_function_name_constrained,
)
from .models import (
    FunctionCallRequest,
    FunctionCallResult,
    FunctionDefinition,
    FunctionDefinitionError,
    ParameterValidationError,
    get_parameter_requirements,
    load_function_definitions,
    validate_parameters,
)
from .vocab import VocabularyError


class InputRequestsError(Exception):
    """Raised when the request input file is missing, malformed, or invalid."""


class RequestResolutionError(Exception):
    """Raised when a request cannot become a valid function call."""


def get_function_names(functions: list[FunctionDefinition]) -> list[str]:
    """Return the declared names of all given function definitions."""
    return [function.name for function in functions]


def get_function_signatures(
    functions: list[FunctionDefinition],
) -> dict[str, str]:
    """Build a dynamic ``name(param1, param2, ...)`` signature mapping."""
    return {function.name: function.signature() for function in functions}


def get_function_definition(
    functions: list[FunctionDefinition],
    name: str,
) -> FunctionDefinition:
    """Return the loaded function definition matching ``name``."""
    for function in functions:
        if function.name == name:
            return function
    raise KeyError(f"No loaded function definition named {name!r}")


def load_requests(path: Path) -> list[FunctionCallRequest]:
    """Load and validate all natural-language requests from a JSON file."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw_data = json.load(handle)
    except FileNotFoundError as exc:
        raise InputRequestsError(f"Input file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputRequestsError(
            f"Input file is not valid JSON: {path}"
        ) from exc
    except (OSError, UnicodeError) as exc:
        raise InputRequestsError(f"Could not read input file: {path}") from exc

    if not isinstance(raw_data, list):
        raise InputRequestsError(
            f"Input file must contain a JSON array: {path}"
        )

    try:
        return [
            FunctionCallRequest.model_validate(request)
            for request in raw_data
        ]
    except ValidationError as exc:
        raise InputRequestsError(
            f"Input file contains an invalid request: {path}\n{exc}"
        ) from exc


def build_function_selection_prompt(
    user_request: str,
    functions: list[FunctionDefinition],
) -> str:
    """Build the dynamic prompt used by constrained function selection."""
    signatures = get_function_signatures(functions)
    function_descriptions = "\n".join(
        f"- {function.name}: {signatures[function.name]}\n"
        f"  Description: {function.description}"
        for function in functions
    )
    return f"""You have access to these functions:

{function_descriptions}

User request:
{user_request}

Choose exactly one function from the list above.
Return its name followed by a newline.
Function:"""


def resolve_request(
    model: Small_LLM_Model,
    user_request: str,
    functions: list[FunctionDefinition],
) -> FunctionCallResult:
    """Resolve one request into a validated, non-executed function call."""
    function_names = get_function_names(functions)
    prompt = build_function_selection_prompt(user_request, functions)

    try:
        selected_name = select_function_name_constrained(
            model, prompt, function_names
        )
        selected_function = get_function_definition(functions, selected_name)
        requirements = get_parameter_requirements(selected_function)
        parameters = generate_parameters_object_constrained(
            model,
            user_request,
            selected_name,
            requirements,
            function_description=selected_function.description,
        )
        validate_parameters(selected_function, parameters)
    except (
        ConstrainedDecodingError,
        ParameterValidationError,
        VocabularyError,
        KeyError,
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
    ) as exc:
        raise RequestResolutionError(
            f"Could not resolve request {user_request!r}: {exc}"
        ) from exc

    return FunctionCallResult(
        prompt=user_request,
        name=selected_name,
        parameters=parameters,
    )


def write_results(path: Path, results: list[FunctionCallResult]) -> None:
    """Atomically serialize calls, preserving any old output on failure."""
    temporary_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(
                [result.model_dump() for result in results],
                handle,
                indent=2,
                allow_nan=False,
            )
            handle.write("\n")
        temporary_path.replace(path)
    except (OSError, ValueError) as exc:
        raise OSError(f"Could not write output file: {path}") from exc
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def load_model() -> Small_LLM_Model:
    """Load the SDK after setting overridable CPU thread defaults.

    Excessive CPU threading makes this small model substantially slower.
    Environment overrides remain authoritative; no SDK internals are used.
    """
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("MKL_NUM_THREADS", "4")
    from llm_sdk import Small_LLM_Model

    return Small_LLM_Model()


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse the subject-required command-line arguments."""
    parser = argparse.ArgumentParser(
        description="Generate constrained JSON function calls."
    )
    parser.add_argument(
        "--functions_definition",
        type=Path,
        default=Path("data/input/functions_definition.json"),
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data/input/function_calling_tests.json"),
    )
    parser.add_argument(
        "-output",
        "--output",
        type=Path,
        default=Path("data/output/function_calls.json"),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the complete input, decoding, validation, and output pipeline."""
    arguments = parse_arguments(argv)

    try:
        functions = load_function_definitions(arguments.functions_definition)
        requests = load_requests(arguments.input)
        model = load_model() if requests else None
        results = [
            resolve_request(model, request.prompt, functions)
            for request in requests
        ] if model is not None else []
        write_results(arguments.output, results)
    except (
        FunctionDefinitionError,
        InputRequestsError,
        RequestResolutionError,
        OSError,
        ImportError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {len(results)} function call(s) to {arguments.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
