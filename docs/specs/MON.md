---
code: MON
status: done
version: v0.1
created: 2026-12-24
amended: [v0.2]
tracking: "#4"
design-read: ab212b2
---

# herdr-greenlight — MON specification

`MON` is the plugin's one screen: the user's open pull requests with their CI, and how much of their
coding agents' quotas is used. It brings two parts of
[Greenlight](https://github.com/cr0cK/greenlight), the owner's GNOME extension, to herdr, so they can
be read on any machine that runs herdr, and on a phone, where the owner's phone app for herdr shows a
plugin's screen as it is (its spec `PLG`). The mockup is [`mockups/MON.html`](mockups/MON.html).

## 1. Scope

- In scope: the plugin and how it opens (§2), the screen and its two layouts (§3), touch, mouse and
  keys (§4), the pull requests (§5), a pull request's detail (§6), the quotas (§7), refreshes and
  what is kept (§8), the settings and their page (§9), and failures (§10).
- The rules on statuses, windows, pace and the agents' commands are Greenlight's (`PRM`, `QOP`,
  `QTA`, `CAG`). They are restated here in full: nothing needs to be read there.
- Out of scope:
  - Greenlight's routines: they are one machine's timers;
  - notifications: the plugin runs only while its screen is open;
  - quick open;
  - writing to GitHub: merge, rerun, review;
  - GitHub Enterprise hosts;
  - from Greenlight's own filters: every author at once, and the warning on an owner GitHub no longer
    finds. Its list of watched owners becomes the reverse, a list of what to leave out (§9), so a new
    organization shows without a visit to the settings;
  - Windows: the screen needs a Unix terminal (`termios`);
  - publishing PR or quota values as herdr metadata tokens, which the phone app once planned to read:
    its `PLG` shows this screen instead.
- The plugin never reads, stores or sends a credential. It asks `gh` and each agent's own command.

## 2. The plugin

- `herdr-plugin.toml`: id `cr0ck.greenlight`, name `Greenlight`, `min_herdr_version` `0.9.5`,
  platforms `linux` and `macos`.
- One screen: the `[[panes]]` entry `monitor`, titled `Greenlight`, a popup of the whole terminal. The
  phone opens the same entry in a tab (`PLG` §3).
- One action, `open`, titled `Pull requests and agent quotas`, opens that entry. The README gives the
  key binding to add, `prefix+alt+g`.
- It runs on Python 3.10 or later, reached as `python3`, with the standard library only. `gh` is
  needed for the pull requests, and each agent's command for its quota.
- An older Python prints one line, `Greenlight needs Python 3.10 or later.`, and waits for a key.
- It reads its environment from herdr: `HERDR_PLUGIN_CONFIG_DIR` (§9) and `HERDR_PLUGIN_STATE_DIR`
  (§8). Without the first, the defaults apply; without the second, nothing is kept.

## 3. The screen

- The plugin draws the screen itself, on the terminal's alternate screen, and restores the terminal
  when it ends, on an error or a signal too.
- It has two layouts, chosen by the width alone, again at each resize:
  - **Narrow**, under 100 columns: one column, one page at a time, the home page or a pull request's
    detail. (`HOME`, `DETAIL`)
  - **Wide**, from 100 columns, in two equal columns: the pull requests on the left; on the right, the
    quotas, then the detail of the selected pull request. (`WIDE-HOME`, `WIDE-DETAIL`)
- **Header**, always in view: `Greenlight`, the age of the pull requests (`updated 2 min ago`; in the
  narrow layout, `2 min ago`), **Settings** (§9), and **Refresh**, which reads `Refreshing…` while
  anything is being read. **Settings** does not move when it does.
  - On the narrow detail, the header holds **Back** and the pull request's `<repository> #<number>`
    instead.
  - On the settings page, it holds **Back**, `Settings`, and at the right, dim, the plugin's version
    (`v0.1.0`), the one of `herdr-plugin.toml`. In the wide layout, they are over the right column, and
    `Greenlight` and the age stay over the left one.
  - It is 3 rows: a blank one, the text, and a line across the screen.
- **The narrow home page**, under the header, scrolls as one: the quotas, then the pull requests. The
  quotas come first because they are a few lines, while the list can be long.
- In the wide layout, each column scrolls as one page: the quotas go up with the detail, so nothing is
  ever out of reach on a short screen. Selecting another pull request puts the right column back at its top.
- One blank row separates the header from what is under it, and a message from what follows it.
- In the wide layout, a vertical line separates the columns: `│`, or `┃` while the right one has the focus.
  The detail there starts with a heading, `<repository> #<number>`.
- A resize keeps the selection, the open detail, and the first row in view. Going from wide to
  narrow shows the detail when it had the focus (§4) and there is one, else the home page.
- Under 36 columns or 10 rows, the screen shows only `Too small`. From 36 to 47 columns, which a phone gets
  with a larger text, the narrow layout gives way in this order, each step only when a line would not fit:
  - in the header, the age goes, then one of the two blank cells before **Refresh**; on the settings page,
    the version;
  - on a quota's line, the word `resets`, then cells of the bar, down to 5, then the word `in`;
  - on a pull request's second line, at any width, the labels, then the counts, from the last, but the one
    that names a failed or pending status, then the end of the repository's name, then `Draft` or `Ready`.
- What is not in the header nor in the list goes on to the lines below, at any width, whole pieces at a
  time: the labels of a detail, its state, author and age, its additions and deletions after the branches,
  the counts of the CI, and the words of a message. Only a piece longer than a line is cut (below).
- **Colors** come from the terminal's own 16, so the screen follows the desktop's theme and the
  phone's. The background is the terminal's own everywhere, since the 16 hold no tint of it, but under a
  label or a badge, and under **Open on GitHub**, drawn in reverse. Only a label, a badge and a status sign
  have a color of their own (§5). A color never says something alone: a sign or a word says it too.
- **Each role has its color**, held by `tokens.py`: accent cyan; success, additions and **Open on
  GitHub** green; warning, a detail's `Draft` and the pending yellow; danger and deletions red; branches
  and code magenta; a link blue and underlined. Strong text is the default color in bold, muted text the
  default one dim, since a theme's bright black can be unreadable. All are the normal colors, never the
  bright ones.
- With `NO_COLOR` set, no color is written, a label's or a badge's included, which is then drawn in
  reverse, as **Open on GitHub** is. Bold, dim, italic, underline and reverse stay.
- **Text from outside** (titles, labels, names, descriptions, messages of a command) has its control
  characters removed before it is drawn, so it can never drive the terminal. A line break in a
  one-line text is a space.
- A text too long for its place is cut with `…`, on a whole character, wide ones counted as two
  cells. Text never wraps in a row of the list.
- A character's width is the one herdr counts, by whole grapheme: a joined emoji, or one followed by a
  variation selector, takes two cells, and a combining mark none.
- Dates and times are the host's.

## 4. Touch, mouse and keys

- Everything can be done by tapping. A target acts on release, when the press began on it.
- A control in the narrow layout is at least 3 rows tall and 6 columns wide, its blank cells included,
  or 2 rows on the settings page (§9). The header is 3 rows tall, and so is each pull request. A link
  inside a description is as small as its text.
- **A tap on a pull request** opens its detail; in the wide layout, it shows it on the right.
- **The wheel**, which is what a drag on the phone sends (`PLG` §6), scrolls what is under the pointer,
  one row for each step.
- **Open on GitHub** is both a link (OSC 8) and a target:
  - on the phone, a tap on it opens the link on the phone, and never reaches the plugin (`PLG` §6). The
    phone's system picks the app: GitHub's when it is installed and handles its links;
  - on a desktop, a click opens the host's browser. Ctrl+click does the same: herdr does not open the links
    of a popup itself.
  - A link in a description is the same: a link and a target, with the same failure.
  - The phone also opens an address written in full in a title, instead of the pull request: accepted.
- **Keys**:

  | Key | On the list | On a detail |
  |---|---|---|
  | `↑` `↓` | select the previous or next pull request | scroll one row |
  | `PgUp` `PgDn` | move by a page | scroll by a page |
  | `Home` `End` | first, last | top, bottom |
  | `Enter`, `→` | open the detail | – |
  | `Esc`, `←` | `Esc` closes the plugin | back to the list |
  | `o` | open the selected one in the host's browser | open it in the host's browser |
  | `r` | refresh | refresh |
  | `s` | open the settings | open the settings |
  | `q`, `Ctrl+C` | close the plugin | close the plugin |

- The wide layout has a focus, on the list or on the detail, which these keys follow. `Enter`, `→` or a
  tap on the detail gives it to the detail; `Esc`, `←` or a tap on the list, to the list. The list has
  it at the start, with its first pull request selected.
- Every pull request starts with two blank cells. The selected one has a bar there, on its first two rows:
  `▌` while the list has the focus, `│` otherwise. The narrow layout draws it only once a key has moved it.
- On the narrow home page, `↑` on the first pull request scrolls up to the quotas, one row at a time, and
  `↓` scrolls down until the selection is in view again. With no pull request, both scroll the page.
- **The selection follows its pull request**, not its place, when a refresh moves it. When it leaves the
  list, the one that takes its place is selected, or the last one, and the wide right column shows it at
  once. But a detail being read, open in the narrow layout or with the focus in the wide one, stays on
  what it shows (§6) until the user goes back to the list. `o` opens what is shown.
- In the wide layout, the right column takes the focus and scrolls even with no pull request, for the
  quotas.
- Arrows are read in both forms a terminal sends (`ESC [ A` and `ESC O A`). A lone `Esc` acts after
  50 ms without a following byte.
- **The host's browser** is `xdg-open`, or `open` on macOS, started without a shell. When there is
  none, or no display on Linux, or it fails, the link is sent to the clipboard of the user's terminal (OSC 52),
  on their own machine when herdr is remote, and a line at the bottom reads
  `No browser opened on this host. The link was sent to your clipboard.` for 5 seconds. (`WIDE-NO-BROWSER`) The terminal does not
  answer, so the line says sent, not copied.

## 5. Pull requests

- The list holds the open pull requests of `author` (§9), `@me` by default, in repositories that are
  not archived: the 30 most recently updated. When GitHub has more, the list ends with
  `Showing the 30 most recently updated of <n>.`
- They are grouped by owner, under `<owner> · <n>`. The user's own account comes first, then the
  others by name; the accounts of `order` (§9) come before them all, as it says. A group is sorted by last
  update.
- A pull request takes 3 rows, the third blank:
  - the status sign, a `#<number>` badge, the title in bold, and at the right edge a
    `CI <passed>/<total>` badge in the status color;
  - the repository without its owner, a `Draft` or `Ready` badge, a badge for each count that is not zero
    (`<n> failed`, `<n> pending`, `<n> skipped`, `<n> cancelled`), then as many labels as fit, then `+<n>`
    for the others, and at the right edge the age of the last update.
- **A badge** is white bold text on a filled background, which ends in half cells, as a label's does. Its
  colors, and the signs', are those of Greenlight, with a brighter red sign, the same in every theme:

  | Color | Badge | Sign |
  |---|---|---|
  | Number | `#3c5268` | |
  | Ready | `#315b7e` | |
  | Green | `#276746` | `#26a269` |
  | Yellow | `#805d0c` | `#e5a50a` |
  | Red | `#922c31` | `#e01b24` |
  | Grey: `Draft`, skipped, cancelled, and a status in grey | `#55565e` | `#77767b` |

- A label has its GitHub color as background, and dark or light text by its brightness (over 150 on
  ITU-R BT.601's 0 to 255 scale: dark). A missing or malformed color reads as a neutral badge.
- **The status**, from the checks of the last commit:

  | Status | Sign | When |
  |---|---|---|
  | Checks failed | `●` red | at least one failed |
  | Checks in progress | `●` yellow | else, one is pending, or unknown |
  | Checks cancelled | `⊘` grey | else, one was cancelled |
  | Checks green | `●` green | else, at least one passed |
  | Checks skipped | `–` grey | every one was skipped |
  | No checks | `●` grey | there is none; the badge reads `No CI` |
  | Checks unavailable | `?` grey | before any other: GitHub answered with an error on any of them; the badge reads `CI ?` |

  - Failed: a conclusion `FAILURE`, `TIMED_OUT`, `STARTUP_FAILURE` or `ACTION_REQUIRED`, or a commit
    status `FAILURE` or `ERROR`. Skipped: `SKIPPED` and `NEUTRAL`. `STALE` counts as cancelled.
  - The total counts them all, skipped ones included; so `passed` can stay under it on a green one.
  - A commit status given several times counts once, by its context: the last created.
  - A check run several times counts once: the same name, workflow (its `id`) and event, a missing one being
    equal to a missing one. The one that has not started yet is the latest, else the one that started
    last; between two that have not started, the last listed.
  - GitHub returns 100 checks at most. Beyond, the status and the counts come from the totals GitHub
    gives by state, where a check run again may count twice, and only names among the 100 are shown.
    Totals that do not add up to all the checks never make a pull request green: the rest is pending.
- **Reading**: one `gh api graphql --hostname github.com` request gives the list with all that §5 and
  §6 show, so a detail opens at once, offline too. Values travel as variables, never in the query's
  text.
- An answer that holds the list is read even when `gh` exits with an error: one repository GitHub
  refuses never empties the list. A pull request it left out is absent. An answer without the list is a
  failure (§10), and the last one stays.
- With none, the list reads `No open pull request.` (`HOME-EMPTY`)

## 6. A pull request's detail

- From top to bottom (`DETAIL`):
  - the title, whole, on as many lines as it takes;
  - `Open` or `Draft`, the author, and the age of the last update;
  - `<head> → <base>`, and `+<additions> −<deletions>`;
  - the labels, all those read (6 at most), then `+<n>`;
  - the CI: its status in words, a bar split into passed, failed, pending and the rest, and the counts
    that are not zero. Under it, the names of the failed checks, 5 at most, then `+<n> more`,
    counted from the totals; then those of the pending ones, the same way, each after a sign, `✗` red or `●`
    yellow. When the
    checks are unavailable, or there is none, the status stands alone, with no bar and no count;
  - **Open on GitHub**, a button of the same size in both layouts, 24 columns wide at the left of the text.
    It is a target and a link over 3 rows, and looks 2 tall: `▄` fills half of the first row, and `▀` half of
    the last;
  - the description.
- The button comes before the description, so a phone shows it without scrolling when the title and
  the failed checks are short.
- **The description** is Markdown, drawn as headings, paragraphs, nested lists, task boxes, quotes,
  code, tables, rules, bold, italic and links. Images read `[image: <alt>]`.
  HTML comments are left out, and other tags are dropped, their text kept. An `http` or `https` link
  is a link on the screen; any other scheme is plain text. A rule is a dim `─` line as wide as the text, the
  separator of the headings.
- **A table** is drawn in columns, two spaces apart and aligned as its source says: its header in bold
  over a dim `─` line, then its rows. A cell is Markdown too, its links included. When the table is
  wider than the text, its widest columns are narrowed and their cells wrap, down to 12 columns each or to
  their longest word, which is never cut. When that is still too wide, each row becomes a list of its cells,
  one under the other, each after its column's name in dim, with an empty line between two rows.
- It is cut at 20,000 characters, then ends with `Cut here. Open on GitHub to read the rest.` An
  empty one reads `No description.`
- A refresh redraws the detail in place, its scroll kept. When the pull request is no longer in the
  list, the detail stays as it was, under `No longer in the list: merged, closed or filtered out.`
  (`DETAIL-GONE`)

## 7. Agent quotas

- Three agents: Claude (`claude`), Codex (`codex`) and Antigravity (`agy`, for its Gemini models). An
  agent whose command is not on the host is not shown. The settings add commands (§9) and turn agents
  off.
- Each agent shows its name, then one line per window it reports, labelled by its length: `5 h`,
  `Week`, else `<N> d`, `<N> h` or `<N> min`; `Quota` without a length:

  ```text
  Claude
    Week  ▅▅▅▅▅▅│▅▁▁▁▁   70 %  resets Mon 07:00
  Antigravity
    5 h   ▅▅▁▁▁▁▁▁▁│▁▁   18 %  resets in 1 h 17 min
    Week  ▅▅▅▅▅▅▅│▅▅▅▁   94 %  resets Sun 18:42
  ```

- **The bar** fills with the used share. It is green under `threshold` (§9), yellow from it, red at
  100 %, dim when the reading is old after a failure. Percentages are rounded to a whole number, a half
  going up, and the colors follow the rounded one. The used part is `▅`, the rest `▁`, so two lines
  never touch; the CI's bar (§6) is drawn the same way.
- **The pace mark** (`│`) shows the share of the window that has passed:
  `clamp(1 − (reset − now) / length, 0, 1)`. A fill past the mark is spending faster than the window
  allows. No length or no reset, no mark.
- A reset under a day away reads as a duration, a later one as a weekday and a time. In the narrow
  layout, the word `resets` is left out when the line would not fit. A window whose reset has passed
  reads `reset · waiting for a new reading`, with no bar and no percentage.
- The agents come as Claude, Codex, Antigravity, then the added ones in their order.
- **Unavailable**: an agent that is not signed in, not on a subscription, or that answers in an unknown
  form shows one dim line in place of its windows, which says what to do (§10). Its last reading is
  forgotten. An added command that is not found shows such a line too. (`HOME-QUOTA-PROBLEMS`)
- **A failure that may not last** (a timeout, a crash, a command that cannot start) keeps the last
  reading, dimmed, and a line under it: `<cause> · last reading <age>`. With no reading yet, the line
  is the cause alone.
- With no agent on the host, the section reads `No agent found on this host.`

### Reading an agent

- A command is looked for in `PATH`, then in `~/.local/bin`, and runs from the home directory, with
  its own directory, `~/.local/bin` and the inherited `PATH`, in that order. It is started from an
  argument list, never through a shell.
- Every agent gives windows of a slot, a length, a used share, and a reset time in whole epoch seconds.
  A share is brought between 0 and 100; a window with no numeric one is left out. A length or a reset
  that does not parse, or is not above zero, counts as none. Of a slot given twice, the first
  window kept is the one shown. Lines
  follow the order of the slots below.
- An answer is read before the exit code, and an exit by a signal before its code. The causes with no
  text of their own are `reported an error`, and `answered with something that is not JSON`.
- **Claude**: `claude -p /usage --no-session-persistence --output-format json --settings
  {"disableAllHooks":true}`, 30 seconds. It costs no token and saves no session.
  - `is_error` true is a failure, its cause the first line of `result`. Otherwise a non-zero exit, or
    an output that is not JSON, is a failure.
  - A `result` that does not start with `You are currently using your subscription` is not on a
    subscription. One that does, with no window line, is an unknown form.
  - The lines `Current session: N% used … resets <time> (<zone>)` (`session`, 5 hours) and `Current week
    (all models): N% used … resets <date>, <time> (<zone>)` (`week`, 7 days) are the windows. Other text
    can stand between the share and the reset, such as `day 4 of 7`. The share can have decimals, and the
    reset can be missing. Per-model lines are ignored.
  - A reset is in its named zone. A time alone is its next occurrence, or today's when it is less than a
    minute past. A date is in this year, or the next one when it is more than a day past.
- **Codex**: `codex app-server`, 15 seconds. Three JSON lines go at once, with standard input kept
  open, since closing it ends the server: the request `initialize` (id 1, `clientInfo` `{name:
  "herdr-greenlight", version}`), the notification `initialized`, the request
  `account/rateLimits/read` (id 2). Other messages in the answer are skipped. Then the pipes are
  closed and the process gets SIGTERM.
  - The windows are `primary` and `secondary` of the `codex` entry of `result.rateLimitsByLimitId`,
    or of `result.rateLimits` when that map is absent: `usedPercent`, `windowDurationMins`,
    `resetsAt` in epoch seconds.
  - An error to `initialize` is always a failure. In the answer to id 2, an error about authentication is
    not signed in; an unknown method is too old a Codex; an answer with no window, or a map without
    `codex`, has no quota. Any other error is a failure.
- **Antigravity**: `agy -p /usage --output-format json`, standard input closed, 30 seconds.
  - Signed out, it opens a browser through `xdg-open` and waits. So it runs with a directory first in
    its `PATH` that holds an `xdg-open` that does nothing, which the plugin writes in its state
    directory, or in a temporary one without it or when it cannot be written there. The directory holds
    the same file as `open`, for macOS. When it can be written in neither, `agy` is not run, and that is
    a failure: `could not start: <reason>`.
  - A line of standard error, or an error of the answer, with one of these, whole words in any case, is
    not signed in, and ends the process at once: `authentication required`, `authentication failed`,
    `unauthorized`, `unauthorised`, `unauthenticated`, `not logged in`, `not signed in`.
  - A `status` other than `SUCCESS` is a failure, its cause the first line of `error`, else of
    `response`, else the status. An output that is not JSON is a failure after a non-zero exit, and
    an unknown form after a zero one.
  - The windows are the buckets `gemini-5h` and `gemini-weekly` of `command.data.groups[].buckets`:
    5 hours and 7 days long. The used share is `(1 − remaining_fraction) × 100`, the reset `reset_time`,
    an ISO 8601 time with its zone, `Z` included, and maybe a fraction of a second. No `groups` is an
    unknown form; no such bucket, no quota.
- Each command runs in a process group of its own. One that passes its time reads `timed out`, and its
  group gets SIGTERM, then SIGKILL 2 seconds later. The same is done when the plugin ends, its tab closed
  under it (SIGHUP) included. A wrapper that detaches what it runs from its group is not followed.

## 8. Refreshing, and what is kept

- **At opening**, the screen shows at once what was kept, with its age, then reads what is due. With
  nothing kept, the pull requests read `Loading…`, and so does each agent found. (`HOME-LOADING`)
- **Due**: the pull requests, at opening and every 2 minutes; an agent's quota, at opening when its
  last try is over 5 minutes old, and every hour. **Refresh** and `r` read everything at once.
- Reads run in the background: the screen never waits for one, and each agent's result shows as it
  comes. A read already under way is not started twice; a refresh asked for meanwhile joins it, and
  starts the others: **Refresh** and `r` always act. But a read of the pull requests started with
  another `author` or `exclude` than the present one is dropped, its answer neither shown nor kept, and
  a new one starts.
- Ages and durations are redrawn every 30 seconds. Nothing is written to the terminal when nothing
  changed.
- **Kept** in the state directory: the last list, and each agent's last reading, the outcome of its last
  try, its message included, and when it was. So an agent that was unavailable shows its line at the next
  opening too, never `Loading…` with no read due. The files
  are readable by the user alone, since they hold text of private repositories, and are replaced
  whole, so two screens open at once never leave half a file. A file that cannot be read counts as
  absent; one that cannot be written changes nothing on the screen.
- The list kept is shown only when it was read with the same `author` and `exclude` (§9), and
  for the same GitHub account: the request asks GitHub for its login, and the opening compares it with
  the active one of `gh config get user --host github.com`, which reads no network. No answer, or
  another login, and the list waits for the first read. So it does when `GH_TOKEN` or `GITHUB_TOKEN` is
  set, since `gh` then uses that account instead.
- An agent is known by its type and its command, for what is kept and for reads under way. What is kept
  for one that left the settings is dropped.

## 9. Settings

- Without any setting, every default applies: no setup is needed. The **settings page** changes what is
  changed most; the file holds everything.
- The file is an optional `config.json` in the plugin's config directory (`herdr plugin config-dir
  cr0ck.greenlight`), read at opening:

  | Key | Default | Meaning | On the page |
  |---|---|---|---|
  | `author` | `"@me"` | a GitHub login, whose pull requests are listed | no |
  | `order` | `[]` | the accounts and organizations to show first, in this order | yes |
  | `exclude` | `[]` | up to 100 to leave out: a repository as `owner/name`, or a whole `owner` | yes |
  | `threshold` | `80` | the share, 50 to 100, from which a bar turns yellow | yes |
  | `hide_agents` | `[]` | built-in agents not to read: `claude`, `codex`, `agy` | yes |
  | `agents` | `[]` | up to 5 more commands, each `{"command": …, "type": …}` | no |

- An added command is a name (letters, digits, `.`, `_`, `+`, `-`), or a path starting with `/` or `~/`
  and without `:`; its `type` is `claude`, `codex` or `agy`, the agent it runs,
  whose rules it follows. It shows under its last path component, such as `claude-work`. One that is not
  an executable file on this host is valid, and shows as not found (§10).
- `agents` is not valid when two entries have the same command, or the same name in any case, or when a
  name is `Claude`, `Codex` or `Antigravity` in any case. An entry whose file, links followed, is the one
  the built-in agent of its type runs is not read twice: it is left out.
- `exclude` goes in the search itself, so the 30 are always the right 30. Names compare in any case. One
  that GitHub no longer knows changes nothing.
- An account's name is letters, digits and single `-` inside, 39 characters at most (or `@me`, for `author`
  alone); a repository's name after it is letters, digits, `.`, `_` and `-`. The same name twice in a key, in
  any case, counts once, the first. GitHub's own case is the one shown. `threshold` is a whole number.
- **A key that is not valid** (a wrong type or range, a malformed name) shows one line under the header,
  `config.json: <key> is not valid.`, for the first such key in the table's order; an unknown key is
  ignored. (`HOME-CONFIG`)
  - For `author` or `exclude`, the list is not read, so it never shows more than was asked:
    `Pull requests are not read. Fix config.json, then open Greenlight again.`
  - Any other key takes its default.
  - A file that is not a JSON object, or cannot be read, reads `config.json is not valid JSON.` or `config.json
    could not be read.`, and the list is not read.

### The settings page

- **Settings** or `s` opens it, in the right column in the wide layout, where the button is: a phone that
  shows a part of a wide screen sees it at once. **Back**, `Esc` or `←` returns to
  what was shown, at the same place; when that was a detail emptied meanwhile, to the home page, or to
  the list in the wide layout. It scrolls as one page, at most 60 columns wide, and keeps what it shows
  on a resize. (`SETTINGS`, `WIDE-SETTINGS`)
- In the wide layout, the list stays in the left column and still scrolls. The settings have the focus,
  and the keys. A tap on a pull request closes them and shows it.
- **Opening it reads the file again**, and what it says applies at once, as at the plugin's opening, its
  errors shown or cleared. When `author` or `exclude` is no longer the list's, that is a change like one
  made on the page.
- A control takes 2 rows, its text on the first, and a box is a target over the whole width up to the
  arrows. A wrong tap costs one more tap, so the rows are closer than elsewhere (§4).
- It has two sections:
  - **Agents**: a box for each built-in agent found on the host, `[x]` when it is read, then
    `Yellow from <n> %` with **−** and **+**, by 5, to the next multiple of 5, from 50, which has no **−**,
    to 100, which has no **+**. An agent not found is not there. With none, `No agent found on this host.`
    takes the place of the boxes.
  - **Accounts and repositories**: a box for each account, `[x]` when it is not left out, with **↑** and
    **↓** that move it, and under it a box for each of its repositories. An account left out hides its
    repositories, and keeps what they were. The first account has no **↑**, the last no **↓**.
- The accounts and repositories are those of the open pull requests of `author`, `exclude` put aside, the
  100 most recently updated, read each time the page opens; and those that `order` and `exclude` name.
  Accounts come in the order of §5, repositories by name. While they are read, the ones known already
  show, with `Loading…` under them. When it fails, §10's message is there instead. With none at all, the
  section reads `No open pull request.`
- **Each change applies and is saved at once**: there is nothing to confirm. The file is read again,
  that one change is made in it, and it is replaced whole, at the end of its links when it is one,
  readable by the user alone. So what another screen or an editor changed before stays, and so does a
  key the plugin does not know, and all that the file then says applies, as at the opening of the page.
  Of two saves at the very same instant, the last one wins: there is no lock.
  - Ticking a box takes out every entry of that name, in any case. Moving an account writes in `order`
    every account shown, then those the file names that the page did not show yet.
  - A new order sorts the list again, with nothing to read. An agent hidden while it is read has its
    command ended as in §7, with nothing shown nor kept; shown again, it is read at once, its last try
    however recent.
  - An account or a repository changed empties the list, kept one included, and the detail with it. The
    pull requests are read again, once, when the page closes, never while it is open: the list beside it
    reads `Pull requests are read when Settings closes.`, then `Loading…`. When that read fails, its message is alone: what was left out never comes
    back.
- **What cannot be changed** is said in its place, and the file is left as it is (`SETTINGS-ERROR`):
  - a key that is not valid shows its line: for `hide_agents` in place of the boxes, for `threshold` in
    place of its row, for `author` or `exclude` in place of the accounts and repositories. For `order`, it
    is above the accounts, which have no arrows;
  - a file that is not a JSON object, or cannot be read, shows its line in place of both sections;
  - over 100 left out, the change is refused: `100 are left out already. Edit config.json to change more.`
  - a file that cannot be written, that stopped being valid meanwhile, or that has no directory (§2) gives
    `config.json could not be written.` and the control goes back. These last two show under the header,
    in the right column in the wide layout, until the next change.
- **Keys**: `↑` `↓` move from row to row, shown by the bar of §4 on the row of the text; `Space` or `Enter`
  ticks a box; `+` and `-` raise or lower the share. On an account, `-` is **↑** and `+` is **↓**, and the
  selection follows it. `PgUp`, `PgDn`, `Home`, `End`, `q` and `Ctrl+C` act as on the list.

## 10. Failures

- One part that fails never hides the other, nor another agent.
- **The pull requests**: the last list stays, with a line above it that says why. (`HOME-OFFLINE`)

  | When | Message |
  |---|---|
  | `gh` is not found | `gh was not found. Install GitHub CLI on this host.` |
  | `gh` exits with 4, or its error speaks of `gh auth login`, `HTTP 401` or bad credentials | `gh is not signed in. Run gh auth login on this host.` |
  | its error speaks of a rate limit | `GitHub rate limit reached. Trying again at the next refresh.` |
  | the network fails, or nothing comes within 30 seconds | `Could not reach GitHub.` |
  | anything else | `gh failed: <the first line of its error>` |

- **An agent's unavailable line**, `<command>` being the one that ran:

  | Agent | When | Line |
  |---|---|---|
  | Claude | not on a subscription | `Not signed in with a subscription. Run <command>, then /login.` |
  | Codex | not signed in | `Not signed in. Run <command> login.` |
  | Codex | too old | `Cannot report its quota. Update Codex.` |
  | Codex | no quota | `No subscription quota. Sign in with ChatGPT.` |
  | Antigravity | not signed in | `Not signed in. Run <command> and sign in.` |
  | Antigravity | no quota | `No Gemini quota for this account.` |
  | Claude, Antigravity | unknown form | `Unknown answer. Update <command>.` |
  | an added one | not found | `<command> was not found.` |

- **A failure's cause** is `timed out`, `exited with code <n>`, `killed by signal <n>`, `could not
  start: <reason>`, or the command's own first error line.
- An error in the plugin itself restores the terminal, prints it, and waits for a key, so a popup does
  not vanish with it.

## 11. Mockup

[`mockups/MON.html`](mockups/MON.html) draws the screen as a grid of cells, on the project's kit.
The data is fictional. Narrow states are 48x40, wide ones 120x40.

| State | Shows |
|---|---|
| `HOME` | §3, §5, §7 the narrow home page: quotas, then two owners' pull requests in every status |
| `HOME-SCROLLED` | §3 the same page further down, its header in place |
| `HOME-LOADING` | §8 the first opening |
| `HOME-EMPTY` | §5 no pull request |
| `HOME-OFFLINE` | §10 the last list under its message |
| `HOME-QUOTA-PROBLEMS` | §7 an agent not signed in, one that failed over an old reading, a window that was reset |
| `HOME-CONFIG` | §9 `exclude` not valid |
| `DETAIL` | §6 failed and pending checks, labels, the button and the description |
| `DETAIL-GREEN` | §6 all green, with a short title |
| `DETAIL-UNAVAILABLE` | §5, §6 a draft whose checks could not be read |
| `DETAIL-GONE` | §6 a pull request no longer in the list |
| `WIDE-HOME` | §3 the wide layout, the focus on the list |
| `WIDE-DETAIL` | §3, §4 the focus on the detail, its column scrolled past the quotas |
| `WIDE-NO-BROWSER` | §4 the line at the bottom |
| `SETTINGS` | §9 the page, an account left out, a repository left out |
| `SETTINGS-ERROR` | §9 `threshold` not valid, and the accounts that could not be read |
| `WIDE-SETTINGS` | §9 the same page beside the list, in the wide layout, moved by keys |

## Plans

The process asks a new project for a foundations spec of its own. The owner chose to make the
foundations this spec's first plan instead (2026-12-24): the plugin is one screen.

### MON-P1: Foundations

- **Scope**: §2; §3 but its content; the reading of touch, mouse and keys, and those of §4 that act on
  the page itself (scroll, `r` without effect yet, `q`, `Ctrl+C`, `Esc`); and what the later plans are
  drawn with:
  - the drawing engine: a grid of cells, only its changes written, the terminal's setup and
    restoration, input parsing (keys, mouse, a lone `Esc`), resizes, background work;
  - the design system in `bin/greenlight/ui/`: `tokens.py`, and the components of `MON.kit.js` that the
    header, the page, the columns, the button, the section heading and the message need, with
    `x-wide-char`, whose `source` is the engine's function that measures a width. Each goes into
    `kit.js` with its `source`;
  - the composition check, `scripts/check_ui.py`, with its tests: outside `ui/`, no escape sequence, no
    color or attribute, no cell written directly, no box or block character, no position, width, gap or
    breakpoint given as a number: a component or `tokens.py` owns them; it fails when it finds no file.
    `make check` runs it;
  - the rules of the kit that have a `check`, each with its twin in the tests, named as its `enforced`,
    and the kit's `tokensSource`;
  - CI on Python 3.10 and 3.14, `greet.py` and its test removed, the version in `herdr-plugin.toml` kept
    by release-please, the README (install, key binding, phone) and `AGENTS.md`.
- **Temporary restrictions**: the page holds `Nothing to show yet.`, and the header no **Settings**. The
  next plans fill them.
- **Acceptance**:
  - `make check` passes on both Pythons, and the composition check finds one breach of each kind in its
    own tests.
  - Tests in a pseudo-terminal: the terminal is restored after `q`, `Ctrl+C`, SIGTERM and an exception;
    both arrow forms; a lone `Esc`; a press released elsewhere does nothing; a resize across 100
    columns; `Too small`, and 36 columns; `NO_COLOR`; a wide character cut at the edge; an escape
    sequence in a text drawn as plain characters; no byte written when nothing changed.
  - A test that the version read is the manifest's.
  - A test reads the targets drawn, and fails on a control of the narrow layout under 3 by 6 cells, 2 by
    6 on the settings page. Each later plan runs it on its own screens.
  - Widths: a combining mark, a joined emoji, one with a variation selector, a flag, each drawn next to a
    target, at the cell herdr gives in the attached stream.
  - In an isolated herdr session (the settings' **Live stack**): the action opens the popup, and the entry
    opened in a tab, attached as the phone does, shows it at 48x40 and 120x40.
- **Technical notes**:
  - Measured on 2026-12-24 on herdr 0.9.5, with a throwaway screen attached by `herdr terminal session
    control <terminal_id> --takeover --cols 48 --rows 40`: the frames carry an OSC 8 link on every cell of
    a 3-row button, blank ones included; a tap arrives as an SGR press and release at the right cell, a
    `terminal.scroll` as one wheel event, `Esc` as a lone byte; and a resize to 120x40 redraws the screen.
    No prototype is needed.
  - `curses` cannot write an OSC 8 link: the engine writes its own sequences, SGR mouse (`1000`, `1006`)
    included.
  - `bin/greenlight.py` would hide the package `bin/greenlight/` from imports: name the script
    otherwise, such as `bin/gl.py`.
  - Python 3.10 has no `tomllib`: read the manifest's `version` line.
  - release-please's `extra-files` takes a `toml` entry with a `jsonpath`. It must sit inside the
    package's block to apply; check it on the release PR.
  - `requires-python` pins 3.14 today: widen it, and lock again.
  - `display_width` and `truncate_visible` in herdr-sdp-viewer's `bin/sv.py` solve wide characters:
    start from them.

### MON-P2: Pull requests

- **Scope**: §5, §6, §8 for the pull requests, §9's `author`, `order` and `exclude` with the
  file's errors, §10's first table, and all of §4 that P1 left: the selection, the focus, **Open on
  GitHub**, the host's browser and its failure. The components they need move from `MON.kit.js` to
  `kit.js` with their `source`: the pull request, the label, the CI and its bar, the detail,
  the Markdown texts, and the labels' tokens, the mockup's sample colors included.
- **Temporary restrictions**: no **Settings** button nor `s`, until `MON-P4`; no quotas: the
  narrow home page starts with the list, and the wide right column holds the detail alone.
- **Acceptance**:
  - Tests with a stub `gh`: a `config.json` that is not JSON, and one that is a list; each status of §5,
    a check run twice, more than 100 checks, labels, groups and their order, 31 results, partial data
    with an exit code of 1, each message of §10's first table, a timeout, an answer without the list,
    checks in error, a rerun not started yet after a success, a failure past the first 100 checks,
    another `gh` account at the next opening, `GH_TOKEN` set, two commit statuses of different contexts
    and two of the same one, a control character in a title and in a description, a link with another
    scheme, each Markdown form of §6, a detail that is gone, the kept list shown before the answer, then
    dropped when `exclude` changes, an excluded account and an excluded repository, files readable by
    the user alone, two writers at once.
  - In a pseudo-terminal, by keys and by pointer: open a detail and come back, both layouts and a resize
    between them; a selection that moves, then leaves the list, with the detail open and closed; `o` and a
    click with a browser, without one, and without a display.
  - Screens compared cell by cell, colors and links included, at 48x40 and 120x40, for each state of §11
    but the settings page's and `HOME-SCROLLED`, which needs the quotas, without the quotas nor **Settings**;
    a list of 30 scrolled to its end; and `DETAIL`, with an author of 39 characters, 6 labels and long
    branches, at 36 and 47 columns, where nothing overlaps nor is lost.
  - In an isolated herdr session with the real `gh`: the same repositories and numbers as `gh search prs
    --author @me --state open --archived=false --sort updated --order desc --limit 30`, and the kept list
    on the screen within 300 ms of opening.
  - On a real phone, with the owner's phone app and GitHub's app installed: a tap on **Open on GitHub** opens the
    pull request in that app.
- **Technical notes**:
  - The request was measured on 2026-12-24 with 20 pull requests, bodies and checks included: 2 to 5
    seconds, a cost of 1 of the 5,000 points an hour. One had 277 checks, so
    `checkRunCountsByState` and `statusContextCountsByState` are needed.
  - `-user:` in a GitHub search takes an organization too. Checked on 2026-12-25: 100 `-repo:` terms, 2,900
    characters, then one more, still apply that last one, and a name that does not exist is ignored.

### MON-P3: Agent quotas

- **Scope**: §7, §8 for the quotas, §9's `threshold`, `hide_agents` and `agents`, §10's agents, the
  scrolling of the quotas with the list and the detail (§3, §4), and the gauge and the agent, moved from
  `MON.kit.js` to `kit.js` with their `source`.
- **Temporary restrictions**: `MON-P2`'s on **Settings** alone; it lifts the other.
- **Acceptance**:
  - Tests with stub commands, for each agent: each answer of §7, windows and slots, resets across zones,
    midnight and the new year, each line of §10, the pace, the labels, 80.5 % at a threshold of 81; the
    rules of `agents`; 5 minutes and 1 hour between tries; a state directory that cannot be written; an
    unavailable agent at the next opening.
  - No process of a command's group is left, a grandchild included, after a timeout, `q`, and the plugin's
    tab closed under it.
  - A signed-out `agy` opens no browser, on Linux. The PR says whether macOS was tried.
  - Screens compared cell by cell, colors included, for every state of §11 but the settings page's,
    without **Settings**, and the wide layout at 100x10 with 8 agents, where everything can be scrolled to
    by keys and by wheel, without a pull request too; and `HOME` at 36 and 47 columns, where nothing
    overlaps.
  - In an isolated herdr session with the real commands (the settings' **Live stack**): each agent signed
    in on the host shows a share, the same as its command's own.
- **Technical notes**:
  - Greenlight's `src/quotas.js` and its `tests/quotas.test.js` hold the parsing and its cases: port
    them. Python 3.10's `datetime.fromisoformat` refuses a final `Z`, and `round` sends a half to the even
    number.

### MON-P4: Settings page

- **Scope**: §9's settings page, its button in the header (§3) and its key (§4), and the components it
  needs, moved from `MON.kit.js` to `kit.js` with their `source`. `MON.kit.js` is then empty, and deleted.
- **Temporary restrictions**: none; it lifts `MON-P2`'s and `MON-P3`'s.
- **Acceptance**:
  - Tests on the file: none yet, a directory missing, an unknown key kept, two screens that change the
    same key in turn, a link followed, a file that cannot be written, one that stops being JSON, one
    that is a list, each key not valid, an agent hidden then shown while it is read, `exclude` changed
    by an editor before another key is saved, a name in two cases, a 101st exclusion, `threshold` at 50,
    82 and 100.
  - Tests with a stub `gh`: an account left out, then back with its repositories as they were; one named
    only by the settings; the order, for the list too; the answer that fails, and the one that comes after
    the page closed; several changes, and one read when it closes; a read under way when a repository is
    left out, and a new read that fails: its pull requests are never shown again.
  - The file changed by an editor, then the page opened and closed: `exclude` with another repository, and an
    `exclude` that was not valid, now fixed.
  - In a pseudo-terminal, by keys and by pointer: each control, **Back** to the list, to a detail at the
    same place and from a detail emptied meanwhile, the version drawn, and a resize between both
    layouts.
  - Screens compared cell by cell, colors included, for the three settings states of §11 and every state
    whose header has the button; and `HOME` and `SETTINGS` at 36 and 47 columns, with `Refreshing…` and a
    version as long as `v0.10.0`, where nothing overlaps.
  - In an isolated herdr session with the real `gh`, attached at 48x40: leaving out one repository takes its
    pull requests off the list, and ticking it brings them back.
