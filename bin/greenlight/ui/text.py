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


def _is_emoji_like(ch: str) -> bool:
    cp = ord(ch)
    # The emoji blocks only: ideographs such as U+20BB7 come after them.
    if 0x1F000 <= cp <= 0x1FAFF or cp in (0x2194, 0x2195):
        return True
    return unicodedata.category(ch) == "So" and cp >= 0x2000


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
                if width > 0 and (ord(ch) >= 0x00A9 or (i < n and clean[i] == "\u20e3")):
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
