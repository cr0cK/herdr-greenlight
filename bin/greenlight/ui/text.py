"""Grapheme width measurement, control-character removal, truncation, and wrapping."""

from __future__ import annotations

import unicodedata

from greenlight.ui.tokens import ELLIPSIS


def _is_control_char(ch: str) -> bool:
    cp = ord(ch)
    return cp < 0x20 or 0x7F <= cp <= 0x9F


def sanitize(text: str, *, multiline: bool = False) -> str:
    """Remove terminal control characters; collapse line breaks to spaces in one-line mode."""
    if not text:
        return ""
    if multiline:
        normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
        out: list[str] = []
        for ch in normalized:
            if ch == "\n":
                out.append("\n")
            elif ch == "\t":
                out.append(" ")
            elif not _is_control_char(ch):
                out.append(ch)
        return "".join(out)

    normalized = text.replace("\r\n", " ")
    out = []
    for ch in normalized:
        if ch in ("\n", "\r", "\t", "\u2028", "\u2029"):
            out.append(" ")
        elif not _is_control_char(ch):
            out.append(ch)
    return "".join(out)


def _is_regional_indicator(ch: str) -> bool:
    return 0x1F1E6 <= ord(ch) <= 0x1F1FF


def _is_skin_tone(ch: str) -> bool:
    return 0x1F3FB <= ord(ch) <= 0x1F3FF


def _is_zero_width_extender(ch: str) -> bool:
    cp = ord(ch)
    # Soft hyphen takes 1 cell in herdr 0.9.5, unlike other Cf characters.
    if cp == 0x00AD:
        return False
    if cp == 0x200D or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return True
    if _is_skin_tone(ch):
        return True
    return unicodedata.category(ch) in ("Mn", "Me", "Cf")


def _base_char_width(ch: str) -> int:
    if _is_control_char(ch) or _is_zero_width_extender(ch):
        return 0
    # Lone regional indicators take 2 cells in herdr 0.9.5.
    if _is_regional_indicator(ch):
        return 2
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


# Unicode's Extended_Pictographic characters under U+10000, which Python does not give.
_PICTOGRAPHIC_SPANS = (
    "00A9 00AE 203C 2049 2122 2139 2194-2199 21A9-21AA 231A-231B 2328 23CF 23E9-23F3 23F8-23FA 24C2 "
    "25AA-25AB 25B6 25C0 25FB-25FE 2600-2604 260E 2611 2614-2615 2618 261D 2620 2622-2623 2626 262A "
    "262E-262F 2638-263A 2640 2642 2648-2653 265F-2660 2663 2665-2666 2668 267B 267E-267F 2692-2697 2699 "
    "269B-269C 26A0-26A1 26A7 26AA-26AB 26B0-26B1 26BD-26BE 26C4-26C5 26C8 26CE-26CF 26D1 26D3-26D4 "
    "26E9-26EA 26F0-26F5 26F7-26FA 26FD 2702 2705 2708-270D 270F 2712 2714 2716 271D 2721 2728 2733-2734 "
    "2744 2747 274C 274E 2753-2755 2757 2763-2764 2795-2797 27A1 27B0 27BF 2934-2935 2B05-2B07 2B1B-2B1C "
    "2B50 2B55 3030 303D 3297 3299 "
)
_PICTOGRAPHIC = frozenset(
    cp for span in _PICTOGRAPHIC_SPANS.split() for cp in range(int(span[:4], 16), int(span[-4:], 16) + 1)
)


def _is_emoji_like(ch: str) -> bool:
    cp = ord(ch)
    # Ideographs such as U+20BB7 come after the emoji blocks.
    return 0x1F000 <= cp <= 0x1FAFF or cp in _PICTOGRAPHIC


def iter_graphemes(text: str) -> list[tuple[str, int]]:
    """Split sanitized text into atomic `(grapheme, cell_width)` pairs matching herdr."""
    clean = sanitize(text, multiline=False)
    tokens: list[tuple[str, int]] = []
    i = 0
    n = len(clean)
    while i < n:
        start = i
        ch = clean[i]
        i += 1
        if _is_regional_indicator(ch) and i < n and _is_regional_indicator(clean[i]):
            i += 1
            width = 2
            emoji_cluster = True
        else:
            width = _base_char_width(ch)
            emoji_cluster = _is_emoji_like(ch)

        while i < n:
            nxt = clean[i]
            if nxt == "\u200d":
                i += 1
                # UAX #29 GB11: ZWJ only joins emoji-like clusters with an emoji-like successor.
                if emoji_cluster and i < n and _is_emoji_like(clean[i]):
                    joined = clean[i]
                    i += 1
                    if _is_regional_indicator(joined) and i < n and _is_regional_indicator(clean[i]):
                        i += 1
                    if width > 0:
                        width = 2
                continue
            if nxt == "\ufe0f":
                i += 1
                if width > 0 and (_is_emoji_like(ch) or (i < n and clean[i] == "\u20e3")):
                    width = 2
                    emoji_cluster = True
                continue
            if nxt == "\ufe0e":
                i += 1
                # Text presentation selector narrows default-wide emoji (e.g. ⌚︎) to 1 cell.
                if width == 2 and _is_emoji_like(ch):
                    width = 1
                    emoji_cluster = False
                continue
            if _is_skin_tone(nxt):
                i += 1
                if width > 0:
                    width = 2
                    emoji_cluster = True
                continue
            if _is_zero_width_extender(nxt):
                i += 1
                continue
            break

        tokens.append((clean[start:i], width))
    return tokens


def display_width(text: str) -> int:
    """Terminal cell width of `text`, counting wide graphemes as 2 and combining marks as 0."""
    return sum(w for _, w in iter_graphemes(text))


def truncate_visible(text: str, max_width: int, *, ellipsis: str = ELLIPSIS) -> str:
    """Cut `text` at whole grapheme boundaries to `<= max_width` cells, ending with `…`."""
    if max_width <= 0:
        return ""
    clusters = iter_graphemes(text)
    total = sum(w for _, w in clusters)
    if total <= max_width:
        return "".join(g for g, _ in clusters)
    if max_width == 1:
        return ellipsis

    budget = max_width - 1
    out: list[str] = []
    used = 0
    for grapheme, width in clusters:
        if used + width > budget:
            break
        out.append(grapheme)
        used += width
    out.append(ellipsis)
    return "".join(out)


def wrap_text(text: str, max_width: int) -> list[str]:
    """Wrap `text` by words to `max_width` cells; only a word longer than a line is cut."""
    if max_width <= 0:
        return []
    clean = sanitize(text, multiline=True)
    if not clean:
        return [""]

    lines: list[str] = []
    for paragraph in clean.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        words = paragraph.split(" ")
        current = ""
        current_width = 0
        for word in words:
            if not word:
                continue
            word_width = display_width(word)
            if word_width > max_width:
                if current:
                    lines.append(current)
                    current = ""
                    current_width = 0
                lines.append(truncate_visible(word, max_width))
                continue
            if not current:
                current = word
                current_width = word_width
            elif current_width + 1 + word_width <= max_width:
                current = f"{current} {word}"
                current_width += 1 + word_width
            else:
                lines.append(current)
                current = word
                current_width = word_width
        if current:
            lines.append(current)
    return lines or [""]
