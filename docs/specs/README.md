# Specs

The specs of this repository, one file per spec code, follow the **spec delivery process** of the
`sdp` Claude Code plugin: `sdp:spec` designs a spec and its plans, `sdp:approve` gates them and
arbitrates the outbox, and `sdp:exec` implements the approved plans as stacked PRs. Each spec's
delivery is recorded as stamps in its tracking issue.

## Project settings

- **Owner**: `cr0cK`.
- **Releases**: release-please opens the release PR from Conventional Commits; each spec ships in
  one minor version, and its `version` is that series, vX.Y.
- **Commits and PR titles**: Conventional Commits, squash-merged; a spec PR is `docs:`, a plan PR is
  usually `feat:`.
- **Sibling project**: [`herdr-sdp-viewer`](https://github.com/cr0cK/herdr-sdp-viewer), the owner's
  other herdr plugin. Plugin practices follow it: Python 3.10+ with the standard library only,
  `python3 bin/<script>.py` in the manifest, pytest with a stub `gh`, nothing personal in the code.
  Repository practices (hooks, CI, releases) come from the `new-repo` template instead.
- **Design**: a terminal screen, drawn by the plugin in cells, on a desktop terminal and on the
  phone through [herdr-anywhere](https://github.com/cr0cK/herdr-anywhere)'s `PLG` spec. `MON-P1`
  creates the design system: `bin/greenlight/ui/`, its components and `tokens.py`.
  - Mockups use a kit, `docs/specs/mockups/kit.js`: a page cannot render the target's components.
  - The target draws characters of one or two cells, 16 theme colors, 24-bit colors, bold, dim,
    italic, underline, reverse, and links. It has no font size, no image, no partial cell, no hover on a
    phone.
- **Checks**: `make check` (ruff, the tests, and, from `MON-P1`, the composition check
  `python3 scripts/check_ui.py`). A visible change is also run in an isolated herdr session
  (`herdr --session <name> server`, never the user's running server), at 48x40 and 120x40.
- **Live stack**: an isolated herdr, never the user's. Plugins are registered per user, for every
  session, so it runs with a temporary `HOME` and none of the caller's `HERDR_*` variables:
  `herdr server` there, then
  `herdr plugin link <worktree>`, then, as the phone does, `herdr plugin pane open --plugin
  cr0ck.greenlight --entrypoint monitor --placement tab --no-focus --workspace <id>`. Add
  `--env HOME=<real home>` when `gh` and the agents must be signed in: the plugin's own settings and state
  stay in the temporary one. `herdr terminal
  session control <terminal_id> --takeover --cols 48 --rows 40` attaches to it. Stop that server when done.
- **Reviewers**: Codex read-only (`command codex exec -s read-only -C <worktree> ... < /dev/null`),
  then Gemini (`command agy -p ... --mode plan --sandbox < /dev/null`), then a fresh-context agent.

## Specs

- `MON` (2026-12-24): the monitor: the user's open pull requests with their CI, and the agents'
  quotas, in one screen that fits a desktop and a phone. Tracking issue #4.
