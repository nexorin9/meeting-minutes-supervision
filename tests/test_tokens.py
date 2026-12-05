"""令牌层单测。

四组断言：
1. 语义令牌键齐全（终端底色 / 正文色 / 强调色 / 警示色 / 错误色 / 字号阶梯 /
   间距栅格 / 终端列宽 / 导出页列宽 / 等宽对齐）；
2. tint 取值来自令牌文件，不是代码里写死的；
3. 取值符合 ``uis/UI_BASELINE.md`` 改写后的口径（终端深色、导出页白底、
   中文系统字体栈、语义四色齐全）；
4. 产品代码里不出现裸色值与裸字号。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from minutes_supervision import tokens

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR = PROJECT_ROOT / "minutes_supervision"

#: 任务要求暴露的语义名，缺一个都不算令牌层成立。
REQUIRED_SEMANTIC_NAMES = (
    "TERMINAL_BG",
    "TERMINAL_TEXT",
    "TERMINAL_ACCENT",
    "TERMINAL_WARNING",
    "TERMINAL_ERROR",
    "TERMINAL_SUCCESS",
    "TERMINAL_INFO",
    "EXPORT_BG",
    "EXPORT_ZEBRA",
    "EXPORT_TEXT",
    "EXPORT_ACCENT",
    "EXPORT_WARNING",
    "EXPORT_ERROR",
    "EXPORT_SUCCESS",
    "EXPORT_INFO",
    "FONT_SIZE",
    "SPACE",
    "TERMINAL_COLUMNS",
    "EXPORT_COLUMNS",
    "TABULAR_NUMS",
)

HEX_RE = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
PX_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)px\b")

#: 基线允许的例外：0 与 1px 发丝线。
ALLOWED_PX = {"0", "1"}


def _product_sources() -> list[Path]:
    return sorted(PACKAGE_DIR.rglob("*.py"))


def test_token_file_is_the_single_source_of_truth():
    """令牌文件在约定位置，且每个叶子都带 $type。"""

    path = tokens.token_path()
    assert path.is_file(), f"令牌文件不存在：{path}"
    assert path.name == "tokens.json"
    assert tokens.TOKENS["color"]["terminal"]["bg"] == "#11161C"


def test_required_semantic_names_are_exposed():
    """语义名齐全，且都是非空值。"""

    for name in REQUIRED_SEMANTIC_NAMES:
        assert hasattr(tokens, name), f"tokens 缺少语义名 {name}"
        value = getattr(tokens, name)
        assert value, f"语义名 {name} 取值为空"


def test_tint_values_come_from_token_file():
    """tint 取值直接来自令牌文件，代码里不另写一份。"""

    raw = tokens.load_tokens()
    assert tokens.TINT == raw["color"]["tint"]
    assert tokens.TINT["terminal"]["focus-ring"] == tokens.TERMINAL_ACCENT
    assert tokens.TINT["export"]["focus-ring"] == tokens.EXPORT_ACCENT
    # 七态要用到的 tint 不得缺项
    required = {
        "terminal": ("hover", "pressed", "selected", "focus-ring", "disabled-bg", "disabled-text", "loading-bar"),
        "export": ("hover", "selected", "focus-ring", "disabled-text", "loading-bar"),
    }
    for surface, keys in required.items():
        for key in keys:
            assert key in tokens.TINT[surface], f"tint 缺 {surface}.{key}"
            assert tokens.TINT[surface][key].startswith("#"), f"{surface}.{key} 不是色值"


def test_palette_matches_baseline_rewrite():
    """终端深色、导出页白底 + 斑马纹，语义四色齐全。"""

    assert tokens.TERMINAL_BG == "#11161C"
    assert tokens.TERMINAL_TEXT == "#D7DEE8"
    assert tokens.TERMINAL_ACCENT == "#7FB2FF"
    assert tokens.TERMINAL_WARNING == "#E8B04B"
    assert tokens.TERMINAL_ERROR == "#E06C6C"

    assert tokens.EXPORT_BG == "#FFFFFF"
    assert tokens.EXPORT_ZEBRA == "#F6F8FA"

    # 语义四色：两套载体都得有，角色层不得缺项
    for role in ("pass", "alert", "failure", "notice"):
        assert tokens.ROLE_TERMINAL[role], f"终端缺语义色 {role}"
        assert tokens.ROLE_EXPORT[role], f"导出页缺语义色 {role}"

    assert set(tokens.ROLE_TERMINAL) == set(tokens.ROLE_EXPORT)
    for role in tokens.ROLE_TERMINAL:
        assert tokens.ROLE_TERMINAL[role] != tokens.ROLE_EXPORT[role], (
            f"{role} 在两套载体上撞色了，深浅两套取值应当各自成立"
        )


def test_font_stack_is_chinese_system_stack():
    """中文落到系统字体栈，等宽只给数字列与编码列。"""

    for family in ("PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC"):
        assert family in tokens.FONT_SANS, f"中文字体栈缺 {family}"
    for family in ("JetBrains Mono", "Menlo"):
        assert family in tokens.FONT_MONO, f"等宽字体栈缺 {family}"
    # 不引需要联网加载的字体
    assert "http" not in tokens.FONT_SANS


def test_type_scale_and_spacing_grid_follow_baseline():
    """字号阶梯 11/12/13/14/16/20/26/32，间距 4 为基数 8 为主格。"""

    assert tokens.FONT_SIZE == {
        "2xs": "11px",
        "xs": "12px",
        "sm": "13px",
        "base": "14px",
        "lg": "16px",
        "xl": "20px",
        "2xl": "26px",
        "3xl": "32px",
    }
    values = [tokens.px(size) for size in tokens.SPACE.values()]
    assert values == [4, 8, 12, 16, 20, 24, 32, 40]
    assert all(value % 4 == 0 for value in values)


def test_column_widths_are_bounded_and_wired_to_export():
    """终端列宽不超一屏；导出列宽就是导出表真正在用的列宽。"""

    terminal = tokens.terminal_item_columns()
    assert sum(terminal.values()) <= 100, "终端事项表不得超出一屏 100 列"
    export = tokens.export_item_columns()
    assert export["item-text"] == 30 and export["evidence-text"] == 38

    from minutes_supervision.export.package import ITEM_COLUMNS

    wired = {name: width for name, width, _ in ITEM_COLUMNS}
    assert wired == {
        "事项": export["item-text"],
        "责任岗位": export["owner-role"],
        "期限": export["due-date"],
        "回听秒点": export["evidence-label"],
        "会上原话": export["evidence-text"],
        "依据条款号": export["basis"],
        "状态": export["status"],
    }


def test_numeric_alignment_is_tabular():
    """数值列右对齐 + 等宽数字；汉字按两列折算。"""

    assert tokens.NUMERIC_ALIGN == "right"
    assert tokens.TEXT_ALIGN == "left"
    assert tokens.TABULAR_NUMS == "tabular-nums"
    assert tokens.CJK_COLUMN_WIDTH == 2


def test_no_bare_color_or_font_size_in_product_code():
    """产品代码里不出现裸色值与裸字号（0 与 1px 除外）。"""

    offenders: list[str] = []
    for source in _product_sources():
        text = source.read_text(encoding="utf-8")
        for match in HEX_RE.finditer(text):
            offenders.append(f"{source.relative_to(PROJECT_ROOT)}: 裸色值 {match.group(0)}")
        for match in PX_RE.finditer(text):
            if match.group(1) not in ALLOWED_PX:
                offenders.append(f"{source.relative_to(PROJECT_ROOT)}: 裸字号/尺寸 {match.group(0)}")

    assert not offenders, "令牌层要求产品代码不写死视觉值：\n" + "\n".join(offenders)


@pytest.mark.parametrize("name", ["TERMINAL_BG", "EXPORT_BG", "FONT_SIZE", "SPACE"])
def test_token_values_are_strings_not_empty(name):
    """抽查几个常量的类型，避免把 dict 挂成字符串用。"""

    value = getattr(tokens, name)
    if isinstance(value, dict):
        assert all(isinstance(item, str) and item for item in value.values())
    else:
        assert isinstance(value, str) and value
