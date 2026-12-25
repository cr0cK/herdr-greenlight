"""Tests for Markdown parsing, link scheme filtering, and control-character sanitization (MON §3, §6)."""

from __future__ import annotations

import time

import greenlight.markdown as markdown_mod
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
    assert any(isinstance(b, ListItemBlock) and b.kind == "ordered" and b.number == 1 for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.depth == 1 and b.kind == "unordered" for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.kind == "task" and b.checked is True for b in blocks)
    assert any(isinstance(b, ListItemBlock) and b.kind == "task" and b.checked is False for b in blocks)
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


def test_markdown_html_tags_comments_and_code_contexts():
    # ordinary comparisons with < and > must not be stripped as HTML tags.
    blocks = parse_markdown("if a<b && c>d then return a<b")
    assert len(blocks) == 1
    assert isinstance(blocks[0], ParagraphBlock)
    assert "".join(s.text for s in blocks[0].spans) == "if a<b && c>d then return a<b"

    # Inline code containing `<!--` must NOT swallow the rest of the paragraph.
    code_comment = parse_markdown("Use `<!--` to open a comment. Still visible.")
    assert len(code_comment) == 1
    assert isinstance(code_comment[0], ParagraphBlock)
    texts = [(s.variant, s.text) for s in code_comment[0].spans]
    assert ("code", "<!--") in texts
    assert any("Still visible." in t for _, t in texts)

    # A fenced code block inside an HTML comment must NOT expose its contents.
    fenced_in_comment = parse_markdown("Before\n<!--\n```python\nsecret = 1\n```\n-->\nAfter\n")
    rendered = " ".join(s.text for b in fenced_in_comment if hasattr(b, "spans") for s in b.spans) + " ".join(
        line for b in fenced_in_comment if isinstance(b, CodeBlock) for line in b.lines
    )
    assert "Before" in rendered
    assert "After" in rendered
    assert "secret" not in rendered

    # Unclosed HTML comment still hides a fenced block inside it.
    unclosed_comment = parse_markdown("Visible\n<!--\n```\nhidden\n```\n")
    assert not any(isinstance(b, CodeBlock) for b in unclosed_comment)
    assert "hidden" not in " ".join(s.text for b in unclosed_comment if hasattr(b, "spans") for s in b.spans)


def test_markdown_semantic_list_boundary():
    # parser returns semantic list data and does not duplicate ui/tokens.MAX_LIST_DEPTH.
    assert not hasattr(markdown_mod, "MAX_LIST_DEPTH")
    deep = "\n".join(f"{'  ' * d}- level {d}" for d in range(8))
    blocks = parse_markdown(deep)
    depths = [b.depth for b in blocks if isinstance(b, ListItemBlock)]
    assert depths == list(range(8))
    assert not hasattr(blocks[0], "marker")


# What a quadratic pass takes at 20,000 characters, and a linear one never does.
LINEAR_CPU_MS = 100.0


def _cpu_ms(run):
    """Best CPU time of three runs, which the load of the machine does not change, and the last result."""
    best = float("inf")
    for _ in range(3):
        start = time.thread_time()
        result = run()
        best = min(best, (time.thread_time() - start) * 1000.0)
    return best, result


def test_markdown_never_raises_on_hostile_nesting_or_numbers():
    nested = parse_markdown("[" * 3_000 + "a" + "](x)" * 3_000)
    assert "a" in "".join(s.text for b in nested for s in b.spans)
    numbered = parse_markdown("1" * 5_000 + ". x")
    assert [type(b) for b in numbered] == [ParagraphBlock]
    assert parse_markdown("123456789. x")[0].number == 123_456_789


def test_markdown_parse_stays_linear_on_20k_adversarial_inputs():
    # no 20,000-character input makes the parser slower than linear.
    cases = {
        "backticks": "before " + "`" * 19_993,
        "alt_backticks": ("`` ` " * 4_000)[:20_000],
        "stars": ("*a " * 6_667)[:20_000],
        "double_stars": ("**a " * 5_000)[:20_000],
        "underscores": ("_a " * 6_667)[:20_000],
        "brackets": "[" * 20_000,
        "bracket_pairs": ("[[" * 5_000) + ("]]" * 5_000),
        "open_links": ("[a](http://x" * 1_667)[:20_000],
        "open_angle_links": ("[a](<" * 4_000)[:20_000],
        "less_than": "<" * 20_000,
        "open_tags": ("<a href='x'>" * 1_667)[:20_000],
        "unclosed_tag_attr": ("<a b='c" * 2_857)[:20_000] + ">",
        "greater_than": ">" * 20_000,
        "nested_lists": "\n".join(f"{'  ' * (i % 10)}- item {i}" for i in range(1_200))[:20_000],
        "nested_quotes": ("> > > quote text\n" * 1_200)[:20_000],
        "long_link": "[" + ("x " * 1_000) + "](" + "https://example.com/" + ("a" * 2_000) + ")",
        "url_then_parens": "http://x" + ")" * 19_992,
        "blank_line_of_spaces": " " * 19_999 + "x",
    }
    for name, body in cases.items():
        elapsed_ms, blocks = _cpu_ms(lambda body=body: parse_markdown(body))
        assert blocks, f"{name} produced no blocks"
        assert elapsed_ms < LINEAR_CPU_MS, f"{name} took {elapsed_ms:.1f} ms"


def test_description_draw_stays_linear_on_long_link_and_20k_body():
    # Drawing a long link or a 20,000-character description stays linear: each URL is sanitized once, not per cell.
    from greenlight.ui import Viewport

    long_url = "https://example.com/" + ("a" * 2_000)
    long_link_body = "[" + ("x " * 1_000) + f"]({long_url})"
    blocks = parse_markdown(long_link_body)

    def _draw(content, cols: int) -> Grid:
        grid = Grid(cols, 40)
        Viewport(children=[Description(content)], offset=0).draw(grid, 0, 0, 36, cols)
        return grid

    elapsed_ms, grid = _cpu_ms(lambda: _draw(blocks, 60))
    assert elapsed_ms < LINEAR_CPU_MS, f"drawing a long link took {elapsed_ms:.1f} ms"

    # All link cells share the sanitized URL object.
    link_cells = [c for row in grid.cells for c in row if c.link]
    assert link_cells
    first_link = link_cells[0].link
    assert first_link == long_url
    assert all(c.link is first_link for c in link_cells)

    # Also test a ~19,600-char description with repeated long links drawn in a 40-row viewport.
    many_links = "\n\n".join(f"See [{'word ' * 30}]({long_url}) item {i}" for i in range(9))
    blocks2 = parse_markdown(many_links)
    elapsed_ms, _ = _cpu_ms(lambda: _draw(blocks2, 48))
    assert elapsed_ms < LINEAR_CPU_MS, f"drawing a 20,000-character body took {elapsed_ms:.1f} ms"
