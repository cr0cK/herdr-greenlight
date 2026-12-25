"""Tests for Markdown parsing, link scheme filtering, and control-character sanitization (MON §3, §6)."""

from __future__ import annotations

from greenlight.markdown import (
    EMPTY_DESCRIPTION,
    TRUNCATED_NOTICE,
    CodeBlock,
    HeadingBlock,
    ListItemBlock,
    ParagraphBlock,
    QuoteBlock,
    RuleBlock,
    TableBlock,
    TruncatedBlock,
    parse_markdown,
)
from greenlight.ui import Description, Grid, PullRequestItem, tokens


def test_markdown_all_forms():
    body = """<!-- secret HTML comment -->
# Heading one

A paragraph with **bold**, *italic*, `inline()`, ![screenshot](https://img.example/a.png),
<span>kept text</span> and [a link](https://example.com/docs).

1. First ordered
2. Second ordered

- Outer bullet
  - Nested bullet
- [x] Done task
- [ ] Open task

> Quoted line

```python
x = "<!-- literal inside fence -->"
```

| Col A | Col B |
| --- | --- |
| 1 | 2 |

---
"""
    blocks = parse_markdown(body)
    assert any(isinstance(b, HeadingBlock) and b.spans[0].text == "Heading one" for b in blocks)
    assert any(isinstance(b, ParagraphBlock) for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.marker == "1." for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.depth == 1 and b.marker == "•" for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.marker == "[x]" for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.marker == "[ ]" for b in blocks)
    assert any(isinstance(b, QuoteBlock) and b.spans[0].text == "Quoted line" for b in blocks)
    assert any(isinstance(b, CodeBlock) and "<!-- literal inside fence -->" in b.lines[0] for b in blocks)
    assert any(isinstance(b, TableBlock) and b.lines[0] == "| Col A | Col B |" for b in blocks)
    assert any(isinstance(b, RuleBlock) for b in blocks)

    # Render and inspect visible text.
    grid = Grid(80, 40)
    Description(blocks).draw(grid, 0, 0, 80)
    plain = "\n".join(grid.plain_rows())
    assert "secret HTML comment" not in plain
    assert "<span>" not in plain
    assert "kept text" in plain
    assert "[image: screenshot]" in plain
    assert "| Col A | Col B |" in plain
    assert "│ Quoted line" in plain
    assert "─" * 76 in plain
    assert any(t.link == "https://example.com/docs" and t.kind == "inline_link" for t in grid.targets)

    # Empty or comment-only description reads `No description.`.
    for empty_body in ("", "   \n  ", "<!-- only comment -->"):
        empty_blocks = parse_markdown(empty_body)
        assert len(empty_blocks) == 1
        assert isinstance(empty_blocks[0], ParagraphBlock)
        assert empty_blocks[0].spans[0].text == EMPTY_DESCRIPTION

    # Cut at 20,000 characters ends with `Cut here. Open on GitHub to read the rest.`.
    long_body = "x" * 20_500
    long_blocks = parse_markdown(long_body)
    assert isinstance(long_blocks[-1], TruncatedBlock)
    assert long_blocks[-1].text == TRUNCATED_NOTICE


def test_markdown_link_schemes():
    body = (
        "Valid [http](http://example.com) and [https](https://example.com/p) "
        "vs [js](javascript:alert(1)) [file](file:///etc/passwd) [mail](mailto:a@b.c) "
        "<ftp://example.com/f>"
    )
    blocks = parse_markdown(body)
    grid = Grid(80, 10)
    Description(blocks).draw(grid, 0, 0, 80)

    target_urls = {t.link for t in grid.targets}
    assert target_urls == {"http://example.com", "https://example.com/p"}

    # Verify non-http(s) links have plain style and empty OSC 8 link on every cell.
    plain_rows = grid.plain_rows()
    joined = "\n".join(plain_rows)
    assert "js" in joined and "file" in joined and "mail" in joined and "ftp://example.com/f" in joined
    for r in range(grid.rows):
        for c in range(grid.cols):
            cell = grid.cells[r][c]
            if cell.link:
                assert cell.link in {"http://example.com", "https://example.com/p"}
                assert cell.style == tokens.style_for("link")


def test_control_characters_in_title_and_description():
    dirty_title = "Fix \x1b[31mred\x1b[0m\nsecond line\x07bell"
    grid_pr = Grid(60, 4)
    PullRequestItem(
        status="passed",
        number=10,
        title=dirty_title,
        repo="reed",
        ci_count="1/1",
        age="1 min",
    ).draw(grid_pr, 0, 0, 60)
    row0 = grid_pr.plain_rows()[0]
    assert "Fix [31mred[0m second linebell" in row0
    assert "\x1b" not in row0
    assert "\x07" not in row0
    raw_out = grid_pr.render_diff(None).decode("utf-8")
    assert "\x1b[31mred" not in raw_out

    dirty_body = "Hello \x1b]8;;https://evil.example\x07click\x1b]8;;\x07\x9b2J world"
    blocks = parse_markdown(dirty_body)
    grid_desc = Grid(60, 6)
    Description(blocks).draw(grid_desc, 0, 0, 60)
    plain = "\n".join(grid_desc.plain_rows())
    assert "\x1b" not in plain
    assert "\x07" not in plain
    assert "\x9b" not in plain
    assert grid_desc.targets == []
