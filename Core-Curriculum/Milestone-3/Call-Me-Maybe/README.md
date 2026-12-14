*This project has been created as part of the 42 curriculum by ekypraio.*

# Call Me Maybe

## Description

Call Me Maybe is a Python project introducing function calling with Large Language Models (LLMs).

The goal is to translate natural language requests into structured function calls using constrained decoding. The program identifies the appropriate function, extracts its arguments and generates JSON output that follows the provided function schema.

The implementation uses Qwen3-0.6B through the provided LLM SDK.

## Instructions

### Requirements

- Python 3.10 or higher
- uv
- Make
- Sufficient storage for the language model

### Installation

```sh
make install
```

Alternatively:

```sh
uv sync
```

The language model must be available locally or downloaded during model initialization.

### Execution

```sh
make run
```

Alternatively:

```sh
uv run python -m src
```

The generated results are stored in `data/output/function_calls.json`.

### Additional commands

| Command | Description |
| --- | --- |
| `make install` | Install dependencies |
| `make run` | Run the application |
| `make debug` | Run the application in debug mode |
| `make lint` | Run Flake8 and Mypy |
| `make clean` | Clean generated cache files |

## Usage

The program supports custom function definitions, input files and output paths.

```sh
uv run python -m src \
    --functions_definition data/input/functions_definition.json \
    --input data/input/function_calling_tests.json \
    --output data/output/function_calls.json
```

### Example output

Numerical operation:

```json
{
  "prompt": "What is the sum of 2 and 3?",
  "name": "fn_add_numbers",
  "parameters": {
    "a": 2,
    "b": 3
  }
}
```

String operation:

```json
{
  "prompt": "Reverse the string 'hello'",
  "name": "fn_reverse_string",
  "parameters": {
    "s": "hello"
  }
}
```

The program generates structured function calls rather than executing the selected functions. All generated calls are stored together in a JSON array.

## Project Structure

```text
call_me_maybe/
├── src/
│   ├── __init__.py
│   ├── __main__.py
│   ├── constrained_decoding.py
│   ├── models.py
│   └── vocab.py
├── tests/
├── data/
│   └── input/
├── llm_sdk/
├── Makefile
├── pyproject.toml
├── uv.lock
└── README.md
```

- `__main__.py`: CLI, input processing, model initialization and output generation.
- `constrained_decoding.py`: Function selection and constrained parameter generation.
- `models.py`: Pydantic models and schema validation.
- `vocab.py`: Tokenizer vocabulary handling.
- `tests/`: Unit tests for decoding and CLI behavior.
- `llm_sdk/`: Provided language model SDK.

## Algorithm

The implementation follows a structured generation pipeline:

1. Load and validate the function definitions and input requests.
2. Select a function using constrained LLM generation.
3. Build a shared schema prompt containing the function description, parameter definitions and user request.
4. Generate the parameter object using token-level constrained decoding.
5. Validate the generated parameters against the function schema.
6. Serialize the results into a JSON file.

### Constrained Decoding

During function selection, available tokens are restricted to valid function name prefixes.

During parameter generation, JSON keys and structural elements are enforced by the decoder. Parameter values are generated according to their expected types and allowed values.

At each generation step, invalid token candidates are excluded. The valid token with the highest model logit is selected.

Previously generated parameter values remain in the model context, allowing subsequent arguments to be generated with additional context.

This approach enforces structural constraints during generation while allowing the model to determine the semantic content. It does not guarantee that the selected function or arguments are semantically correct.

## Design Decisions

The implementation separates function selection, constrained decoding, data validation and command-line execution.

Pydantic is used to validate structured input and represent output data. Generated parameters are also checked against the selected function's schema.

A shared schema prompt preserves context between parameters and reduces inconsistencies caused by isolated argument generation.

Generation limits prevent uncontrolled decoding loops. Atomic output writing prevents incomplete results from being silently presented as successful output.

## Challenges

One of the main challenges was generating valid and semantically correct parameters with a relatively small language model.

Early implementations encountered repetitive token generation, particularly when producing regular expressions.

Different parameter generation approaches were investigated and evaluated. Using a shared schema prompt and a growing parameter object improved generation stability and allowed all provided requests to terminate successfully in the recorded run.

Semantic accuracy remains more challenging than structural validity, especially for regular expressions and replacement strings.

## Performance

The following results were obtained during local testing with Qwen3-0.6B:

| Metric | Result |
| --- | --- |
| Function selection accuracy | 100% (11/11) |
| Exact parameter accuracy | 89.5% (17/19) |
| Fully correct function calls | 90.9% (10/11) |
| JSON and schema validity | 100% (11/11) |
| Successful termination | 11/11 |
| Total execution time | 67.9 seconds |

The results are based on the 11 provided test requests. One request generated `**` instead of `*` as a replacement. Performance and semantic accuracy may vary depending on the input and hardware.

The measurements were obtained using a local evaluation tool and do not represent official evaluation results.

## Testing

The implementation was validated using unit tests, static analysis and real model execution.

The testing strategy covers:

- Function selection
- Constrained token generation
- Parameter types and schema validation
- Generation limits
- Invalid input and error handling
- CLI behavior and JSON output

Run the unit tests:

```sh
uv run python -m unittest discover -s tests -t .
```

Run the linting and type checks:

```sh
make lint
```

The recorded checks passed all 53 unit tests, Flake8 and Mypy.

An additional local evaluation tool was developed to measure function selection accuracy, parameter accuracy, JSON validity and execution time.

## Resources

- [Python Documentation](https://docs.python.org/3/)
- [Pydantic Documentation](https://docs.pydantic.dev/)
- [uv Documentation](https://docs.astral.sh/uv/)
- [JSON Specification (RFC 8259)](https://www.rfc-editor.org/rfc/rfc8259)
- [Python Regular Expressions](https://docs.python.org/3/library/re.html)
- [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B)
- Provided 42 project subject and LLM SDK

### AI Usage

The project was developed through independent work, research, and peer learning. AI was used as a supporting tool for technical research, implementation, code reviews, debugging, testing, and documentation, particularly in the areas of constrained decoding and parameter generation.
