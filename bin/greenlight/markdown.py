"""Pure Markdown parser turning PR descriptions into semantic blocks and spans (MON §6)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

MAX_BODY_CHARACTERS = 20_000
MAX_LIST_DEPTH = 4
TRUNCATED_NOTICE = "Cut here. Open on GitHub to read the rest."
EMPTY_DESCRIPTION = "No description."

SpanRole = Literal["plain", "heading", "bold", "italic", "quote", "code", "link", "rule"]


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
    depth: int
    marker: str
    spans: tuple[InlineSpan, ...]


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

_HTTP_URL_RE = re.compile(r"^https?://", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?(?:-->|$)")
_FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
_ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
_HTML_HEADING_RE = re.compile(r"^\s*<h([1-6])(?:\s[^>]*)?>(.*)</h\1>\s*$", re.IGNORECASE)
_SETEXT_RE = re.compile(r"^(=+|-+)$")
_RULE_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_BLOCK_WRAPPER_RE = re.compile(r"^\s*</?(?:details|p|div|blockquote)(?:\s[^>]*)?>\s*$", re.IGNORECASE)
_SUMMARY_RE = re.compile(r"^\s*(?:<details[^>]*>)?\s*<summary[^>]*>([\s\S]*?)</summary>\s*$", re.IGNORECASE)
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_LIST_ITEM_RE = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_TASK_RE = re.compile(r"^\[([ xX])\]\s+(.*)$")

_ESCAPE_RE = re.compile(r"^\\([\\`*_{}\[\]()#+\-.!~|<>])")
_INLINE_CODE_RE = re.compile(r"^(`+)([\s\S]*?[^`])\1(?!`)")
_IMAGE_PREFIX_RE = re.compile(r"^!\[([^\]]*)\]\(")
_LINK_PREFIX_RE = re.compile(r"^\[((?:[^\[\]]|\[[^\]]*\])+)\]\(")
_AUTOLINK_RE = re.compile(r"^<([A-Za-z][A-Za-z0-9+.-]*://[^>\s]+)>")
_BARE_URL_RE = re.compile(r"^https?://[^\s<]+", re.IGNORECASE)
_HTML_LINK_RE = re.compile(r'^<a\s[^>]*?href=["\']([^"\']*)["\'][^>]*>([\s\S]*?)</a>', re.IGNORECASE)
_HTML_IMG_RE = re.compile(r"^<img\s[^>]*>", re.IGNORECASE)
_HTML_ALT_RE = re.compile(r'\balt=["\']([^"\']*)["\']', re.IGNORECASE)
_HTML_BR_RE = re.compile(r"^<br\s*/?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"^</?[A-Za-z][^>]*>")
_LINK_TITLE_RE = re.compile(r'^\s+(?:"[^"]*"|\'[^\']*\')')

_EMPHASIS: tuple[tuple[str, SpanRole], ...] = (
    ("**", "bold"),
    ("__", "bold"),
    ("*", "italic"),
    ("_", "italic"),
)


def _decode_entities(text: str) -> str:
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


def _read_link_destination(source: str, start: int) -> tuple[str, int] | None:
    idx = start
    n = len(source)
    while idx < n and source[idx] == " ":
        idx += 1
    if idx >= n:
        return None

    if source[idx] == "<":
        close = source.find(">", idx + 1)
        if close < 0:
            return None
        url = source[idx + 1 : close]
        idx = close + 1
    else:
        buf: list[str] = []
        depth = 0
        while idx < n and not source[idx].isspace():
            ch = source[idx]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            buf.append(ch)
            idx += 1
        url = "".join(buf)

    title_m = _LINK_TITLE_RE.match(source[idx:])
    if title_m:
        idx += len(title_m.group(0))
    while idx < n and source[idx] == " ":
        idx += 1
    if idx < n and source[idx] == ")" and url:
        return (url, idx + 1)
    return None


def _trim_bare_url(url: str) -> str:
    trimmed = url.rstrip(".,;:!?")
    while trimmed.endswith(")") and trimmed.count("(") < trimmed.count(")"):
        trimmed = trimmed[:-1].rstrip(".,;:!?")
    return trimmed


def _find_closing_delimiter(source: str, delimiter: str, start: int) -> int:
    pos = source.find(delimiter, start)
    dlen = len(delimiter)
    while pos != -1:
        before = source[pos - 1] if pos > 0 else ""
        after = source[pos + dlen] if pos + dlen < len(source) else ""
        if (
            before
            and not before.isspace()
            and not (delimiter[0] == "_" and (after.isalnum() or after == "_"))
            and not (delimiter == "*" and (after == "*" or before == "*"))
            and not (dlen == 2 and after == delimiter[0])
        ):
            return pos
        pos = source.find(delimiter, pos + 1)
    return -1


def _image_placeholder(alt: str) -> str:
    clean = alt.strip()
    return f"[image: {clean}]" if clean else "[image]"


def parse_inline(source: str, *, base_variant: SpanRole = "plain", active_url: str = "") -> tuple[InlineSpan, ...]:
    """Parse inline Markdown into typed InlineSpans."""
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

    idx = 0
    n = len(source)
    while idx < n:
        rest = source[idx:]
        prev = source[idx - 1] if idx > 0 else " "

        m = _ESCAPE_RE.match(rest)
        if m:
            buf.append(m.group(1))
            idx += 2
            continue

        m = _INLINE_CODE_RE.match(rest)
        if m:
            _push(m.group(2).strip(), "code", active_url)
            idx += len(m.group(0))
            continue

        m = _IMAGE_PREFIX_RE.match(rest)
        if m:
            dest = _read_link_destination(rest, len(m.group(0)))
            if dest is not None:
                _push(
                    _image_placeholder(_decode_entities(m.group(1))), "link" if active_url else base_variant, active_url
                )
                idx += dest[1]
                continue

        if not active_url:
            m = _LINK_PREFIX_RE.match(rest)
            if m:
                dest = _read_link_destination(rest, len(m.group(0)))
                if dest is not None:
                    safe_url = _safe_http_url(dest[0])
                    _flush()
                    spans.extend(parse_inline(m.group(1), base_variant=base_variant, active_url=safe_url))
                    idx += dest[1]
                    continue

        m = _AUTOLINK_RE.match(rest)
        if m:
            raw_url = m.group(1)
            safe_url = _safe_http_url(raw_url)
            if safe_url:
                _push(raw_url, "link", safe_url)
            else:
                buf.append(raw_url)
            idx += len(m.group(0))
            continue

        if not active_url and (prev.isspace() or prev == "("):
            m = _BARE_URL_RE.match(rest)
            if m:
                url = _trim_bare_url(m.group(0))
                _push(url, "link", url)
                idx += len(url)
                continue

        if not active_url:
            m = _HTML_LINK_RE.match(rest)
            if m:
                safe_url = _safe_http_url(m.group(1))
                _flush()
                spans.extend(parse_inline(m.group(2), base_variant=base_variant, active_url=safe_url))
                idx += len(m.group(0))
                continue

        m = _HTML_IMG_RE.match(rest)
        if m:
            alt_m = _HTML_ALT_RE.search(m.group(0))
            alt = _decode_entities(alt_m.group(1)) if alt_m else ""
            _push(_image_placeholder(alt), "link" if active_url else base_variant, active_url)
            idx += len(m.group(0))
            continue

        m = _HTML_BR_RE.match(rest)
        if m:
            buf.append("\n")
            idx += len(m.group(0))
            continue

        m = _HTML_TAG_RE.match(rest)
        if m:
            idx += len(m.group(0))
            continue

        matched_emphasis = False
        for delimiter, role in _EMPHASIS:
            dlen = len(delimiter)
            if (
                rest.startswith(delimiter)
                and len(rest) > dlen
                and not rest[dlen].isspace()
                and not (delimiter[0] == "_" and (prev.isalnum() or prev == "_"))
            ):
                closing = _find_closing_delimiter(source, delimiter, idx + dlen + 1)
                if closing != -1:
                    _flush()
                    inner_variant = role if base_variant == "plain" else base_variant
                    spans.extend(
                        parse_inline(source[idx + dlen : closing], base_variant=inner_variant, active_url=active_url)
                    )
                    idx = closing + dlen
                    matched_emphasis = True
                    break
        if matched_emphasis:
            continue

        buf.append(source[idx])
        idx += 1

    _flush()
    return tuple(spans)


def _strip_comments_outside_fences(source: str) -> str:
    """Drop HTML comments everywhere except inside fenced code blocks."""
    lines = source.split("\n")
    out: list[str] = []
    plain_buf: list[str] = []
    in_fence: str | None = None

    def _flush_plain() -> None:
        if plain_buf:
            cleaned = _HTML_COMMENT_RE.sub("", "\n".join(plain_buf))
            out.append(cleaned)
            plain_buf.clear()

    for line in lines:
        if in_fence is None:
            m = _FENCE_RE.match(line)
            if m:
                _flush_plain()
                in_fence = m.group(1)
                out.append(line)
            else:
                plain_buf.append(line)
        else:
            out.append(line)
            if line.strip().startswith(in_fence):
                in_fence = None
    _flush_plain()
    return "\n".join(out)


def _strip_control_chars(text: str) -> str:
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if ch in ("\n", "\t") or (cp >= 0x20 and not (0x7F <= cp <= 0x9F)):
            out.append(ch)
    return "".join(out)


def parse_markdown(body: str | None, *, max_characters: int = MAX_BODY_CHARACTERS) -> tuple[MarkdownBlock, ...]:
    """Parse a GitHub PR description into MarkdownBlock objects (MON §6)."""
    raw = (body or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    raw = _strip_control_chars(raw)
    source = _strip_comments_outside_fences(raw)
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
        if not _LIST_ITEM_RE.match(line) and not re.match(r"^\s{2,}\S", line):
            list_indents.clear()

        m = _FENCE_RE.match(line)
        if m:
            _flush_paragraph()
            fence = m.group(1)
            code_lines: list[str] = []
            idx += 1
            while idx < total_lines and not lines[idx].strip().startswith(fence):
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

        m = _ATX_HEADING_RE.match(line) or _HTML_HEADING_RE.match(line)
        if m:
            _flush_paragraph()
            level = len(m.group(1)) if m.group(1).startswith("#") else int(m.group(1))
            blocks.append(HeadingBlock(level=level, spans=parse_inline(m.group(2), base_variant="heading")))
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
        if "|" in line and idx + 1 < total_lines and _TABLE_SEP_RE.match(lines[idx + 1]):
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
            depth = min(len(list_indents) - 1, MAX_LIST_DEPTH)

            raw_marker = m.group(2)
            text = m.group(3)
            task_m = _TASK_RE.match(text)
            if task_m:
                marker = "[x]" if task_m.group(1).lower() == "x" else "[ ]"
                text = task_m.group(2)
            elif raw_marker[0].isdigit():
                marker = raw_marker.replace(")", ".")
            else:
                marker = "•"

            while (
                idx + 1 < total_lines
                and re.match(r"^\s{2,}\S", lines[idx + 1])
                and not _LIST_ITEM_RE.match(lines[idx + 1])
            ):
                idx += 1
                text += "\n" + lines[idx].strip()

            blocks.append(ListItemBlock(depth=depth, marker=marker, spans=parse_inline(text)))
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
