"""Cell grid, hit targets, viewport regions, and diff-only ANSI/OSC 8 serializer."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from greenlight.ui.text import iter_graphemes, sanitize
from greenlight.ui.tokens import DEFAULT_STYLE, Style

# Alternate screen, hidden cursor, SGR mouse (normal + extended), clear & home.
ENTER_SCREEN = b"\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h\x1b[2J\x1b[H"
# Close any OSC 8 link, reset attributes, disable mouse, show cursor, leave alt screen.
EXIT_SCREEN = b"\x1b]8;;\x1b\\\x1b[0m\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l"


@dataclass(frozen=True)
class Cell:
    """One terminal cell. `width == 0` marks the trailing half of a 2-cell grapheme."""

    char: str = " "
    width: int = 1
    style: Style = DEFAULT_STYLE
    link: str = ""


@dataclass(frozen=True)
class HitTarget:
    """Interactive rectangle in 0-based screen coordinates."""

    id: str
    row: int
    col: int
    rows: int
    cols: int
    action: str
    payload: Any = None
    link: str = ""
    kind: str = "control"

    def contains(self, row: int, col: int) -> bool:
        return self.row <= row < self.row + self.rows and self.col <= col < self.col + self.cols


@dataclass(frozen=True)
class ScrollAnchor:
    """First visible child, the row inside it, the rows it took then, and optional identity key."""

    child: int = 0
    row: int = 0
    rows: int = 1
    key: str | None = None
    sub: Any = None


@dataclass(frozen=True)
class ViewportRegion:
    """Scrollable viewport rectangle recorded during rendering."""

    id: str
    row: int
    col: int
    rows: int
    cols: int
    content_height: int
    scroll: int
    max_scroll: int

    def contains(self, row: int, col: int) -> bool:
        return self.row <= row < self.row + self.rows and self.col <= col < self.col + self.cols


def _is_plain_ascii_cell(cell: Cell) -> bool:
    """True for a single printable ASCII character with unambiguous 1-cell width."""
    return cell.width == 1 and len(cell.char) == 1 and 0x20 <= ord(cell.char) <= 0x7E


def _clean_url(url: str) -> str:
    return sanitize(url, multiline=False)


def _sgr_sequence(style: Style, *, no_color: bool) -> str:
    codes: list[str] = ["0"]
    reverse = style.reverse
    if no_color and style.rgb_bg is not None:
        reverse = True
    if style.bold:
        codes.append("1")
    if style.dim:
        codes.append("2")
    if style.italic:
        codes.append("3")
    if style.underline:
        codes.append("4")
    if reverse:
        codes.append("7")
    if not no_color:
        if style.rgb_fg is not None:
            r, g, b = style.rgb_fg
            codes.append(f"38;2;{r};{g};{b}")
        elif style.fg is not None:
            codes.append(str(style.fg))
        if style.rgb_bg is not None:
            r, g, b = style.rgb_bg
            codes.append(f"48;2;{r};{g};{b}")
    return f"\x1b[{';'.join(codes)}m"


def copy_sequence(text: str) -> bytes:
    """Ask the user's terminal, a remote one included, to put `text` in its clipboard (OSC 52)."""
    return b"\x1b]52;c;" + base64.b64encode(text.encode()) + b"\x07"


def _osc8(url: str) -> str:
    return f"\x1b]8;;{url}\x1b\\"


