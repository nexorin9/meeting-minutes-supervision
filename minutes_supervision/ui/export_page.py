"""导出报告页版式：纪要分节 + 事项表。

导出页是白底打印件，用导出调色板：回听秒点列与依据条款号列走强调色，
隔行铺斑马纹，分节末尾标出该节由哪位岗位提出。终端预览按同一份列定义渲染，
院办在打印前就能看到最终版式；落盘仍由 ``export/`` 负责。
"""

from __future__ import annotations

from rich import box
from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text

from ..export.package import build_sections
from ..layout import EXPORT_ITEM_COLUMNS, TONE_ACCENT, TONE_MUTED, clause_labels
from ..models import Item, Meeting
from .states import (
    STATE_EMPTY,
    STATE_ERROR,
    STATE_LOADING,
    EMPTY_PENDING,
    ERROR_MODEL_DEGRADED,
    empty_notice,
    error_notice,
    export_role_color,
    export_tone_color,
    state_style,
)


def _section_table(section: dict) -> Table:
    """一节事项的表：列宽取令牌，秒点列与依据列走强调色。"""

    grid = Table(
        box=box.SIMPLE_HEAD,
        show_edge=False,
        expand=False,
        padding=(0, 1),
        header_style=Style(color=export_tone_color(TONE_MUTED), bold=True),
    )
    for spec in EXPORT_ITEM_COLUMNS:
        grid.add_column(
            spec.name,
            width=spec.width,
            justify=spec.align,
            no_wrap=True,
            overflow="ellipsis",
        )
    for entry in section["entries"]:
        cells = []
        for position, spec in enumerate(EXPORT_ITEM_COLUMNS):
            text = entry[_FIELD_KEYS[position]]
            tone = TONE_ACCENT if spec.tone == TONE_ACCENT else "primary"
            cells.append(Text(text, style=Style(color=export_tone_color(tone))))
        grid.add_row(*cells)
    return grid


#: 各列在分节条目里的取值键（与 layout 的列顺序一致）。
_FIELD_KEYS = (
    "item_text",
    "owner_role",
    "due_date",
    "evidence_label",
    "evidence_text",
    "basis",
    "status",
)


def render_export_page(console: Console, meeting: Meeting, items: list[Item]) -> None:
    """渲染导出报告页预览：纪要分节 + 事项表。"""

    title = meeting.title or meeting.topic or "院务会议纪要（草稿）"
    console.print(Text(f"# {title}", style=Style(color=export_tone_color("primary"), bold=True)))
    console.print(
        Text(
            f"会议号：{meeting.meeting_id}　会议日期：{meeting.meeting_date or '待确认'}"
            f"　科室：{meeting.dept_name or meeting.dept_code or '待确认'}",
            style=Style(color=export_tone_color(TONE_MUTED)),
        )
    )
    console.print(
        Text(
            "本稿由录音转写后机器整理生成，待人工逐条确认后方可交办；制度条款为提示，不是结论。",
            style=Style(color=export_tone_color("notice")),
        )
    )

    sections = build_sections(items)
    if not sections:
        console.print(
            Text(
                "本批没有待确认事项。先跑一次批处理："
                "python -m minutes_supervision batch --inbox 批次目录 --out out",
                style=Style(color=export_tone_color("notice")),
            )
        )
        return

    for section in sections:
        console.print(
            Text(f"## {section['title']}", style=Style(color=export_tone_color("primary"), bold=True))
        )
        if section["raised_by"]:
            console.print(
                Text(
                    f"本节由「{section['raised_by']}」提出",
                    style=Style(color=export_tone_color(TONE_MUTED)),
                )
            )
        console.print(_section_table(section))


def render_export_notice(console: Console, item: Item) -> None:
    """导出页上的单条依据标注：条款号 + 「需人工确认」提示。"""

    console.print(
        Text(
            f"依据条款号：{clause_labels(item.basis_clause_ids)}　"
            "经验推断·制度关联提示，需人工确认",
            style=Style(color=export_tone_color(TONE_ACCENT)),
        )
    )


def render_export_state(console: Console, state: str) -> None:
    """导出报告页上的加载 / 空 / 错三态：与终端同文案口径，走白底打印调色板。

    打印件同样会遇到「还没产物 / 没有事项 / 降级未判定」，三态不能只留在终端。
    """

    if state == STATE_LOADING:
        title = "导出报告页：正在生成导出包（转写 → 抽取 → 规则 → 导出）。"
        detail = state_style(STATE_LOADING).note
        tone = "notice"
    elif state == STATE_ERROR:
        title = "导出报告页：本批未产出任何判定，导出包只含转写与待人工整理标记。"
        detail = error_notice(ERROR_MODEL_DEGRADED).advice
        tone = "failure"
    elif state == STATE_EMPTY:
        notice = empty_notice(EMPTY_PENDING)
        title, detail, tone = f"导出报告页：{notice.message}", notice.action, "notice"
    else:
        return
    console.print(Text(title, style=Style(color=export_role_color(tone), bold=True)))
    console.print(Text(detail, style=Style(color=export_tone_color(TONE_MUTED))))
