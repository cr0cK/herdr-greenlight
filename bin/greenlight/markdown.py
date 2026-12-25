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


@dataclass(frozen=True)
class ParagraphBlock:
    spans: tuple[InlineSpan, ...]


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


@dataclass(frozen=True)
class CodeBlock:
    lines: tuple[str, ...]


@dataclass(frozen=True)
class TableBlock:
    lines: tuple[str, ...]


@dataclass(frozen=True)
class RuleBlock:
    pass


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
_RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?")
# CommonMark: nine digits at most, which also keeps `int()` within its limit.
_LIST_ITEM_RE = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")
_CONT_LINE_RE = re.compile(r"^\s{2,}\S")
_HTML_HEADING_RE = re.compile(r"^\s*<h([1-6])(?:\s[^>]*)?>(.*)</h\1>\s*$", re.IGNORECASE)
_BLOCK_WRAPPER_RE = re.compile(r"^\s*</?(?:details|p|div|blockquote)(?:\s[^>]*)?>\s*$", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"^\s*(?:<details[^>]*>\s*)?<summary(?:\s[^>]*)?>([\s\S]*?)</summary>\s*$", re.IGNORECASE)

_ESCAPABLE = frozenset(r"\`*_{}[]()#+-.!~|<>")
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


def _strip_html_comments(source: str) -> str:
    """Strip HTML comments while tracking fenced code blocks and inline code spans together."""
    if "<!--" not in source:
        return source

    n = len(source)
    bt_run_len, bt_by_len = _scan_backtick_runs(source)

    # Precompute start indices of blank lines so inline code spans never cross blank lines.
    blank_starts: list[int] = []
    pos = 0
    while pos < n:
        nl = source.find("\n", pos)
        line_end = n if nl == -1 else nl
        if not source[pos:line_end].strip():
            blank_starts.append(pos)
        if nl == -1:
            break
        pos = nl + 1

    out: list[str] = []
    i = 0
    seg_start = 0
    at_line_start = True
    fence: tuple[str, int] | None = None

    while i < n:
        if fence is not None:
            nl = source.find("\n", i)
            line_end = n if nl == -1 else nl
            line = source[i:line_end]
            if _is_fence_close(line, fence[0], fence[1]):
                fence = None
            i = n if nl == -1 else nl + 1
            at_line_start = True
            continue

        if at_line_start:
            nl = source.find("\n", i)
            line_end = n if nl == -1 else nl
            opened = _parse_fence_open(source[i:line_end])
            if opened is not None:
                fence = opened
                i = n if nl == -1 else nl + 1
                at_line_start = True
                continue

        ch = source[i]
        if ch == "\n":
            i += 1
            at_line_start = True
            continue

        if ch == "\\" and i + 1 < n and source[i + 1] != "\n":
            i += 2
            at_line_start = False
            continue

        if ch == "`" and i in bt_run_len:
            length = bt_run_len[i]
            runs = bt_by_len[length]
            nxt_idx = bisect.bisect_right(runs, i)
            next_blank_idx = bisect.bisect_right(blank_starts, i)
            limit = blank_starts[next_blank_idx] if next_blank_idx < len(blank_starts) else n
            if nxt_idx < len(runs) and runs[nxt_idx] + length <= limit:
                close_end = runs[nxt_idx] + length
                at_line_start = False
                i = close_end
            else:
                i += length
                at_line_start = False
            continue

        if ch == "<" and source.startswith("<!--", i):
            if i > seg_start:
                out.append(source[seg_start:i])
            close = source.find("-->", i + 4)
            if close == -1:
                return "".join(out)
            i = close + 3
            seg_start = i
            # Preserve at_line_start when the comment started at line start.
            continue

        i += 1
        at_line_start = False

    if seg_start < n:
        out.append(source[seg_start:n])
    return "".join(out)


