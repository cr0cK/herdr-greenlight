# herdr-greenlight

## Layout

| Path | Holds |
| --- | --- |
| `herdr-plugin.toml` | Plugin manifest: `open` action, `monitor` pane, and `version` |
| `bin/gl.py` | Entry script (old Python 3 syntax compatible for the 3.10 version check) |
| `bin/greenlight/` | Engine (`events.py`, `terminal.py`, `loop.py`), manifest reader, and `app.py` |
| `bin/greenlight/ui/` | Design system: `tokens.py`, `text.py`, `grid.py`, `components.py` (presentation only) |
| `scripts/check_ui.py` | Composition check enforcing the design system boundary outside `ui/` |
| `docs/specs/` | Specs (`MON.md`) and mockup kit (`mockups/kit.js`, `mockups/MON.kit.js`, `mockups/MON.html`) |
| `tests/` | pytest suite (engine, design system, kit rules, composition check, and PTY tests) |

CI and releases live in `.github/workflows/`. Keep the three required job names (`Check`,
`Pre-commit hooks`, `Conventional Commits title`) in sync with the main branch ruleset.

## Rules

- **Python 3.10+ standard library only** at runtime. Dev dependencies stay `ruff` and `pytest`.
- **Design system boundary.** All colors, text attributes, escape sequences, cell writes, box/block
  glyphs, and layout numbers live in `bin/greenlight/ui/`. Code outside `ui/` composes components
  only; `scripts/check_ui.py` enforces this.
- **Nothing personal in the code.** No hardcoded paths, users, or hosts.
- **Isolated herdr only.** Never run commands against the user's running herdr server.

## Commands

Run `uv sync --locked` for the development tools. Run `pre-commit install --install-hooks` after
cloning.

```sh
make check  # ruff check, ruff format --check, scripts/check_ui.py, pytest
UV_PYTHON=3.10 UV_PROJECT_ENVIRONMENT=.local/venv310 uv run --locked python -m pytest -q
pre-commit run --all-files
```

## Versions and releases

Squash merge with a Conventional Commits PR title. On `main`, release-please collects changes into a
release PR starting at `0.1.0` and keeps `pyproject.toml`, `uv.lock`, and `herdr-plugin.toml` in
sync. Merging it publishes the tag and GitHub release. Leave the changelog and manifest to
release-please.

Before this repository goes public, run `gh-runner remove cr0cK/herdr-greenlight` on
fractal, then delete `CI_RUNNER`. Otherwise a fork could run code on fractal.
