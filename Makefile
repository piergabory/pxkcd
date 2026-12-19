.PHONY: check lint format-check type-check test format

check: lint format-check type-check test

lint:
	ruff check .

format-check:
	ruff format --check .

type-check:
	python -m mypy

test:
	python -m unittest discover -s tests -v

format:
	ruff format .
