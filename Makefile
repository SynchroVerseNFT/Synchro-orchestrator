.PHONY: install test lint

install:
	pip install -e .

test:
	pytest -q
