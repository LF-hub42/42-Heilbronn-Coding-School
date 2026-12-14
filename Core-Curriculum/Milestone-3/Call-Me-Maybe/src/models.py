# ABOUTME: Pydantic models and loader for function-definition JSON input.
# ABOUTME: Provides a generic, schema-validated representation of callable
# function metadata, independent of any specific function set.

import json
import math
from pathlib import Path
from typing import Any, List, Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    ValidationError,
    model_validator,
)


class FunctionDefinitionError(Exception):
    """Raised when function definitions cannot be loaded or are invalid."""


class ParameterValidationError(Exception):
    """Raised when parameters do not match a function's declared schema."""


class ParameterSchema(BaseModel):
    """Schema describing a single function parameter.

    Scalar types and optional enumerated choices are validated before
    model loading. Additional metadata is preserved.
    """

    model_config = ConfigDict(extra="allow")

    type: Literal["string", "number", "integer", "boolean"]
    enum: Optional[list[Any]] = None

    @model_validator(mode="after")
    def validate_enum(self) -> "ParameterSchema":
        """Reject empty or incorrectly typed scalar choices."""
        if self.enum is not None:
            if not self.enum:
                raise ValueError(
                    "Parameter enum must contain at least one value"
                )
            for value in self.enum:
                if not _matches_scalar_type(self.type, value):
                    raise ValueError(
                        f"Enum value {value!r} does not match "
                        f"type {self.type!r}"
                    )
        return self


class ReturnSchema(BaseModel):
    """Schema describing a function's return value."""

    model_config = ConfigDict(extra="allow")

    type: str


class FunctionDefinition(BaseModel):
    """A single callable function definition, as declared in the input JSON.

    Attributes:
        name: Unique identifier of the function.
        description: Human-readable description of what the function does.
        parameters: Mapping of parameter name to its schema (type, etc.),
            in the order declared in the source JSON.
        returns: Schema describing the function's return value.
    """

    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1)
    description: str
    parameters: dict[str, ParameterSchema] = Field(default_factory=dict)
    returns: Optional[ReturnSchema] = None

    @property
    def parameter_names(self) -> list[str]:
        """Return the declared parameter names, in JSON declaration order."""
        return list(self.parameters.keys())

    def signature(self) -> str:
        """Build a human-readable ``name(param1, param2, ...)`` signature.

        Returns:
            The function name followed by its parameter names in
            declaration order, derived purely from the loaded definition.
        """
        return f"{self.name}({', '.join(self.parameter_names)})"


class FunctionDefinitionList(RootModel[List[FunctionDefinition]]):
    """A validated, ordered collection of function definitions."""

    root: List[FunctionDefinition]

    def names(self) -> list[str]:
        """Return the list of all declared function names, in file order."""
        return [function.name for function in self.root]

    def get(self, name: str) -> Optional[FunctionDefinition]:
        """Return the function definition matching ``name``, if any.

        Args:
            name: The function name to look up.

        Returns:
            The matching :class:`FunctionDefinition`, or ``None`` if no
            function with that name was declared.
        """
        for function in self.root:
            if function.name == name:
                return function
        return None


class FunctionCallResult(BaseModel):
    """Represent the final function call for one user prompt.

    Conceptually ``{"prompt": ..., "name": ..., "parameters": {...}}``. This
    is the terminal data structure for the whole pipeline: it is produced
    (and later written out), never executed.

    Attributes:
        prompt: The original natural-language user request.
        name: The selected function name.
        parameters: Mapping of parameter name to generated value. Empty for
            a zero-parameter function.
    """

    model_config = ConfigDict(extra="forbid")

    prompt: str
    name: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class FunctionCallRequest(BaseModel):
    """A single natural-language request loaded from the input test file."""

    model_config = ConfigDict(extra="forbid")

    prompt: str


class ParameterRequirement(BaseModel):
    """A single parameter's requirement, derived from a ``FunctionDefinition``.

    Gives the next (constrained-decoding) step a clean, name-centric view of
    what it must produce, without re-deriving it from the raw definition
    each time. Unknown extra schema keys (e.g. future ``enum`` restrictions)
    are preserved via ``extra="allow"``.

    Attributes:
        name: The parameter name.
        type: The declared schema type (e.g. ``"string"``, ``"number"``).
        description: Human-readable description, if the source declared one.
    """

    model_config = ConfigDict(extra="allow")

    name: str
    type: str
    description: Optional[str] = None
    enum: Optional[list[Any]] = None


