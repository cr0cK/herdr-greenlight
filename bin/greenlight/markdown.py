"""Pure linear-time Markdown parser turning PR descriptions into semantic blocks and spans (MON §6)."""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass
from typing import Literal

MAX_BODY_CHARACTERS = 20_000
# Markup nested deeper than this is kept as text, so no description can exhaust the stack.
MAX_INLINE_DEPTH = 32
TRUNCATED_NOTICE = "Cut here. Open on GitHub to read the rest."
EMPTY_DESCRIPTION = "No description."

SpanRole = Literal["plain", "heading", "bold", "italic", "quote", "code", "link", "rule"]
ListItemKind = Literal["unordered", "ordered", "task"]
TableAlign = Literal["left", "center", "right"]


@dataclass(frozen=True)
class InlineSpan:
    """Styled inline fragment. Only http/https links carry a non-empty `url`."""

    text: str
    variant: SpanRole = "plain"
    url: str = ""


@dataclass(frozen=True)
class HeadingBlock:
    level: int
    spans: tuple[InlineSpan, ...]
    depth: int = 0


@dataclass(frozen=True)
class ParagraphBlock:
    spans: tuple[InlineSpan, ...]
    depth: int = 0


@dataclass(frozen=True)
class ListItemBlock:
    """Semantic list item; visual markers and depth capping belong in `ui/`."""

    depth: int
    kind: ListItemKind
    spans: tuple[InlineSpan, ...]
    number: int | None = None
    checked: bool | None = None


@dataclass(frozen=True)
class QuoteBlock:
    spans: tuple[InlineSpan, ...]
    depth: int = 0


@dataclass(frozen=True)
class CodeBlock:
    lines: tuple[str, ...]
    depth: int = 0


@dataclass(frozen=True)
class TableBlock:
    header: tuple[tuple[InlineSpan, ...], ...]
    aligns: tuple[TableAlign, ...]
    rows: tuple[tuple[tuple[InlineSpan, ...], ...], ...]
    depth: int = 0


@dataclass(frozen=True)
class RuleBlock:
    depth: int = 0


@dataclass(frozen=True)
class TruncatedBlock:
    text: str = TRUNCATED_NOTICE


MarkdownBlock = (
    HeadingBlock | ParagraphBlock | ListItemBlock | QuoteBlock | CodeBlock | TableBlock | RuleBlock | TruncatedBlock
)

_CONTROL_TRANS = str.maketrans(
    "",
    "",
    "".join(chr(c) for c in range(0x20) if c not in (9, 10)) + "".join(chr(c) for c in range(0x7F, 0xA0)),
)

_HTTP_URL_RE = re.compile(r"https?://", re.IGNORECASE)
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_SETEXT_RE = re.compile(r"^(=+|-+)$")
_RULE_RE = re.compile(r"^[ \t]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_QUOTE_RE = re.compile(r"^[ ]{0,3}>\s?")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")
_HTML_HEADING_RE = re.compile(r"^\s*<h([1-6])(?:\s[^>]*)?>(.*)</h\1>\s*$", re.IGNORECASE)
_BLOCK_WRAPPER_RE = re.compile(r"^\s*</?(?:details|p|div|blockquote)(?:\s[^>]*)?>\s*$", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"^\s*(?:<details[^>]*>\s*)?<summary(?:\s[^>]*)?>([\s\S]*?)</summary>\s*$", re.IGNORECASE)

_ESCAPABLE = frozenset(r"\`*_{}[]()#+-.!~|<>")
_INLINE_SPECIAL_RE = re.compile(r"[\\`\[<*_&]|https?://", re.IGNORECASE)
_A_CLOSE_RE = re.compile(r"</a>", re.IGNORECASE)
_NON_WS_RE = re.compile(r"\S+")
_AUTOLINK_RE = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]*://[^>\s<]+)>")
_BARE_URL_RE = re.compile(r"https?://[^\s<]+", re.IGNORECASE)
_TAG_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]*")
_ATTR_NAME_RE = re.compile(r"[A-Za-z_:][A-Za-z0-9_.:-]*")
_UNQUOTED_VAL_RE = re.compile(r"[^\s\"'=<>`]+")

_EMPHASIS: tuple[tuple[str, SpanRole], ...] = (
    ("**", "bold"),
    ("__", "bold"),
    ("*", "italic"),
    ("_", "italic"),
)


@dataclass(frozen=True)
class _ListFrame:
    content_indent: int


def _expand_leading_indent(line: str) -> tuple[int, int]:
    """Return `(visual_indent, index_of_first_non_whitespace)` with 4-space tab stops."""
    indent = 0
    idx = 0
    length = len(line)
    while idx < length:
        ch = line[idx]
        if ch == " ":
            indent += 1
        elif ch == "\t":
            indent += 4 - (indent % 4)
        else:
            break
        idx += 1
    return indent, idx


def _strip_indent_columns(line: str, target_indent: int) -> str:
    """Remove up to `target_indent` leading indentation spaces, preserving excess spaces."""
    if target_indent <= 0:
        return line
    indent = 0
    idx = 0
    length = len(line)
    while idx < length and indent < target_indent:
        ch = line[idx]
        if ch == " ":
            indent += 1
            idx += 1
        elif ch == "\t":
            next_indent = indent + (4 - (indent % 4))
            if next_indent > target_indent:
                return " " * (next_indent - target_indent) + line[idx + 1 :]
            indent = next_indent
            idx += 1
        else:
            break
    return line[idx:]


