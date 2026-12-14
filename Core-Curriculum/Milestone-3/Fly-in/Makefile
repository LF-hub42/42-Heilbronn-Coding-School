PYTHON ?= python3
MAP ?= maps/easy/03_basic_capacity.txt
ARGS ?=

.PHONY: install run debug clean lint lint-strict test

install:
	$(PYTHON) -m pip install -r requirements.txt

run:
	$(PYTHON) -m src.main $(ARGS) $(MAP)

debug:
	$(PYTHON) -m pdb -m src.main $(ARGS) $(MAP)

clean:
	find . -type d \( -name __pycache__ -o -name .mypy_cache \
		-o -name .pytest_cache \) -prune -exec rm -rf {} +

lint:
	flake8 .
	mypy . --warn-return-any --warn-unused-ignores --ignore-missing-imports --disallow-untyped-defs --check-untyped-defs

lint-strict:
	flake8 .
	mypy . --strict

test:
	$(PYTHON) -m unittest discover -s tests -t .