class Grid:
    """2D buffer of terminal cells with hit targets and minimal diff rendering."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols = max(0, int(cols))
        self.rows = max(0, int(rows))
        blank = Cell()
        self.cells: list[list[Cell]] = [[blank for _ in range(self.cols)] for _ in range(self.rows)]
        self.targets: list[HitTarget] = []
        self.regions: list[ViewportRegion] = []

    def _clear_orphan_pair(self, row: int, col: int) -> None:
        """If overwriting half of a wide glyph, clear its partner cell to a space."""
        cur = self.cells[row][col]
        if cur.width == 0 and col > 0 and self.cells[row][col - 1].width == 2:
            self.cells[row][col - 1] = Cell()
        elif cur.width == 2 and col + 1 < self.cols and self.cells[row][col + 1].width == 0:
            self.cells[row][col + 1] = Cell()

    def _write_cell(
        self,
        row: int,
        col: int,
        char: str,
        *,
        width: int = 1,
        style: Style = DEFAULT_STYLE,
        safe_link: str = "",
    ) -> None:
        if row < 0 or row >= self.rows or col < 0 or col >= self.cols:
            return
        if width == 2:
            if col + 1 >= self.cols:
                self._clear_orphan_pair(row, col)
                self.cells[row][col] = Cell(" ", 1, style, safe_link)
                return
            self._clear_orphan_pair(row, col)
            self._clear_orphan_pair(row, col + 1)
            self.cells[row][col] = Cell(char, 2, style, safe_link)
            self.cells[row][col + 1] = Cell("", 0, style, safe_link)
            return

        self._clear_orphan_pair(row, col)
        self.cells[row][col] = Cell(char, 1, style, safe_link)

    def put_cell(
        self,
        row: int,
        col: int,
        char: str,
        *,
        width: int = 1,
        style: Style = DEFAULT_STYLE,
        link: str = "",
    ) -> None:
        if row < 0 or row >= self.rows or col < 0 or col >= self.cols:
            return
        safe_link = _clean_url(link) if link else ""
        self._write_cell(row, col, char, width=width, style=style, safe_link=safe_link)

    def _put_text_clean(
        self,
        row: int,
        col: int,
        text: str,
        *,
        style: Style = DEFAULT_STYLE,
        safe_link: str = "",
        max_width: int | None = None,
    ) -> int:
        if row < 0 or row >= self.rows or col >= self.cols or not text:
            return 0
        limit = self.cols - col if max_width is None else min(max_width, self.cols - col)
        if limit <= 0:
            return 0
        if text.isascii() and text.isprintable():
            clipped = text[:limit]
            row_cells = self.cells[row]
            for offset, ch in enumerate(clipped):
                target_col = col + offset
                if target_col >= 0:
                    cur = row_cells[target_col]
                    if cur.width != 1:
                        self._clear_orphan_pair(row, target_col)
                    row_cells[target_col] = Cell(ch, 1, style, safe_link)
            return len(clipped)
        used = 0
        for grapheme, width in iter_graphemes(text):
            if width == 0:
                continue
            if used + width > limit:
                break
            target_col = col + used
            if target_col >= 0:
                self._write_cell(row, target_col, grapheme, width=width, style=style, safe_link=safe_link)
            used += width
        return used

    def put_text(
        self,
        row: int,
        col: int,
        text: str,
        *,
        style: Style = DEFAULT_STYLE,
        link: str = "",
        max_width: int | None = None,
    ) -> int:
        """Draw sanitized text at `(row, col)` clipping cleanly at cell boundaries."""
        if row < 0 or row >= self.rows or col >= self.cols:
            return 0
        safe_link = _clean_url(link) if link else ""
        return self._put_text_clean(row, col, text, style=style, safe_link=safe_link, max_width=max_width)

    def fill_rect(
        self,
        row: int,
        col: int,
        rows: int,
        cols: int,
        char: str = " ",
        *,
        style: Style = DEFAULT_STYLE,
        link: str = "",
    ) -> None:
        r_start = max(0, row)
        r_end = min(self.rows, row + rows)
        c_start = max(0, col)
        c_end = min(self.cols, col + cols)
        safe_link = _clean_url(link) if link else ""
        for r in range(r_start, r_end):
            for c in range(c_start, c_end):
                self._write_cell(r, c, char, width=1, style=style, safe_link=safe_link)

    def register_target(self, target: HitTarget) -> None:
        self.targets.append(target)

    def register_region(self, region: ViewportRegion) -> None:
        self.regions.append(region)

    def target_at(self, row: int, col: int) -> HitTarget | None:
        """Return the topmost hit target covering `(row, col)`."""
        for target in reversed(self.targets):
            if target.contains(row, col):
                return target
        return None

    def region_at(self, row: int, col: int) -> ViewportRegion | None:
        """Return the topmost scrollable region covering `(row, col)`."""
        for region in reversed(self.regions):
            if region.contains(row, col):
                return region
        return None

    def blit(
        self,
        src: Grid,
        dest_row: int,
        dest_col: int,
        *,
        src_row: int = 0,
        src_col: int = 0,
        rows: int | None = None,
        cols: int | None = None,
    ) -> None:
        """Copy cells and clip hit targets from `src` into `self`."""
        copy_rows = src.rows - src_row if rows is None else min(rows, src.rows - src_row)
        copy_cols = src.cols - src_col if cols is None else min(cols, src.cols - src_col)
        if copy_rows <= 0 or copy_cols <= 0:
            return
        view_top = max(0, dest_row)
        view_left = max(0, dest_col)
        view_bottom = min(self.rows, dest_row + copy_rows)
        view_right = min(self.cols, dest_col + copy_cols)

        for r_off in range(copy_rows):
            dr = dest_row + r_off
            if dr < 0 or dr >= self.rows:
                continue
            sr = src_row + r_off
            c_off = 0
            while c_off < copy_cols:
                dc = dest_col + c_off
                sc = src_col + c_off
                cell = src.cells[sr][sc]
                if cell.width == 0:
                    c_off += 1
                    continue
                if dc < 0 or dc >= self.cols:
                    c_off += cell.width
                    continue
                if cell.width == 2 and (c_off + 1 >= copy_cols or dc + 1 >= self.cols):
                    self._write_cell(dr, dc, " ", width=1, style=cell.style, safe_link=cell.link)
                    c_off += 1
                    continue
                self._write_cell(dr, dc, cell.char, width=cell.width, style=cell.style, safe_link=cell.link)
                c_off += cell.width

        for target in src.targets:
            t_top = max(view_top, dest_row + (target.row - src_row))
            t_left = max(view_left, dest_col + (target.col - src_col))
            t_bottom = min(view_bottom, dest_row + (target.row + target.rows - src_row))
            t_right = min(view_right, dest_col + (target.col + target.cols - src_col))
            if t_bottom > t_top and t_right > t_left:
                self.targets.append(
                    HitTarget(
                        id=target.id,
                        row=t_top,
                        col=t_left,
                        rows=t_bottom - t_top,
                        cols=t_right - t_left,
                        action=target.action,
                        payload=target.payload,
                        link=target.link,
                        kind=target.kind,
                    )
                )

    def render_diff(self, prev: Grid | None, *, no_color: bool = False) -> bytes:
        """Emit ANSI sequences for cells that changed relative to `prev`; empty bytes if identical."""
        full = prev is None or prev.cols != self.cols or prev.rows != self.rows
        out: list[str] = []
        if full:
            out.append("\x1b[0m\x1b[2J")

        cur_row = -1
        cur_col = -1
        cur_style: Style | None = None
        cur_link = ""

        for r in range(self.rows):
            row_cells = self.cells[r]
            prev_row = None if full else prev.cells[r]
            c = 0
            while c < self.cols:
                cell = row_cells[c]
                if cell.width == 0:
                    c += 1
                    continue
                step = 2 if (cell.width == 2 and c + 1 < self.cols) else 1
                if prev_row is not None:
                    same = cell == prev_row[c]
                    if same and step == 2:
                        same = row_cells[c + 1] == prev_row[c + 1]
                    if same:
                        c += step
                        continue

                if cur_row != r or cur_col != c:
                    out.append(f"\x1b[{r + 1};{c + 1}H")
                    cur_row = r
                    cur_col = c

                if cell.style != cur_style:
                    out.append(_sgr_sequence(cell.style, no_color=no_color))
                    cur_style = cell.style

                if cell.link != cur_link:
                    out.append(_osc8(cell.link))
                    cur_link = cell.link

                out.append(cell.char)
                # Reposition explicitly after non-ASCII or multi-codepoint cells so an
                # unexpected terminal width never shifts subsequent cells on the row.
                if _is_plain_ascii_cell(cell):
                    cur_col += step
                else:
                    cur_col = -1
                c += step

        if not out:
            return b""
        if cur_link:
            out.append(_osc8(""))
        out.append("\x1b[0m")
        return "".join(out).encode("utf-8")

    def plain_rows(self) -> list[str]:
        """Return each row's visible text (without ANSI) for inspection and tests."""
        result: list[str] = []
        for r in range(self.rows):
            chars = [cell.char for cell in self.cells[r] if cell.width > 0]
            result.append("".join(chars))
        return result