def _match_list_marker(rest: str) -> tuple[int, int, str, str] | None:
    """Match a CommonMark list marker at 0..3 leading columns of `rest`.

    Returns `(marker_offset, content_offset, raw_marker, item_text)`.
    """
    marker_offset, pos = _expand_leading_indent(rest)
    if marker_offset > 3 or pos >= len(rest):
        return None
    if _RULE_RE.match(rest):
        return None

    ch = rest[pos]
    if ch in ("-", "*", "+"):
        raw_marker = ch
        after_marker = pos + 1
    elif "0" <= ch <= "9":
        # CommonMark: nine digits at most, which also keeps `int()` within its limit.
        end_digits = pos
        limit = min(len(rest), pos + 9)
        while end_digits < limit and "0" <= rest[end_digits] <= "9":
            end_digits += 1
        if end_digits >= len(rest) or rest[end_digits] not in (".", ")"):
            return None
        raw_marker = rest[pos : end_digits + 1]
        after_marker = end_digits + 1
    else:
        return None

    if after_marker == len(rest):
        return (marker_offset, marker_offset + len(raw_marker) + 1, raw_marker, "")
    if rest[after_marker] not in (" ", "\t"):
        return None

    cursor = marker_offset + len(raw_marker)
    space_start = cursor
    j = after_marker
    length = len(rest)
    while j < length and rest[j] in (" ", "\t"):
        if rest[j] == " ":
            cursor += 1
        else:
            cursor += 4 - (cursor % 4)
        j += 1
    space_count = cursor - space_start
    if j == length:
        return (marker_offset, marker_offset + len(raw_marker) + 1, raw_marker, "")
    if space_count >= 5:
        content_offset = marker_offset + len(raw_marker) + 1
        item_text = " " * (space_count - 1) + rest[j:]
    else:
        content_offset = marker_offset + len(raw_marker) + space_count
        item_text = rest[j:]
    return (marker_offset, content_offset, raw_marker, item_text)


def _find_all_char(source: str, needle: str) -> list[int]:
    """Return sorted indices of every occurrence of single-character `needle` in `source`."""
    positions: list[int] = []
    pos = source.find(needle)
    while pos != -1:
        positions.append(pos)
        pos = source.find(needle, pos + 1)
    return positions


def _decode_entities(text: str) -> str:
    if "&" not in text:
        return text
    return (
        text.replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&amp;", "&")
    )


def _safe_http_url(url: str | None) -> str:
    if not url:
        return ""
    trimmed = url.strip()
    return trimmed if _HTTP_URL_RE.match(trimmed) else ""


def _trim_bare_url(url: str) -> str:
    end = len(url)
    unmatched = url.count(")") - url.count("(")
    while end > 0:
        if url[end - 1] == ")" and unmatched > 0:
            unmatched -= 1
        elif url[end - 1] not in ".,;:!?":
            break
        end -= 1
    return url[:end]


def _image_placeholder(alt: str) -> str:
    clean = alt.strip()
    return f"[image: {clean}]" if clean else "[image]"


def _scan_backtick_runs(source: str) -> tuple[dict[int, int], dict[int, list[int]]]:
    """Index every maximal run of backticks in one linear pass."""
    run_len: dict[int, int] = {}
    by_len: dict[int, list[int]] = {}
    i = 0
    n = len(source)
    while i < n:
        pos = source.find("`", i)
        if pos == -1:
            break
        end = pos + 1
        while end < n and source[end] == "`":
            end += 1
        length = end - pos
        run_len[pos] = length
        by_len.setdefault(length, []).append(pos)
        i = end
    return run_len, by_len


def _parse_fence_open(line: str) -> tuple[str, int] | None:
    """Return `(fence_char, fence_len)` if `line` opens a fenced code block."""
    m = _FENCE_OPEN_RE.match(line)
    if not m:
        return None
    marker, info = m.group(1), m.group(2)
    fence_char = marker[0]
    if fence_char == "`" and "`" in info:
        return None
    return fence_char, len(marker)


def _is_fence_close(line: str, fence_char: str, fence_len: int) -> bool:
    """Return True if `line` closes the active fenced code block."""
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
        return False
    count = 0
    for ch in stripped:
        if ch == fence_char:
            count += 1
        else:
            break
    if count < fence_len:
        return False
    return stripped[count:].strip(" \t") == ""


def _opens_comment(rel_line: str) -> bool:
    """Return True if `rel_line` starts with a comment that is a block of its own."""
    return rel_line.lstrip(" ").startswith("<!--") and _expand_leading_indent(rel_line)[0] <= 3


def _skip_comment_block(lines: list[str], idx: int, base_indent: int) -> int:
    """Return the index of the line to read after the comment `lines[idx]` starts with.

    Text that follows the comment on its last line is left there, to be read as a line.
    The comment can hold blank lines, and ends with the list item it is in when nothing closes it.
    """
    close = lines[idx].find("-->", lines[idx].index("<!--") + 2)
    while close == -1:
        idx += 1
        if idx >= len(lines) or (lines[idx].strip() and _expand_leading_indent(lines[idx])[0] < base_indent):
            return idx
        close = lines[idx].find("-->")
    after = lines[idx][close + 3 :].strip()
    if not after:
        return idx + 1
    lines[idx] = " " * base_indent + after
    return idx


