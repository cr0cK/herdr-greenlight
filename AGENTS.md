# herdr-greenlight

## Layout

`README.md` introduces the project. CI and releases live in `.github/workflows/`.
Keep the three required job names in sync with the main branch ruleset.

## Commands

Run `uv sync --locked` for Python 3.14 and the development tools.
The module and its pytest tests live at the project root.
Run `pre-commit install --install-hooks` after cloning. Use `make check` for the
same checks as CI and `pre-commit run --all-files` for the full hook suite.

## Versions and releases

Squash merge with a Conventional Commits PR title. On main, release-please
collects changes into a release PR starting at 0.1.0. Merging it publishes
the tag and GitHub release. Leave the changelog and manifest to release-please.

Before this repository goes public, run `gh-runner remove cr0cK/herdr-greenlight` on
fractal, then delete `CI_RUNNER`. Otherwise a fork could run code on fractal.