def get_parameter_requirements(
    function: FunctionDefinition,
) -> list[ParameterRequirement]:
    """Derive the ordered parameter requirements for a function definition.

    Args:
        function: The selected function definition.

    Returns:
        One :class:`ParameterRequirement` per declared parameter, in
        declaration order. Empty for a zero-parameter function.
    """
    requirements: list[ParameterRequirement] = []
    for parameter_name, schema in function.parameters.items():
        data = schema.model_dump()
        data["name"] = parameter_name
        requirements.append(ParameterRequirement.model_validate(data))
    return requirements


# Declared scalar type name -> accepted Python runtime type(s).
_TYPE_VALIDATORS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
}


def _matches_scalar_type(type_name: str, value: Any) -> bool:
    """Check JSON scalar types without treating booleans as numbers."""
    expected = _TYPE_VALIDATORS.get(type_name)
    if expected is None or not isinstance(value, expected):
        return False
    if isinstance(value, bool) and type_name != "boolean":
        return False
    return not isinstance(value, float) or math.isfinite(value)


def validate_parameters(
    function: FunctionDefinition,
    parameters: dict[str, Any],
) -> None:
    """Validate parameters against a function's declared schema.

    This is a generic, definition-driven check, independent of any LLM
    decoding step, so it can be used as a final safety check after
    constrained parameter generation. Enumerated choices and finite JSON
    numbers are checked as well as names and types.

    Args:
        function: The function definition the parameters should satisfy.
        parameters: The candidate parameters object, as
            ``{parameter_name: value}``.

    Raises:
        ParameterValidationError: If a required parameter is missing, an
            unexpected parameter name is present, or a declared type is not
            respected.
    """
    declared = function.parameters

    missing = [name for name in declared if name not in parameters]
    if missing:
        raise ParameterValidationError(
            f"Missing required parameter(s) for {function.name!r}: {missing}"
        )

    unexpected = [name for name in parameters if name not in declared]
    if unexpected:
        raise ParameterValidationError(
            f"Unexpected parameter(s) for {function.name!r}: {unexpected}"
        )

    for name, schema in declared.items():
        value = parameters[name]
        if not _matches_scalar_type(schema.type, value):
            raise ParameterValidationError(
                f"Parameter {name!r} of {function.name!r} must be of "
                f"finite JSON type {schema.type!r}, got {value!r}"
            )
        if schema.enum is not None and value not in schema.enum:
            raise ParameterValidationError(
                f"Parameter {name!r} of {function.name!r} must be one of "
                f"{schema.enum!r}, got {value!r}"
            )


def load_function_definitions(path: Path) -> list[FunctionDefinition]:
    """Load and validate function definitions from a JSON file.

    Args:
        path: Path to a JSON file containing an array of function
            definitions.

    Returns:
        A list of validated :class:`FunctionDefinition` instances, in the
        order declared in the file.

    Raises:
        FunctionDefinitionError: If the file does not exist, cannot be
            read, does not contain valid JSON, or does not match the
            expected function-definition schema.
    """
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw_data = json.load(handle)
    except FileNotFoundError as exc:
        raise FunctionDefinitionError(
            f"Function definitions file not found: {path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise FunctionDefinitionError(
            f"Function definitions file is not valid JSON: {path} ({exc})"
        ) from exc
    except (OSError, UnicodeError) as exc:
        raise FunctionDefinitionError(
            f"Could not read function definitions file: {path} ({exc})"
        ) from exc

    try:
        validated = FunctionDefinitionList.model_validate(raw_data)
    except ValidationError as exc:
        raise FunctionDefinitionError(
            "Function definitions file does not match the expected schema: "
            f"{path}\n{exc}"
        ) from exc

    if not validated.root:
        raise FunctionDefinitionError(
            "Function definitions file contains no function definitions: "
            f"{path}"
        )

    names = [function.name for function in validated.root]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise FunctionDefinitionError(
            f"Function definitions file contains duplicate function names: "
            f"{duplicates}"
        )

    return validated.root