def _drop_closed_comments(line: str) -> str:
    out: list[str] = []
    pos = 0
    while (start := line.find("<!--", pos)) != -1 and (close := line.find("-->", start + 2)) != -1:
        out.append(line[pos:start])
        pos = close + 3
    return "".join(out) + line[pos:]


class _InlineParser:
    """Linear-time inline Markdown parser using precomputed delimiter indices."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.n = len(source)
        self.bt_run_len, self.bt_by_len = _scan_backtick_runs(source) if "`" in source else ({}, {})
        self.gt_positions = _find_all_char(source, ">") if ">" in source else []
        self.last_gt = self.gt_positions[-1] if self.gt_positions else -1
        self.comment_closes = [m.start() for m in re.finditer("-->", source)] if "<!--" in source else []
        self.last_rparen = source.rfind(")")
        self.squote_positions = _find_all_char(source, "'") if "'" in source else []
        self.dquote_positions = _find_all_char(source, '"') if '"' in source else []
        self.last_squote = self.squote_positions[-1] if self.squote_positions else -1
        self.last_dquote = self.dquote_positions[-1] if self.dquote_positions else -1
        self.a_close_positions = self._index_closing_a() if "<" in source and ">" in source else []
        self.emph_closers = (
            self._index_emphasis_closers()
            if ("*" in source or "_" in source)
            else {"**": [], "__": [], "*": [], "_": []}
        )
        self.bracket_close = self._index_brackets() if ("[" in source and "]" in source) else {}
        self._tok_starts: list[int] = []
        self._tok_ends: list[int] = []
        self._tok_paren_cache: dict[int, tuple[list[int], list[int | None]]] = {}
        self._lt_or_nl_positions: list[int] = []
        if "](" in source and self.last_rparen != -1:
            for match in _NON_WS_RE.finditer(source):
                self._tok_starts.append(match.start())
                self._tok_ends.append(match.end())
            if "<" in source and self.gt_positions:
                self._lt_or_nl_positions = [idx for idx, ch in enumerate(source) if ch in ("<", "\n")]

    def _comment_end(self, start: int, end: int) -> int | None:
        """Return the index past the comment opened at `start`, or None when it is only text."""
        if not self.comment_closes or not self.source.startswith("<!--", start):
            return None
        pos = bisect.bisect_left(self.comment_closes, start + 2)
        if pos == len(self.comment_closes) or self.comment_closes[pos] + 3 > end:
            return None
        return self.comment_closes[pos] + 3

    def _index_emphasis_closers(self) -> dict[str, list[int]]:
        src = self.source
        n = self.n
        closers: dict[str, list[int]] = {"**": [], "__": [], "*": [], "_": []}
        i = 0
        while i < n:
            ch = src[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            # Code spans take precedence over emphasis (CommonMark §6.1).
            if ch == "`" and i in self.bt_run_len:
                length = self.bt_run_len[i]
                runs = self.bt_by_len[length]
                nxt = bisect.bisect_right(runs, i)
                if nxt < len(runs):
                    i = runs[nxt] + length
                    continue
                i += length
                continue
            if ch == "<" and i < self.last_gt:
                comment_end = self._comment_end(i, n)
                if comment_end is not None:
                    i = comment_end
                    continue
                auto_m = _AUTOLINK_RE.match(src, i)
                if auto_m:
                    i = auto_m.end()
                    continue
                tag = self._parse_html_tag(i, n)
                if tag is not None:
                    i = tag[2]
                    continue
            if ch in ("*", "_"):
                before = src[i - 1] if i > 0 else ""
                if before and not before.isspace():
                    after1 = src[i + 1] if i + 1 < n else ""
                    if ch == "*":
                        if after1 != "*" and before != "*":
                            closers["*"].append(i)
                    else:
                        if not (after1.isalnum() or after1 == "_"):
                            closers["_"].append(i)
                    if i + 1 < n and src[i + 1] == ch:
                        after2 = src[i + 2] if i + 2 < n else ""
                        if after2 != ch and not (ch == "_" and (after2.isalnum() or after2 == "_")):
                            closers[ch * 2].append(i)
            i += 1
        return closers

    def _index_brackets(self) -> dict[int, int]:
        src = self.source
        n = self.n
        matches: dict[int, int] = {}
        stack: list[int] = []
        i = 0
        while i < n:
            ch = src[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == "`" and i in self.bt_run_len:
                length = self.bt_run_len[i]
                runs = self.bt_by_len[length]
                nxt = bisect.bisect_right(runs, i)
                if nxt < len(runs):
                    i = runs[nxt] + length
                    continue
                i += length
                continue
            if ch == "<":
                comment_end = self._comment_end(i, n)
                if comment_end is not None:
                    i = comment_end
                    continue
            if ch == "[":
                stack.append(i)
            elif ch == "]" and stack:
                opener = stack.pop()
                matches[opener] = i
            i += 1
        return matches

    def _token_paren_data(self, tok_idx: int) -> tuple[list[int], list[int | None]]:
        """Precompute prefix paren balance and first unmatched `)` for one non-whitespace token."""
        cached = self._tok_paren_cache.get(tok_idx)
        if cached is not None:
            return cached
        src = self.source
        tok_start = self._tok_starts[tok_idx]
        tok_end = self._tok_ends[tok_idx]
        length = tok_end - tok_start
        bal = [0] * (length + 1)
        level = 0
        for offset in range(length):
            ch = src[tok_start + offset]
            if ch == "(":
                level += 1
            elif ch == ")":
                level -= 1
            bal[offset + 1] = level

        next_drop: list[int | None] = [None] * length
        first_at_level: dict[int, int] = {}
        for offset in range(length - 1, -1, -1):
            if src[tok_start + offset] == ")":
                first_at_level[bal[offset]] = tok_start + offset
            next_drop[offset] = first_at_level.get(bal[offset])

        data = (bal, next_drop)
        self._tok_paren_cache[tok_idx] = data
        return data

    def _index_closing_a(self) -> list[int]:
        # On the source itself: lowercasing can change its length.
        return [m.start() for m in _A_CLOSE_RE.finditer(self.source)]

    def _read_link_destination(self, open_paren: int, end: int) -> tuple[str, int] | None:
        """Read `(url ["title"])` starting at the `(` index `open_paren` in O(log n) amortized time."""
        src = self.source
        if open_paren >= self.last_rparen or not self._tok_starts:
            return None
        idx = open_paren + 1
        while idx < end and src[idx] == " ":
            idx += 1
        if idx >= end:
            return None

        if src[idx] == "<":
            if idx >= self.last_gt:
                return None
            gt_idx = bisect.bisect_right(self.gt_positions, idx)
            if gt_idx >= len(self.gt_positions):
                return None
            close = self.gt_positions[gt_idx]
            if close >= end:
                return None
            bad_idx = bisect.bisect_right(self._lt_or_nl_positions, idx)
            if bad_idx < len(self._lt_or_nl_positions) and self._lt_or_nl_positions[bad_idx] < close:
                return None
            url_start, url_end = idx + 1, close
            idx = close + 1
        else:
            if src[idx].isspace():
                return None
            tok_idx = bisect.bisect_right(self._tok_starts, idx) - 1
            if tok_idx < 0:
                return None
            tok_start = self._tok_starts[tok_idx]
            tok_end = self._tok_ends[tok_idx]
            if idx >= tok_end:
                return None
            bal, next_drop = self._token_paren_data(tok_idx)
            rel = idx - tok_start
            close_p = next_drop[rel]
            if close_p is not None and close_p < end:
                if close_p == idx:
                    return None
                return (src[idx:close_p], close_p + 1)
            if tok_end > end or bal[tok_end - tok_start] != bal[rel]:
                return None
            url_start, url_end = idx, tok_end
            idx = tok_end

        if url_end <= url_start:
            return None

        # Optional whitespace + quoted title.
        ws_start = idx
        if idx < end and src[idx].isspace():
            next_tok = bisect.bisect_left(self._tok_starts, idx)
            idx = min(end, self._tok_starts[next_tok]) if next_tok < len(self._tok_starts) else end
        if idx > ws_start and idx < end and src[idx] in ('"', "'"):
            q = src[idx]
            q_positions = self.dquote_positions if q == '"' else self.squote_positions
            qi = bisect.bisect_right(q_positions, idx)
            if qi >= len(q_positions):
                return None
            close_q = q_positions[qi]
            if close_q >= end:
                return None
            idx = close_q + 1
            while idx < end and src[idx] == " ":
                idx += 1

        if idx < end and src[idx] == ")":
            return (src[url_start:url_end], idx + 1)
        return None

    def _parse_html_tag(self, start: int, end: int) -> tuple[str, bool, int, dict[str, str]] | None:
        """Parse a strict CommonMark open or close HTML tag at `start` in linear time."""
        src = self.source
        if start >= self.last_gt or start + 2 >= end or src[start] != "<":
            return None

        idx = start + 1
        is_close = False
        if src[idx] == "/":
            is_close = True
            idx += 1

        name_m = _TAG_NAME_RE.match(src, idx, end)
        if not name_m:
            return None
        tag_name = name_m.group(0).lower()
        idx = name_m.end()

        if is_close:
            while idx < end and src[idx] in " \t\n":
                idx += 1
            if idx < end and src[idx] == ">":
                return (tag_name, True, idx + 1, {})
            return None

        raw_attrs: list[tuple[str, int, int]] = []
        while idx < end:
            ws_start = idx
            while idx < end and src[idx] in " \t\n":
                idx += 1
            if idx >= end:
                return None
            if src[idx] == ">":
                attrs = {name: (src[v_start:v_end] if v_start >= 0 else "") for name, v_start, v_end in raw_attrs}
                return (tag_name, False, idx + 1, attrs)
            if src[idx] == "/" and idx + 1 < end and src[idx + 1] == ">":
                attrs = {name: (src[v_start:v_end] if v_start >= 0 else "") for name, v_start, v_end in raw_attrs}
                return (tag_name, False, idx + 2, attrs)
            if idx == ws_start:
                # Attributes must be preceded by whitespace.
                return None
            attr_m = _ATTR_NAME_RE.match(src, idx, end)
            if not attr_m:
                return None
            attr_name = attr_m.group(0).lower()
            idx = attr_m.end()

            # Optional `= value`
            eq_scan = idx
            while eq_scan < end and src[eq_scan] in " \t\n":
                eq_scan += 1
            if eq_scan < end and src[eq_scan] == "=":
                val_idx = eq_scan + 1
                while val_idx < end and src[val_idx] in " \t\n":
                    val_idx += 1
                if val_idx >= end:
                    return None
                q = src[val_idx]
                if q in ('"', "'"):
                    q_positions = self.dquote_positions if q == '"' else self.squote_positions
                    qi = bisect.bisect_right(q_positions, val_idx)
                    if qi >= len(q_positions):
                        return None
                    close_q = q_positions[qi]
                    if close_q >= end:
                        return None
                    raw_attrs.append((attr_name, val_idx + 1, close_q))
                    idx = close_q + 1
                else:
                    val_m = _UNQUOTED_VAL_RE.match(src, val_idx, end)
                    if not val_m:
                        return None
                    raw_attrs.append((attr_name, val_m.start(), val_m.end()))
                    idx = val_m.end()
            else:
                raw_attrs.append((attr_name, -1, -1))
        return None

    def parse(
        self, start: int, end: int, *, base_variant: SpanRole = "plain", active_url: str = "", depth: int = 0
    ) -> list[InlineSpan]:
        src = self.source
        spans: list[InlineSpan] = []
        buf: list[str] = []

        def _flush() -> None:
            if buf:
                text = _decode_entities("".join(buf))
                if text:
                    variant: SpanRole = "link" if active_url else base_variant
                    spans.append(InlineSpan(text=text, variant=variant, url=active_url))
                buf.clear()

        def _push(text: str, variant: SpanRole, url: str = "") -> None:
            _flush()
            if text:
                spans.append(InlineSpan(text=text, variant=variant, url=url))

        may_nest = depth < MAX_INLINE_DEPTH
        idx = start
        while idx < end:
            ch = src[idx]
            prev = src[idx - 1] if idx > start else " "

            if ch == "\\" and idx + 1 < end and src[idx + 1] in _ESCAPABLE:
                buf.append(src[idx + 1])
                idx += 2
                continue

            if ch == "`" and idx in self.bt_run_len:
                length = self.bt_run_len[idx]
                runs = self.bt_by_len[length]
                nxt = bisect.bisect_right(runs, idx)
                if nxt < len(runs) and runs[nxt] + length <= end:
                    close = runs[nxt]
                    _push(src[idx + length : close].strip(), "code", active_url)
                    idx = close + length
                else:
                    buf.append(src[idx : min(idx + length, end)])
                    idx = min(idx + length, end)
                continue

            if ch == "!" and idx + 1 < end and src[idx + 1] == "[":
                close_b = self.bracket_close.get(idx + 1)
                if close_b is not None and close_b + 1 < end and src[close_b + 1] == "(":
                    dest = self._read_link_destination(close_b + 1, end)
                    if dest is not None:
                        alt = _decode_entities(src[idx + 2 : close_b])
                        _push(_image_placeholder(alt), "link" if active_url else base_variant, active_url)
                        idx = dest[1]
                        continue

            if ch == "[" and not active_url and may_nest:
                close_b = self.bracket_close.get(idx)
                if close_b is not None and close_b > idx + 1 and close_b + 1 < end and src[close_b + 1] == "(":
                    dest = self._read_link_destination(close_b + 1, end)
                    if dest is not None:
                        safe_url = _safe_http_url(dest[0])
                        _flush()
                        inner = self.parse(
                            idx + 1, close_b, base_variant=base_variant, active_url=safe_url, depth=depth + 1
                        )
                        spans.extend(inner)
                        idx = dest[1]
                        continue

            if ch == "<" and idx < self.last_gt:
                comment_end = self._comment_end(idx, end)
                if comment_end is not None:
                    idx = comment_end
                    continue

                auto_m = _AUTOLINK_RE.match(src, idx, end)
                if auto_m:
                    raw_url = auto_m.group(1)
                    safe_url = _safe_http_url(raw_url)
                    if active_url:
                        # A link never holds another one: its text stays part of the outer link.
                        buf.append(raw_url)
                    elif safe_url:
                        _push(raw_url, "link", safe_url)
                    else:
                        buf.append(raw_url)
                    idx = auto_m.end()
                    continue

                tag = self._parse_html_tag(idx, end)
                if tag is not None:
                    tag_name, is_close, tag_end, attrs = tag
                    if tag_name == "a" and not is_close and not active_url and "href" in attrs and may_nest:
                        close_idx = bisect.bisect_left(self.a_close_positions, tag_end)
                        if close_idx < len(self.a_close_positions):
                            close_a = self.a_close_positions[close_idx]
                            if close_a + 4 <= end:
                                safe_url = _safe_http_url(attrs["href"])
                                _flush()
                                spans.extend(
                                    self.parse(
                                        tag_end,
                                        close_a,
                                        base_variant=base_variant,
                                        active_url=safe_url,
                                        depth=depth + 1,
                                    )
                                )
                                idx = close_a + 4
                                continue
                    if tag_name == "img" and not is_close:
                        alt = _decode_entities(attrs.get("alt", ""))
                        _push(_image_placeholder(alt), "link" if active_url else base_variant, active_url)
                        idx = tag_end
                        continue
                    if tag_name == "br" and not is_close:
                        buf.append("\n")
                        idx = tag_end
                        continue
                    idx = tag_end
                    continue

            if (
                ch in ("h", "H")
                and not active_url
                and (prev.isspace() or prev == "(")
                and src[idx : idx + 4].lower() == "http"
            ):
                bare_m = _BARE_URL_RE.match(src, idx, end)
                if bare_m:
                    url = _trim_bare_url(bare_m.group(0))
                    _push(url, "link", url)
                    idx += len(url)
                    continue

            if ch in ("*", "_") and may_nest:
                matched_emphasis = False
                for delimiter, role in _EMPHASIS:
                    if delimiter[0] != ch:
                        continue
                    dlen = len(delimiter)
                    if (
                        idx + dlen < end
                        and src.startswith(delimiter, idx)
                        and not src[idx + dlen].isspace()
                        and not (ch == "_" and (prev.isalnum() or prev == "_"))
                    ):
                        closers = self.emph_closers[delimiter]
                        pos = bisect.bisect_left(closers, idx + dlen + 1)
                        if pos < len(closers) and closers[pos] + dlen <= end:
                            closing = closers[pos]
                            _flush()
                            inner_variant = role if base_variant == "plain" else base_variant
                            spans.extend(
                                self.parse(
                                    idx + dlen,
                                    closing,
                                    base_variant=inner_variant,
                                    active_url=active_url,
                                    depth=depth + 1,
                                )
                            )
                            idx = closing + dlen
                            matched_emphasis = True
                            break
                if matched_emphasis:
                    continue

            buf.append(ch)
            idx += 1

        _flush()
        return spans


def parse_inline(source: str, *, base_variant: SpanRole = "plain", active_url: str = "") -> tuple[InlineSpan, ...]:
    """Parse inline Markdown into typed InlineSpans in linear time."""
    if not source:
        return ()
    if not _INLINE_SPECIAL_RE.search(source):
        variant: SpanRole = "link" if active_url else base_variant
        return (InlineSpan(text=source, variant=variant, url=active_url),)
    return tuple(_InlineParser(source).parse(0, len(source), base_variant=base_variant, active_url=active_url))


def _strip_control_chars(text: str) -> str:
    return text.translate(_CONTROL_TRANS)


def _match_atx_heading(line: str) -> tuple[int, str] | None:
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3 or not stripped.startswith("#"):
        return None
    hashes = 0
    while hashes < len(stripped) and stripped[hashes] == "#":
        hashes += 1
    if hashes > 6 or hashes >= len(stripped) or stripped[hashes] not in (" ", "\t"):
        return None
    content = stripped[hashes + 1 :].strip()
    # Strip optional closing ` ###` sequence.
    if content.endswith("#"):
        trimmed_hashes = content.rstrip("#")
        if not trimmed_hashes:
            content = ""
        elif trimmed_hashes[-1] in (" ", "\t"):
            content = trimmed_hashes.rstrip(" \t")
    return (hashes, content)


def _split_table_cells(line: str) -> list[str]:
    """Split a GFM table row into trimmed cell strings; `\\|` stays in the cell as `|`."""
    stripped = line.strip()
    if not stripped:
        return []
    n = len(stripped)
    start = 1 if stripped[0] == "|" else 0
    if start == n:
        return []
    end = n
    if end > start and stripped[end - 1] == "|":
        bs = 0
        while end - 2 - bs >= start and stripped[end - 2 - bs] == "\\":
            bs += 1
        if bs % 2 == 0:
            end -= 1

    cells: list[str] = []
    buf: list[str] = []
    seg_start = start
    i = start
    while i < end:
        pipe = stripped.find("|", i, end)
        if pipe == -1:
            buf.append(stripped[seg_start:end])
            break
        bs = 0
        while pipe - 1 - bs >= start and stripped[pipe - 1 - bs] == "\\":
            bs += 1
        if bs % 2 == 1:
            buf.append(stripped[seg_start : pipe - 1])
            buf.append("|")
            seg_start = pipe + 1
            i = pipe + 1
        else:
            buf.append(stripped[seg_start:pipe])
            cells.append("".join(buf).strip())
            buf.clear()
            seg_start = pipe + 1
            i = pipe + 1
    cells.append("".join(buf).strip())
    return cells


def _parse_table_separator(line: str) -> tuple[TableAlign, ...] | None:
    """Parse a GFM table delimiter row into per-column alignments, or None if invalid."""
    stripped = line.strip()
    if not stripped or "-" not in stripped:
        return None
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    if not stripped:
        return None
    aligns: list[TableAlign] = []
    for cell in stripped.split("|"):
        part = cell.strip()
        if not part:
            return None
        left = part.startswith(":")
        right = part.endswith(":")
        if left:
            part = part[1:]
        if right:
            part = part[:-1]
        if not part or any(c != "-" for c in part):
            return None
        if left and right:
            aligns.append("center")
        elif right:
            aligns.append("right")
        else:
            aligns.append("left")
    return tuple(aligns)


def _match_table_start(
    rel_line: str, lines: list[str], line_idx: int, base_indent: int
) -> tuple[list[str], tuple[TableAlign, ...]] | None:
    """Return `(header_cells, aligns)` if `lines[line_idx]` and the next line start a GFM table."""
    if line_idx + 1 >= len(lines):
        return None
    if _expand_leading_indent(rel_line)[0] > 3:
        return None
    sep_raw = lines[line_idx + 1]
    if not sep_raw.strip():
        return None
    if base_indent > 0 and _expand_leading_indent(sep_raw)[0] < base_indent:
        return None
    sep_line = _strip_indent_columns(sep_raw, base_indent)
    if _expand_leading_indent(sep_line)[0] > 3:
        return None
    if "|" not in rel_line and "|" not in sep_line:
        return None
    if "|" not in sep_line and _SETEXT_RE.match(sep_line.strip()):
        return None
    aligns = _parse_table_separator(sep_line)
    if aligns is None:
        return None
    header_cells = _split_table_cells(_drop_closed_comments(rel_line))
    if len(header_cells) != len(aligns):
        return None
    return header_cells, aligns


def _starts_simple_block(rel_line: str) -> bool:
    return (
        _parse_fence_open(rel_line) is not None
        or _match_list_marker(rel_line) is not None
        or _match_atx_heading(rel_line) is not None
        or _RULE_RE.match(rel_line) is not None
        or _QUOTE_RE.match(rel_line) is not None
        or _HTML_HEADING_RE.match(rel_line) is not None
        or _BLOCK_WRAPPER_RE.match(rel_line) is not None
        or _SUMMARY_RE.match(rel_line) is not None
    )


def _starts_block_in_item(rel_line: str, lines: list[str], line_idx: int, content_indent: int) -> bool:
    """Return True if `rel_line` starts a child block rather than continuing a list item's text."""
    if _opens_comment(rel_line) or _starts_simple_block(rel_line):
        return True
    return _match_table_start(rel_line, lines, line_idx, content_indent) is not None


