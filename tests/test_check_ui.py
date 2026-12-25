"""Tests for scripts/check_ui.py covering every breach kind and the empty-tree failure."""

from __future__ import annotations

from pathlib import Path

import check_ui
from conftest import ROOT


def _write_fake_repo(tmp_path: Path, body: str, *, rel: str = "bin/greenlight/screen.py") -> Path:
    ui_file = tmp_path / check_ui.DESIGN_SYSTEM_DIR / "tokens.py"
    ui_file.parent.mkdir(parents=True, exist_ok=True)
    ui_file.write_text("INSET_X = 2\n", encoding="utf-8")

    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    return tmp_path


def test_repository_passes_composition_check():
    breaches = check_ui.check_repository(ROOT)
    assert breaches == []
    assert check_ui.main([str(ROOT)]) == 0


def test_fails_when_no_files_found_outside_ui(tmp_path: Path):
    ui_file = tmp_path / check_ui.DESIGN_SYSTEM_DIR / "tokens.py"
    ui_file.parent.mkdir(parents=True, exist_ok=True)
    ui_file.write_text("INSET_X = 2\n", encoding="utf-8")

    breaches = check_ui.check_repository(tmp_path)
    assert len(breaches) == 1
    assert breaches[0].kind == "no-files"
    assert check_ui.main([str(tmp_path)]) == 1


def test_breach_escape_sequence(tmp_path: Path):
    repo = _write_fake_repo(tmp_path, 'BAD = "\\x1b[31mred"\nRAW = b"\\x1b[2J"\nDYN = chr(27)\n')
    kinds = [b.kind for b in check_ui.check_repository(repo)]
    assert kinds == ["escape-sequence", "escape-sequence", "escape-sequence"]


def test_breach_color_or_attribute(tmp_path: Path):
    repo = _write_fake_repo(
        tmp_path,
        "\n".join(
            [
                'HEX = "#ff8087"',
                "s = Style(bold=True)",
                'widget(fg=31, bg=40, tone="red")',
                "x = ROLE_STYLES",
            ]
        )
        + "\n",
    )
    kinds = {b.kind for b in check_ui.check_repository(repo)}
    assert kinds == {"color-or-attribute"}
    assert len(check_ui.check_repository(repo)) >= 5


def test_breach_direct_cell_write(tmp_path: Path):
    repo = _write_fake_repo(
        tmp_path,
        "\n".join(
            [
                'c = Cell("x")',
                'grid.put_text(r, c, "hi")',
                "grid.cells[r][c] = None",
            ]
        )
        + "\n",
    )
    kinds = [b.kind for b in check_ui.check_repository(repo)]
    assert kinds == ["direct-cell-write", "direct-cell-write", "direct-cell-write"]


def test_breach_box_or_block_char(tmp_path: Path):
    repo = _write_fake_repo(tmp_path, 'DIV = "│"\nBAR = "▅▁"\nHALF = "▄"\n')
    kinds = [b.kind for b in check_ui.check_repository(repo)]
    assert kinds == ["box-or-block-char", "box-or-block-char", "box-or-block-char"]


def test_breach_layout_number(tmp_path: Path):
    repo = _write_fake_repo(
        tmp_path,
        "\n".join(
            [
                "WIDE_BREAKPOINT = 100",
                "def render(cols, rows):",
                "    if cols < 36 or rows < 10:",
                "        return panel(width=24, gap=1)",
            ]
        )
        + "\n",
    )
    breaches = check_ui.check_repository(repo)
    assert all(b.kind == "layout-number" for b in breaches)
    assert len(breaches) >= 4


def test_design_system_folder_is_exempt(tmp_path: Path):
    repo = _write_fake_repo(tmp_path, "from greenlight.ui import Message\nM = Message('ok')\n")
    ui_comp = repo / check_ui.DESIGN_SYSTEM_DIR / "sample.py"
    ui_comp.write_text('ESC = "\\x1b[0m"\nGLYPH = "─"\nWIDTH = 24\n', encoding="utf-8")
    assert check_ui.check_repository(repo) == []


def test_positional_layout_arguments_fail_and_valid_calls_pass(tmp_path: Path):
    bad = _write_fake_repo(
        tmp_path / "bad",
        "\n".join(
            [
                'Message("x").draw(grid, 4, 2, 32)',
                'Message("x").measure(32)',
                "Grid(48, 20)",
            ]
        )
        + "\n",
    )
    breaches = check_ui.check_repository(bad)
    assert breaches
    assert all(b.kind == "layout-number" for b in breaches)
    assert len(breaches) == 6

    good = _write_fake_repo(
        tmp_path / "good",
        "\n".join(
            [
                "page.render(grid)",
                "Grid(ctx.cols, ctx.rows)",
                "items = list(range(4, 32))",
            ]
        )
        + "\n",
    )
    assert check_ui.check_repository(good) == []


def test_qualified_style_references_fail_and_non_style_attrs_pass(tmp_path: Path):
    bad = _write_fake_repo(
        tmp_path / "bad",
        "\n".join(
            [
                's1 = tokens.ROLE_STYLES["accent"]',
                "s2 = ui.tokens.ANSI_RED",
                "s3 = tokens.DEFAULT_STYLE",
            ]
        )
        + "\n",
    )
    kinds = [b.kind for b in check_ui.check_repository(bad)]
    assert kinds == ["color-or-attribute", "color-or-attribute", "color-or-attribute"]

    good = _write_fake_repo(
        tmp_path / "good",
        "\n".join(
            [
                'msg = Message("ok", tone="muted")',
                "mode = ctx.frame.layout",
            ]
        )
        + "\n",
    )
    assert check_ui.check_repository(good) == []


def test_scoped_reverse_keyword_allows_sorting_and_rejects_ui_calls(tmp_path: Path):
    good = _write_fake_repo(
        tmp_path / "good",
        "\n".join(
            [
                "ordered = sorted(prs, key=updated, reverse=True)",
                "prs.sort(key=updated, reverse=True)",
            ]
        )
        + "\n",
    )
    assert check_ui.check_repository(good) == []

    bad = _write_fake_repo(
        tmp_path / "bad",
        "\n".join(
            [
                'Message("x", reverse=True)',
                'Button("Open", action="open", reverse=True)',
                "comp.draw(grid, reverse=True)",
            ]
        )
        + "\n",
    )
    kinds = [b.kind for b in check_ui.check_repository(bad)]
    assert kinds == ["color-or-attribute", "color-or-attribute", "color-or-attribute"]
