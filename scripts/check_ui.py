#!/usr/bin/env python3
"""Design-system composition check for herdr-greenlight.

Enforces that code outside the design system folder (DESIGN_SYSTEM_DIR) only
composes design-system components and never embeds escape sequences, colors or
text attributes, direct cell writes, box/block characters, or literal layout
positions, widths, gaps, or breakpoints.
"""

from __future__ import annotations

import ast
import itertools
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SOURCE_ROOT = Path("bin")
# Single source of truth for the design system folder.
DESIGN_SYSTEM_DIR = Path("bin/greenlight/ui")

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_RAW_COLOR_NAMES = frozenset({"red", "green", "yellow", "blue", "cyan", "magenta", "white", "black", "gray", "grey"})
_STYLE_CALLS = frozenset({"Style", "Color", "Rgb", "Role", "style_for"})
_STYLE_NAMES = frozenset(
    {
        "ROLE_STYLES",
        "DEFAULT_STYLE",
        "ANSI_RED",
        "ANSI_GREEN",
        "ANSI_YELLOW",
        "ANSI_BLUE",
        "ANSI_MAGENTA",
        "ANSI_CYAN",
    }
)
_STYLE_KWARGS = frozenset(
    {"fg", "bg", "color", "background", "rgb_fg", "rgb_bg", "style", "bold", "dim", "italic", "underline"}
)
# `reverse` is valid on non-UI sorting calls (`sorted(..., reverse=True)`, `.sort(reverse=True)`).
_SCOPED_STYLE_KWARGS = frozenset({"reverse"})
_VARIANT_KWARGS = frozenset({"variant", "tone", "role"})
_DIRECT_CELL_CALLS = frozenset({"Cell"})
_DIRECT_CELL_METHODS = frozenset(
    {
        "put_cell",
        "put_text",
        "set_cell",
        "write_cell",
        "fill_rect",
        "blit",
        "draw_hline",
        "draw_vline",
        "hline",
        "vline",
    }
)
_PRESENTATION_METHODS = frozenset({"draw", "render", "render_diff", "style_for", *_DIRECT_CELL_METHODS})
_LAYOUT_POS_METHODS = frozenset({"draw", "measure"})
_LAYOUT_POS_CALLS = frozenset({"Grid", "HitTarget", "ViewportRegion"})
_LAYOUT_KWARGS = frozenset(
    {
        "x",
        "y",
        "row",
        "col",
        "rows",
        "cols",
        "width",
        "height",
        "gap",
        "pad",
        "padding",
        "margin",
        "inset",
        "min_width",
        "max_width",
        "min_height",
        "max_height",
        "breakpoint",
        "wide_width",
        "split_col",
    }
)
_LAYOUT_DIM_NAMES = frozenset(
    {"width", "height", "cols", "rows", "columns", "term_width", "term_height", "screen_width", "screen_height"}
)
_LAYOUT_CONST_SUFFIXES = ("_WIDTH", "_HEIGHT", "_GAP", "_BREAKPOINT", "_PADDING", "_MARGIN", "_INSET", "_ROWS", "_COLS")
_LAYOUT_CONST_EXACT = frozenset({"WIDTH", "HEIGHT", "GAP", "BREAKPOINT", "PADDING", "MARGIN", "INSET", "COLS", "ROWS"})


@dataclass(frozen=True)
class Breach:
    path: Path
    line: int
    kind: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line}: [{self.kind}] {self.message}"


def _is_number(node: ast.AST) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        return _is_number(node.operand)
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool)


def _has_box_or_block_char(value: str) -> str | None:
    for ch in value:
        cp = ord(ch)
        if 0x2500 <= cp <= 0x259F:
            return ch
    return None


def _is_layout_const_name(name: str) -> bool:
    upper = name.upper()
    return upper in _LAYOUT_CONST_EXACT or upper.endswith(_LAYOUT_CONST_SUFFIXES)


