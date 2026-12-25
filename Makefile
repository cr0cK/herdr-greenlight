.PHONY: check

check:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked python scripts/check_ui.py
	uv run --locked python -m pytest -q
