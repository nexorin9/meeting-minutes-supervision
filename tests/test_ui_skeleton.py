"""界面骨架的版式单测。

覆盖七件事：
1. 列宽与列对齐一律取自设计令牌（终端与导出各一套）；
2. 七态各有独立文案，状态之间不重样；
3. 空态给下一步动作，错态给原因与处置建议；
4. 超阈值行数提示分批导出，且不做截断；
5. 行高（行间距）取自行高令牌；
6. 渲染出来的颜色就是令牌里的色值（强调色落在秒点列与依据条款号列）；
7. 骨架页一次把三块与导出报告页版式都摆出来。
"""

from __future__ import annotations

import io

from rich.console import Console

from minutes_supervision import tokens
from minutes_supervision.layout import (
    EXPORT_ITEM_COLUMNS,
    TERMINAL_ITEM_COLUMNS,
    row_leading,
    split_threshold,
)
from minutes_supervision.ui import preview, sample_data
from minutes_supervision.ui.items_table import build_items_table, render_items_table
from minutes_supervision.ui.states import (
    ALL_STATES,
    SEVEN_STATES,
    STATE_EMPTY,
    STATE_ERROR,
    state_style,
)


def _rgb(hex_color: str) -> str:
    """十六进制色值 → rich 输出的真彩色参数。"""

    value = hex_color.lstrip("#")
    red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    return f"38;2;{red};{green};{blue}"


def _has_color(output: str, hex_color: str) -> bool:
    """输出里是否用了这个色值（前景色参数）。"""

    return _rgb(hex_color) in output


def _render_console(width: int = 140) -> tuple[Console, io.StringIO]:
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
    )
    return console, buffer


# ── 一、列宽与对齐走令牌 ───────────────────────────────────────────────


def test_terminal_columns_come_from_token():
    """终端事项表的列宽逐列等于令牌值。"""

    widths = tokens.TERMINAL_COLUMNS["items"]
    assert [column.width for column in TERMINAL_ITEM_COLUMNS] == [
        widths["item-text"],
        widths["owner-role"],
        widths["due-date"],
        widths["evidence-label"],
        widths["evidence-text"],
        widths["basis"],
        widths["status"],
    ]
    assert sum(column.width for column in TERMINAL_ITEM_COLUMNS) == 100


def test_export_columns_are_shared_with_export_package():
    """导出表与导出包用的是同一份列定义（宽、顺序、名字都不分叉）。"""

    from minutes_supervision.export.package import ITEM_COLUMNS

    assert ITEM_COLUMNS == tuple(
        (column.name, column.width, column.align) for column in EXPORT_ITEM_COLUMNS
    )
    widths = tokens.EXPORT_COLUMNS["items"]
    assert EXPORT_ITEM_COLUMNS[0].width == widths["item-text"]
    assert EXPORT_ITEM_COLUMNS[3].width == widths["evidence-label"]


def test_numeric_column_is_right_aligned():
    """回听秒点是数值列，右对齐；其余列左对齐。"""

    for columns in (TERMINAL_ITEM_COLUMNS, EXPORT_ITEM_COLUMNS):
        aligns = {column.name: column.align for column in columns}
        assert aligns["回听秒点"] == tokens.NUMERIC_ALIGN
        assert aligns["事项"] == tokens.TEXT_ALIGN


# ── 二、七态 ─────────────────────────────────────────────────────────


def test_seven_states_have_distinct_copy():
    """八种具体状态（空与错拆开）各自有独立文案，不重样。"""

    assert len(SEVEN_STATES) == 7
    assert len(ALL_STATES) == 8
    notes = [state_style(name).note for name in ALL_STATES]
    assert all(note for note in notes)
    assert len(set(notes)) == len(notes)
    labels = [state_style(name).label for name in ALL_STATES]
    assert len(set(labels)) == len(labels)


def test_empty_state_gives_next_action():
    """空态给下一步动作，不给空白页。"""

    note = state_style(STATE_EMPTY).note
    assert "minutes_supervision batch" in note


def test_error_state_gives_cause_and_action_without_traceback():
    """错态给原因与处置建议，不显示堆栈。"""

    note = state_style(STATE_ERROR).note
    assert "LLM_BASE_URL" in note
    assert "Traceback" not in note
    assert "端点不可达" in note


# ── 三、超阈值分批导出 ─────────────────────────────────────────────────