def _is_layout_dim_expr(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in _LAYOUT_DIM_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in _LAYOUT_DIM_NAMES
    return False


def _call_target_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_presentation_call(func: ast.expr) -> bool:
    name = _call_target_name(func)
    if not name:
        return False
    return name[0].isupper() or name in _PRESENTATION_METHODS


class _FileChecker(ast.NodeVisitor):
    def __init__(self, path: Path) -> None:
        self.path = path
        self.breaches: list[Breach] = []

    def _add(self, node: ast.AST, kind: str, message: str) -> None:
        self.breaches.append(Breach(self.path, getattr(node, "lineno", 1), kind, message))

    def visit_Constant(self, node: ast.Constant) -> None:
        val = node.value
        if isinstance(val, str):
            if "\x1b" in val or "\x9b" in val:
                self._add(node, "escape-sequence", "escape sequence literal outside design system")
            if _HEX_COLOR_RE.match(val):
                self._add(node, "color-or-attribute", f"literal hex color {val!r} outside design system")
            glyph = _has_box_or_block_char(val)
            if glyph is not None:
                self._add(node, "box-or-block-char", f"box/block glyph {glyph!r} outside design system")
        elif isinstance(val, bytes) and (b"\x1b" in val or b"\x9b" in val):
            self._add(node, "escape-sequence", "escape sequence bytes literal outside design system")

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in _STYLE_NAMES:
            self._add(node, "color-or-attribute", f"direct style token {node.id!r} outside design system")

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in _STYLE_NAMES:
            self._add(node, "color-or-attribute", f"direct style token .{node.attr} outside design system")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name):
            if func.id == "chr" and len(node.args) == 1 and isinstance(node.args[0], ast.Constant):
                if node.args[0].value in (0x1B, 0x9B):
                    self._add(node, "escape-sequence", "constructed ESC/CSI character outside design system")
            elif func.id in _STYLE_CALLS:
                self._add(node, "color-or-attribute", f"direct style/color call {func.id}() outside design system")
            elif func.id in _DIRECT_CELL_CALLS:
                self._add(node, "direct-cell-write", f"direct {func.id}() construction outside design system")
        elif isinstance(func, ast.Attribute):
            if func.attr in _STYLE_CALLS:
                self._add(node, "color-or-attribute", f"direct style/color call .{func.attr}() outside design system")
            elif func.attr in _DIRECT_CELL_METHODS:
                self._add(node, "direct-cell-write", f"direct cell draw .{func.attr}() outside design system")

        is_layout_pos_call = (
            (isinstance(func, ast.Attribute) and func.attr in _LAYOUT_POS_METHODS)
            or (isinstance(func, ast.Name) and func.id in _LAYOUT_POS_CALLS)
            or (isinstance(func, ast.Attribute) and func.attr in _LAYOUT_POS_CALLS)
        )
        if is_layout_pos_call:
            for arg in node.args:
                if _is_number(arg):
                    self._add(arg, "layout-number", "literal positional layout number outside design system")

        for kw in node.keywords:
            if kw.arg is None:
                continue
            if kw.arg in _STYLE_KWARGS or (kw.arg in _SCOPED_STYLE_KWARGS and _is_presentation_call(func)):
                self._add(kw, "color-or-attribute", f"style/color keyword {kw.arg!r} outside design system")
            elif (
                kw.arg in _VARIANT_KWARGS
                and isinstance(kw.value, ast.Constant)
                and isinstance(kw.value.value, str)
                and kw.value.value.lower() in _RAW_COLOR_NAMES
            ):
                self._add(kw, "color-or-attribute", f"look-based color name {kw.value.value!r} for {kw.arg!r}")
            elif kw.arg in _LAYOUT_KWARGS and _is_number(kw.value):
                self._add(kw, "layout-number", f"literal layout number for {kw.arg!r} outside design system")

        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._check_assign_target(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self._check_assign_target(node.target, node.value)
        self.generic_visit(node)

    def _check_assign_target(self, target: ast.AST, value: ast.AST) -> None:
        if isinstance(target, ast.Subscript):
            base = target.value
            while isinstance(base, ast.Subscript):
                base = base.value
            if isinstance(base, ast.Attribute) and base.attr == "cells":
                self._add(target, "direct-cell-write", "direct write to .cells outside design system")
        elif isinstance(target, ast.Name) and _is_layout_const_name(target.id) and _is_number(value):
            self._add(target, "layout-number", f"literal layout constant {target.id!r} outside design system")

    def visit_Compare(self, node: ast.Compare) -> None:
        operands = [node.left, *node.comparators]
        for left, right in itertools.pairwise(operands):
            if (_is_layout_dim_expr(left) and _is_number(right)) or (_is_layout_dim_expr(right) and _is_number(left)):
                self._add(node, "layout-number", "literal layout breakpoint/size comparison outside design system")
                break
        self.generic_visit(node)


def check_file(path: Path, *, rel_to: Path | None = None) -> list[Breach]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    display_path = path.relative_to(rel_to) if rel_to is not None else path
    checker = _FileChecker(display_path)
    checker.visit(tree)
    return checker.breaches


def discover_files(root: Path, *, source_root: Path = SOURCE_ROOT, ui_dir: Path = DESIGN_SYSTEM_DIR) -> list[Path]:
    src = (root / source_root).resolve()
    ui = (root / ui_dir).resolve()
    if not src.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(src.rglob("*.py")):
        resolved = path.resolve()
        try:
            resolved.relative_to(ui)
            continue
        except ValueError:
            files.append(path)
    return files


def check_repository(root: Path, *, source_root: Path = SOURCE_ROOT, ui_dir: Path = DESIGN_SYSTEM_DIR) -> list[Breach]:
    files = discover_files(root, source_root=source_root, ui_dir=ui_dir)
    if not files:
        return [Breach(source_root, 1, "no-files", f"no Python files found to check outside {ui_dir}")]
    breaches: list[Breach] = []
    for path in files:
        breaches.extend(check_file(path, rel_to=root))
    return breaches


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]).resolve() if args else Path(__file__).resolve().parent.parent
    breaches = check_repository(root)
    if breaches:
        for breach in breaches:
            print(breach.format(), file=sys.stderr)
        return 1
    checked = discover_files(root)
    print(f"check_ui: {len(checked)} files clean outside {DESIGN_SYSTEM_DIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
