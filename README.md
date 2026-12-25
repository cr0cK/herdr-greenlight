# herdr-greenlight

A [herdr](https://herdr.dev) plugin that shows your open pull requests with their CI
status and your coding agents' quotas in one terminal screen, on the desktop and on the phone.

![The list of pull requests with the quotas, next to a pull request's detail](docs/images/desktop.png)

On a narrow screen, the same in one column:

<p>
  <img src="docs/images/phone-list.png" width="32%" alt="Quotas and pull requests on a phone">
  <img src="docs/images/phone-detail.png" width="32%" alt="A pull request's checks, labels and description on a phone">
  <img src="docs/images/phone-settings.png" width="32%" alt="The settings on a phone">
</p>

## Install

Requires **herdr 0.9.5+**, **Python 3.10+** reachable as `python3` (standard library only), on Linux
or macOS. `gh` is used for pull requests, and each coding agent's CLI (`claude`, `codex`, `agy`) for
its quota.

Install the plugin:

```sh
herdr plugin install cr0cK/herdr-greenlight
```

## Key binding

Add this binding to herdr's `config.toml`, then run `herdr server reload-config`:

```toml
[[keys.command]]
key = "prefix+alt+g"
type = "plugin_action"
command = "cr0ck.greenlight.open"
description = "Greenlight: pull requests and agent quotas"
```

Press `prefix+alt+g` to open the full-screen popup. Press `q` or `Ctrl+C` to close it, or `Esc` from the list.

## Configuration

Tap **Settings** or press `s` to choose agents, set the yellow warning threshold, reorder accounts,
or leave out accounts and repositories. Tap a box or use `↑` and `↓` then `Space` or `Enter`.
Use `-` and `+` to adjust the threshold or move an account. Each change saves immediately.
**Back**, `Esc`, or `←` returns to the previous screen. A filter change reloads the list on return.

Settings live in an optional `config.json` inside `herdr plugin config-dir cr0ck.greenlight`. Without
it, defaults apply.

```json
{
  "author": "@me",
  "order": ["my-org", "my-account"],
  "exclude": ["archived-org", "my-org/noisy-repo"],
  "threshold": 80,
  "hide_agents": ["agy"],
  "agents": [{"command": "claude-work", "type": "claude"}]
}
```

- `author` (default `"@me"`): GitHub login whose open pull requests are listed.
- `order` (default `[]`): accounts and organizations to show first, in that order.
- `exclude` (default `[]`): up to 100 entries to leave out of the search, each an `owner` or
  `owner/name`.
- `threshold` defaults to 80. Choose a whole percentage from 50 to 100. Usage turns yellow at
  that rounded percentage and red at 100.
- `hide_agents` defaults to `[]`. List any built-in commands to skip (`claude`, `codex`, `agy`).
- `agents` defaults to `[]`. Add up to five commands. Each `type` names the built-in command
  whose protocol it uses. Use a command name (letters, digits, `.`, `_`, `+`, `-`) or a path
  starting with `/` or `~/` and containing no colon. Final names must be unique ignoring case and
  cannot be Claude, Codex or Antigravity. Links to the same built-in executable are skipped.

Greenlight looks in `PATH`, then `~/.local/bin`. The vertical mark shows how much of the quota
window has passed. Quotas refresh hourly and on opening if the last attempt was over five minutes
ago. Press `r` or tap **Refresh** to read both quotas and pull requests.

## Phone

A phone terminal attached to herdr shows the same screen, from 36 columns and 10 rows. The layout
adapts to the width: one column with large tap targets under 100 columns, two from 100. Taps and
drag-to-scroll work when that terminal sends them as mouse events, and links when it supports OSC 8.

## Development

```sh
git clone https://github.com/cr0cK/herdr-greenlight.git
cd herdr-greenlight
uv sync --locked
pre-commit install --install-hooks
herdr plugin link "$PWD"
make check
```

`make check` runs `ruff check`, `ruff format --check`, the UI composition check
(`scripts/check_ui.py`), and `pytest`. Open a pull request with a Conventional Commits title; once CI
passes, squash merge it into `main` and release-please prepares the next release.

## License

[MIT](LICENSE)