def parse_markdown(body: str | None, *, max_characters: int = MAX_BODY_CHARACTERS) -> tuple[MarkdownBlock, ...]:
    """Parse a GitHub PR description into semantic MarkdownBlock objects (MON §6)."""
    raw = (body or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    source = _strip_control_chars(raw)
    truncated = len(source) > max_characters
    if truncated:
        source = source[:max_characters]

    lines = source.split("\n")
    blocks: list[MarkdownBlock] = []
    paragraph: list[str] = []
    paragraph_depth = 0
    list_stack: list[_ListFrame] = []

    def _flush_paragraph() -> None:
        if not paragraph:
            return
        spans = parse_inline("\n".join(paragraph))
        if any(span.text.strip() for span in spans):
            blocks.append(ParagraphBlock(spans=spans, depth=paragraph_depth))
        paragraph.clear()

    idx = 0
    total_lines = len(lines)
    while idx < total_lines:
        line = lines[idx]
        if not line.strip():
            _flush_paragraph()
            idx += 1
            continue

        indent, _ = _expand_leading_indent(line)
        if list_stack and indent < list_stack[-1].content_indent:
            _flush_paragraph()
            while list_stack and indent < list_stack[-1].content_indent:
                list_stack.pop()

        base_indent = list_stack[-1].content_indent if list_stack else 0
        block_depth = len(list_stack)
        rel_indent = indent - base_indent
        rel_line = _strip_indent_columns(line, base_indent)
        rel_trimmed = rel_line.strip()

        # Indented code block (CommonMark §4.4): cannot interrupt a paragraph.
        if rel_indent >= 4 and not paragraph:
            code_indent = base_indent + 4
            code_lines: list[str] = []
            while idx < total_lines:
                cur_line = lines[idx]
                if not cur_line.strip():
                    code_lines.append("")
                    idx += 1
                    continue
                cur_indent, _ = _expand_leading_indent(cur_line)
                if cur_indent < code_indent:
                    break
                code_lines.append(_strip_indent_columns(cur_line, code_indent).replace("\t", "    "))
                idx += 1
            while code_lines and code_lines[-1] == "":
                code_lines.pop()
            blocks.append(CodeBlock(lines=tuple(code_lines), depth=block_depth))
            continue

        fence = _parse_fence_open(rel_line)
        if fence is not None:
            _flush_paragraph()
            fence_char, fence_len = fence
            fence_indent, _ = _expand_leading_indent(rel_line)
            strip_indent = base_indent + fence_indent
            code_lines = []
            idx += 1
            while idx < total_lines:
                if lines[idx].strip() and _expand_leading_indent(lines[idx])[0] < base_indent:
                    break  # The list item ends, and its open fence with it.
                close_candidate = _strip_indent_columns(lines[idx], base_indent)
                if _is_fence_close(close_candidate, fence_char, fence_len):
                    idx += 1
                    break
                code_lines.append(_strip_indent_columns(lines[idx], strip_indent).replace("\t", "    "))
                idx += 1
            blocks.append(CodeBlock(lines=tuple(code_lines), depth=block_depth))
            continue

        if _opens_comment(rel_line):
            _flush_paragraph()
            idx = _skip_comment_block(lines, idx, base_indent)
            continue

        if paragraph and rel_indent <= 3 and _SETEXT_RE.match(rel_trimmed):
            text = "\n".join(paragraph)
            paragraph.clear()
            level = 1 if rel_trimmed[0] == "=" else 2
            blocks.append(
                HeadingBlock(level=level, spans=parse_inline(text, base_variant="heading"), depth=paragraph_depth)
            )
            idx += 1
            continue

        atx = _match_atx_heading(rel_line)
        if atx is not None:
            _flush_paragraph()
            blocks.append(
                HeadingBlock(level=atx[0], spans=parse_inline(atx[1], base_variant="heading"), depth=block_depth)
            )
            idx += 1
            continue

        m = _HTML_HEADING_RE.match(rel_line)
        if m:
            _flush_paragraph()
            blocks.append(
                HeadingBlock(
                    level=int(m.group(1)),
                    spans=parse_inline(m.group(2), base_variant="heading"),
                    depth=block_depth,
                )
            )
            idx += 1
            continue

        if _RULE_RE.match(rel_line):
            _flush_paragraph()
            blocks.append(RuleBlock(depth=block_depth))
            idx += 1
            continue

        if _BLOCK_WRAPPER_RE.match(rel_line):
            idx += 1
            continue

        m = _SUMMARY_RE.match(rel_line)
        if m:
            _flush_paragraph()
            spans = parse_inline(m.group(1), base_variant="bold")
            if any(span.text.strip() for span in spans):
                blocks.append(ParagraphBlock(spans=spans, depth=block_depth))
            idx += 1
            continue

        if _QUOTE_RE.match(rel_line):
            _flush_paragraph()
            quoted: list[str] = []
            while idx < total_lines:
                q_indent, _ = _expand_leading_indent(lines[idx])
                if q_indent < base_indent:
                    break
                q_rel = _strip_indent_columns(lines[idx], base_indent)
                if not _QUOTE_RE.match(q_rel):
                    break
                quoted.append(_QUOTE_RE.sub("", q_rel, count=1))
                idx += 1
            text = "\n".join(quoted).strip()
            spans = parse_inline(text, base_variant="quote")
            if any(span.text.strip() for span in spans):
                blocks.append(QuoteBlock(spans=spans, depth=block_depth))
            continue

        table_start = _match_table_start(rel_line, lines, idx, base_indent)
        if table_start is not None:
            _flush_paragraph()
            header_raw, aligns = table_start
            col_count = len(aligns)
            empty_tail: tuple[tuple[InlineSpan, ...], ...] = ((),) * col_count
            header = tuple(parse_inline(cell) for cell in header_raw)
            body_rows: list[tuple[tuple[InlineSpan, ...], ...]] = []
            idx += 2
            while idx < total_lines and lines[idx].strip():
                t_indent, _ = _expand_leading_indent(lines[idx])
                if t_indent < base_indent:
                    break
                t_rel = _strip_indent_columns(lines[idx], base_indent)
                if "|" not in t_rel or _opens_comment(t_rel) or _starts_simple_block(t_rel):
                    break
                raw_cells = _split_table_cells(_drop_closed_comments(t_rel))
                parsed = tuple(parse_inline(cell) for cell in raw_cells[:col_count])
                if len(parsed) < col_count:
                    parsed = parsed + empty_tail[: col_count - len(parsed)]
                body_rows.append(parsed)
                idx += 1
            blocks.append(TableBlock(header=header, aligns=aligns, rows=tuple(body_rows), depth=block_depth))
            continue

        lm = _match_list_marker(rel_line)
        if lm is not None:
            _flush_paragraph()
            _, content_off, raw_marker, first_text = lm
            item_content_indent = base_indent + content_off
            list_stack.append(
                _ListFrame(
                    content_indent=item_content_indent,
                )
            )
            item_depth = len(list_stack) - 1

            task_m = _TASK_RE.match(first_text)
            kind: ListItemKind
            number: int | None = None
            checked: bool | None = None
            if task_m:
                kind = "task"
                checked = task_m.group(1).lower() == "x"
                first_text = task_m.group(2)
            elif raw_marker[0].isdigit():
                kind = "ordered"
                number = int(raw_marker[:-1])
            else:
                kind = "unordered"

            if not task_m and (
                _parse_fence_open(first_text) is not None or (_opens_comment(first_text) and "-->" not in first_text)
            ):
                # The marker's own line opens a block that only the next lines close: read it as the item's child.
                blocks.append(ListItemBlock(depth=item_depth, kind=kind, spans=(), number=number, checked=checked))
                lines[idx] = " " * item_content_indent + first_text
                continue

            text_parts = [first_text] if first_text else []
            while idx + 1 < total_lines:
                nxt = lines[idx + 1]
                if not nxt.strip():
                    break
                nxt_indent, _ = _expand_leading_indent(nxt)
                if nxt_indent < item_content_indent:
                    break
                nxt_rel = _strip_indent_columns(nxt, item_content_indent)
                if _starts_block_in_item(nxt_rel, lines, idx + 1, item_content_indent):
                    break
                if not text_parts and _expand_leading_indent(nxt_rel)[0] >= 4:
                    break
                idx += 1
                text_parts.append(nxt_rel.strip())

            blocks.append(
                ListItemBlock(
                    depth=item_depth,
                    kind=kind,
                    spans=parse_inline("\n".join(text_parts)),
                    number=number,
                    checked=checked,
                )
            )
            idx += 1
            continue

        if not paragraph:
            paragraph_depth = block_depth
        paragraph.append(rel_trimmed)
        idx += 1

    _flush_paragraph()
    if truncated:
        blocks.append(TruncatedBlock())
    if not blocks:
        return (ParagraphBlock(spans=(InlineSpan(text=EMPTY_DESCRIPTION),)),)
    return tuple(blocks)