def test_over_threshold_rows_prompt_split_and_keep_every_row():
    """超过阈值提示分批导出，且一行不少地留在表里。"""

    items = sample_data.demo_items_bulk(split_threshold() + 37)
    table = build_items_table(items)
    assert table.row_count == split_threshold() + 37
    assert "分批导出" in table.split_hint
    assert str(split_threshold()) in table.split_hint
    assert "未做截断" in table.split_hint


def test_under_threshold_rows_have_no_split_hint():
    """没超阈值就不给多余的提示。"""

    table = build_items_table(sample_data.demo_items())
    assert table.split_hint == ""


def test_row_leading_comes_from_row_height_token():
    """行间距取自行高令牌：紧凑行不空行，可点行留呼吸位。"""

    assert row_leading("compact") == 0
    assert row_leading("clickable") >= 1
    assert row_leading("compact") < row_leading("clickable")


# ── 四、渲染：颜色就是令牌里的色值 ─────────────────────────────────────


def test_items_table_uses_accent_color_for_evidence_second():
    """秒点列用强调色（渲染出的 ANSI 序列就是令牌里的色值）。"""

    console, buffer = _render_console()
    table = build_items_table(sample_data.demo_items())
    render_items_table(console, table, state_style("default"), "default")
    output = buffer.getvalue()
    assert _has_color(output, tokens.TERMINAL_ACCENT)
    assert "00:13" in output


def test_states_render_differently():
    """悬停、按下、焦点三态的渲染结果互不相同（状态确实落到了画面上）。"""

    outputs = {}
    for state in ("default", "hover", "pressed", "focus"):
        console, buffer = _render_console()
        table = build_items_table(sample_data.demo_items())
        render_items_table(console, table, state_style(state), state)
        outputs[state] = buffer.getvalue()

    assert len(set(outputs.values())) == 4
    # 焦点态：当前格用焦点环色并加下划线，其余态没有下划线
    assert _has_color(outputs["focus"], tokens.TINT["terminal"]["focus-ring"])
    assert "4;38;2;" in outputs["focus"]
    assert "4;38;2;" not in outputs["default"]


def test_disabled_state_drops_to_placeholder_color():
    """禁用态整体走占位色，不与正常态同色。"""

    console, buffer = _render_console()
    table = build_items_table(sample_data.demo_items())
    render_items_table(console, table, state_style("disabled"), "disabled")
    output = buffer.getvalue()
    assert _has_color(output, tokens.TINT["terminal"]["disabled-text"])


# ── 五、导出报告页版式 ─────────────────────────────────────────────────


def test_export_page_marks_section_owner_and_uses_accent():
    """导出页分节末尾标出该节由哪位岗位提出，秒点列走强调色。"""

    from minutes_supervision.ui.export_page import render_export_page

    console, buffer = _render_console(width=160)
    render_export_page(console, sample_data.demo_meeting(), sample_data.demo_items())
    output = buffer.getvalue()
    assert "本节由「设备科」提出" in output
    assert _has_color(output, tokens.EXPORT_ACCENT)
    assert "00:13" in output


def test_export_page_empty_gives_next_action():
    """导出页没有事项时也给出下一步动作。"""

    from minutes_supervision.ui.export_page import render_export_page

    console, buffer = _render_console(width=160)
    render_export_page(console, sample_data.demo_meeting(), [])
    output = buffer.getvalue()
    assert "minutes_supervision batch" in output


# ── 六、骨架页一次摆全 ─────────────────────────────────────────────────


def test_preview_renders_three_blocks_and_export_page(tmp_path):
    """骨架页一次把运行摘要、事项表、确认面板与导出报告页都摆出来。"""

    target = tmp_path / "preview.txt"
    assert preview.main(["--state", "default", "--out", str(target)]) == 0
    output = target.read_text(encoding="utf-8")
    assert "界面状态：默认" in output
    assert "转写 10 段 ｜ 事项 4 条" in output
    assert "逐条确认" in output
    assert "导出报告页版式" in output
    assert "确认 y" in output


def test_preview_state_switch_changes_banner(tmp_path):
    """逐态可切换查看：状态横幅随参数变。"""

    target = tmp_path / "preview.txt"
    preview.main(["--state", "empty", "--out", str(target)])
    output = target.read_text(encoding="utf-8")
    assert "界面状态：空态" in output
    assert "本批没有待确认事项。" in output