class _InlineParser:
    """Linear-time inline Markdown parser using precomputed delimiter indices."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.n = len(source)
        self.bt_run_len, self.bt_by_len = _scan_backtick_runs(source)
        self.emph_closers = self._index_emphasis_closers()
        self.bracket_close = self._index_brackets()
        self.paren_close = self._index_parens()
        self.last_gt = source.rfind(">")
        self.last_rparen = source.rfind(")")
        self.last_squote = source.rfind("'")
        self.last_dquote = source.rfind('"')
        self.a_close_positions = self._index_closing_a()

    def _index_emphasis_closers(self) -> dict[str, list[int]]:
        src = self.source
        n = self.n
        closers: dict[str, list[int]] = {"**": [], "__": [], "*": [], "_": []}
        for pos in range(n):
            ch = src[pos]
            if ch not in ("*", "_"):
                continue
            before = src[pos - 1] if pos > 0 else ""
            if not before or before.isspace():
                continue
            # Single delimiter closer
            after1 = src[pos + 1] if pos + 1 < n else ""
            if ch == "*":
                if after1 != "*" and before != "*":
                    closers["*"].append(pos)
            else:
                if not (after1.isalnum() or after1 == "_"):
                    closers["_"].append(pos)
            # Double delimiter closer
            if pos + 1 < n and src[pos + 1] == ch:
                after2 = src[pos + 2] if pos + 2 < n else ""
                if after2 != ch and not (ch == "_" and (after2.isalnum() or after2 == "_")):
                    closers[ch * 2].append(pos)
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
            if ch == "[":
                stack.append(i)
            elif ch == "]" and stack:
                opener = stack.pop()
                matches[opener] = i
            i += 1
        return matches

    def _index_parens(self) -> dict[int, int]:
        """Map `(` to its balanced closing `)` within the same non-whitespace run."""
        src = self.source
        matches: dict[int, int] = {}
        stack: list[int] = []
        for idx, ch in enumerate(src):
            if ch.isspace():
                stack.clear()
            elif ch == "(":
                stack.append(idx)
            elif ch == ")" and stack:
                matches[stack.pop()] = idx
        return matches

    def _index_closing_a(self) -> list[int]:
        lower = self.source.lower()
        positions: list[int] = []
        pos = 0
        while True:
            found = lower.find("</a>", pos)
            if found == -1:
                break
            positions.append(found)
            pos = found + 4
        return positions

    def _read_link_destination(self, open_paren: int, end: int) -> tuple[str, int] | None:
        """Read `(url ["title"])` starting at the `(` index `open_paren`."""
        src = self.source
        if open_paren >= self.last_rparen:
            return None
        idx = open_paren + 1
        while idx < end and src[idx] == " ":
            idx += 1
        if idx >= end:
            return None

        if src[idx] == "<":
            if idx >= self.last_gt:
                return None
            close = src.find(">", idx + 1, end)
            if close < 0:
                return None
            url = src[idx + 1 : close]
            idx = close + 1
        else:
            # Fast balanced-paren lookup inside the non-whitespace token.
            if idx == open_paren + 1 and open_paren in self.paren_close:
                close_p = self.paren_close[open_paren]
                if close_p < end:
                    url = src[idx:close_p]
                    return (url, close_p + 1) if url else None
            # Otherwise scan at most to the next whitespace or unmatched `)`.
            tok_start = idx
            depth = 0
            while idx < end and not src[idx].isspace():
                ch = src[idx]
                if ch == "(":
                    if idx in self.paren_close and self.paren_close[idx] < end:
                        idx = self.paren_close[idx] + 1
                        continue
                    depth += 1
                elif ch == ")":
                    if depth == 0:
                        break
                    depth -= 1
                idx += 1
            if depth != 0:
                return None
            url = src[tok_start:idx]

        if not url:
            return None

        # Optional whitespace + quoted title.
        ws_start = idx
        while idx < end and src[idx].isspace():
            idx += 1
        if idx > ws_start and idx < end and src[idx] in ('"', "'"):
            q = src[idx]
            last_q = self.last_dquote if q == '"' else self.last_squote
            if idx >= last_q:
                return None
            close_q = src.find(q, idx + 1, end)
            if close_q < 0:
                return None
            idx = close_q + 1
            while idx < end and src[idx] == " ":
                idx += 1

        if idx < end and src[idx] == ")":
            return (url, idx + 1)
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

        attrs: dict[str, str] = {}
        while idx < end:
            ws_start = idx
            while idx < end and src[idx] in " \t\n":
                idx += 1
            if idx >= end:
                return None
            if src[idx] == ">":
                return (tag_name, False, idx + 1, attrs)
            if src[idx] == "/" and idx + 1 < end and src[idx + 1] == ">":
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
                    last_q = self.last_dquote if q == '"' else self.last_squote
                    if val_idx >= last_q:
                        return None
                    close_q = src.find(q, val_idx + 1, end)
                    if close_q < 0:
                        return None
                    attrs[attr_name] = src[val_idx + 1 : close_q]
                    idx = close_q + 1
                else:
                    val_m = _UNQUOTED_VAL_RE.match(src, val_idx, end)
                    if not val_m:
                        return None
                    attrs[attr_name] = val_m.group(0)
                    idx = val_m.end()
            else:
                attrs[attr_name] = ""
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
                auto_m = _AUTOLINK_RE.match(src, idx, end)
                if auto_m:
                    raw_url = auto_m.group(1)
                    safe_url = _safe_http_url(raw_url)
                    if safe_url:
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


def _is_table_separator(line: str) -> bool:
    stripped = line.strip()
    if not stripped or "-" not in stripped:
        return False
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    if not stripped:
        return False
    cells = stripped.split("|")
    for cell in cells:
        part = cell.strip()
        if not part:
            return False
        if part.startswith(":"):
            part = part[1:]
        if part.endswith(":"):
            part = part[:-1]
        if not part or any(c != "-" for c in part):
            return False
    return True


def parse_markdown(body: str | None, *, max_characters: int = MAX_BODY_CHARACTERS) -> tuple[MarkdownBlock, ...]:
    """Parse a GitHub PR description into semantic MarkdownBlock objects (MON §6)."""
    raw = (body or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    raw = _strip_control_chars(raw)
    source = _strip_html_comments(raw)
    truncated = len(source) > max_characters
    if truncated:
        source = source[:max_characters]

    lines = source.split("\n")
    blocks: list[MarkdownBlock] = []
    paragraph: list[str] = []
    list_indents: list[int] = []

    def _flush_paragraph() -> None:
        if not paragraph:
            return
        spans = parse_inline("\n".join(paragraph))
        if any(span.text.strip() for span in spans):
            blocks.append(ParagraphBlock(spans=spans))
        paragraph.clear()

    idx = 0
    total_lines = len(lines)
    while idx < total_lines:
        line = lines[idx]
        trimmed = line.strip()
        if not _LIST_ITEM_RE.match(line) and not _CONT_LINE_RE.match(line):
            list_indents.clear()

        fence = _parse_fence_open(line)
        if fence is not None:
            _flush_paragraph()
            fence_char, fence_len = fence
            code_lines: list[str] = []
            idx += 1
            while idx < total_lines and not _is_fence_close(lines[idx], fence_char, fence_len):
                code_lines.append(lines[idx].replace("\t", "    "))
                idx += 1
            blocks.append(CodeBlock(lines=tuple(code_lines)))
            idx += 1
            continue

        if not trimmed:
            _flush_paragraph()
            idx += 1
            continue

        if paragraph and _SETEXT_RE.match(trimmed):
            text = "\n".join(paragraph)
            paragraph.clear()
            level = 1 if trimmed[0] == "=" else 2
            blocks.append(HeadingBlock(level=level, spans=parse_inline(text, base_variant="heading")))
            idx += 1
            continue

        atx = _match_atx_heading(line)
        if atx is not None:
            _flush_paragraph()
            blocks.append(HeadingBlock(level=atx[0], spans=parse_inline(atx[1], base_variant="heading")))
            idx += 1
            continue

        m = _HTML_HEADING_RE.match(line)
        if m:
            _flush_paragraph()
            blocks.append(HeadingBlock(level=int(m.group(1)), spans=parse_inline(m.group(2), base_variant="heading")))
            idx += 1
            continue

        if _RULE_RE.match(line):
            _flush_paragraph()
            blocks.append(RuleBlock())
            idx += 1
            continue

        if _BLOCK_WRAPPER_RE.match(line):
            idx += 1
            continue

        m = _SUMMARY_RE.match(line)
        if m:
            _flush_paragraph()
            spans = parse_inline(m.group(1), base_variant="bold")
            if any(span.text.strip() for span in spans):
                blocks.append(ParagraphBlock(spans=spans))
            idx += 1
            continue

        if _QUOTE_RE.match(line):
            _flush_paragraph()
            quoted: list[str] = []
            while idx < total_lines and _QUOTE_RE.match(lines[idx]):
                quoted.append(_QUOTE_RE.sub("", lines[idx], count=1))
                idx += 1
            text = "\n".join(quoted).strip()
            spans = parse_inline(text, base_variant="quote")
            if any(span.text.strip() for span in spans):
                blocks.append(QuoteBlock(spans=spans))
            continue

        # MON §6: a table keeps its source text.
        if "|" in line and idx + 1 < total_lines and _is_table_separator(lines[idx + 1]):
            _flush_paragraph()
            table_lines = [line, lines[idx + 1]]
            idx += 2
            while idx < total_lines and "|" in lines[idx] and lines[idx].strip():
                table_lines.append(lines[idx])
                idx += 1
            blocks.append(TableBlock(lines=tuple(table_lines)))
            continue

        m = _LIST_ITEM_RE.match(line)
        if m:
            _flush_paragraph()
            indent = len(m.group(1).replace("\t", "    "))
            while list_indents and indent < list_indents[-1]:
                list_indents.pop()
            if not list_indents or indent > list_indents[-1]:
                list_indents.append(indent)
            depth = len(list_indents) - 1

            raw_marker = m.group(2)
            text_parts = [m.group(3)]
            task_m = _TASK_RE.match(text_parts[0])
            kind: ListItemKind
            number: int | None = None
            checked: bool | None = None
            if task_m:
                kind = "task"
                checked = task_m.group(1).lower() == "x"
                text_parts[0] = task_m.group(2)
            elif raw_marker[0].isdigit():
                kind = "ordered"
                number = int(raw_marker[:-1])
            else:
                kind = "unordered"

            while (
                idx + 1 < total_lines
                and _CONT_LINE_RE.match(lines[idx + 1])
                and not _LIST_ITEM_RE.match(lines[idx + 1])
            ):
                idx += 1
                text_parts.append(lines[idx].strip())

            blocks.append(
                ListItemBlock(
                    depth=depth,
                    kind=kind,
                    spans=parse_inline("\n".join(text_parts)),
                    number=number,
                    checked=checked,
                )
            )
            idx += 1
            continue

        paragraph.append(trimmed)
        idx += 1

    _flush_paragraph()
    if truncated:
        blocks.append(TruncatedBlock())
    if not blocks:
        return (ParagraphBlock(spans=(InlineSpan(text=EMPTY_DESCRIPTION),)),)
    return tuple(blocks)
