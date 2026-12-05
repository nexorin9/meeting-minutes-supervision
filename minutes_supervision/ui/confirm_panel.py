"""TTY 确认面板：逐条显示事项与四个动作。

面板是「模型给候选、人来拍板」的那道闸门：显示事项、责任岗位、期限、
回听秒点、会上原话与依据条款号，四个动作分别是确认、驳回、改期限、改派岗位。
本任务只出版式，不接业务逻辑，动作由后续的确认任务落地。
"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.style import Style
from rich.text import Text

from ..layout import item_row
from ..models import Item
from .states import StateStyle, state_style, terminal_tone_color

#: 面板上的动作提示（键位与后续确认任务一致）。
ACTIONS = ("确认 y", "驳回 n", "改期限 d", "改派岗位 r", "跳过 s")

#: 事项各字段的列名，与 layout 的列顺序一致。
_FIELD_NAMES = (
    "事项",
    "责任岗位",
    "期限",
    "回听秒点",
    "会上原话",
    "依据条款号",
    "状态",
)


def render_confirm_panel(
    console: Console,
    items: list[Item],
    index: int = 0,
    style: StateStyle | None = None,
) -> None:
    """渲染当前待确认事项。"""

    style = style or state_style("default")
    if not items:
        console.print(Text("没有待确认事项。", style=Style(color=style.fg)))
        return

    index = max(0, min(index, len(items) - 1))
    item = items[index]
    values = {name: text for (text, _tone), name in zip(item_row(item), _FIELD_NAMES)}

    body = Text()
    body.append(f"第 {index + 1} / {len(items)} 条　", style=Style(color=style.accent, bold=True))
    body.append(f"事项：{values['事项']}\n", style=Style(color=style.fg))
    body.append(
        f"责任岗位：{values['责任岗位']}　期限：{values['期限']}\n",
        style=Style(color=style.fg),
    )
    body.append(
        f"回听秒点：{values['回听秒点']}　依据条款号：{values['依据条款号']}\n",
        style=Style(color=style.fg),
    )
    body.append(f"状态：{values['状态']}\n", style=Style(color=style.fg))
    body.append("\n会上原话：", style=Style(color=terminal_tone_color("muted", style)))
    body.append(
        f"{item.evidence_text or '（未定位到原话）'}",
        style=Style(color=terminal_tone_color("muted", style)),
    )
    if item.needs_review and item.issues:
        body.append(
            f"\n待人工确认：{'；'.join(item.issues)}",
            style=Style(color=style.accent),
        )

    actions = Text()
    actions.append("　｜　".join(ACTIONS), style=Style(color=style.accent))

    console.print(
        Panel(
            body,
            title=f"逐条确认 · {item.item_no}",
            title_align="left",
            border_style=style.accent,
            padding=(1, 2),
        )
    )
    console.print(actions)
