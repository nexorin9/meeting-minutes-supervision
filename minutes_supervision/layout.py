"""列版式契约：终端表与导出表各一套，列宽与行高一律取自设计令牌。

这里只回答三件事：有哪些列、每列多宽、每列的语气（取哪一号语义色）；
外加一行督办事项在表里长什么样。终端渲染由 ``ui/`` 负责，落盘由 ``export/``
负责，两边共用本模块的列定义，不各写一份。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import tokens
from .basis.clauses import clause_by_id
from .models import Item
from .textutil import seconds_label

#: 列语气：决定该列取哪一号语义色。
TONE_PRIMARY = "primary"
TONE_MUTED = "muted"
TONE_ACCENT = "accent"
TONE_WARNING = "warning"
TONE_SUCCESS = "success"
TONE_FAINT = "faint"
TONE_NOTICE = "notice"

#: 语气 → 终端 / 导出页的角色名（角色层在 tokens.py 里按载体各有一套取值）。
TONE_ROLES = {
    TONE_PRIMARY: "primary-text",
    TONE_MUTED: "secondary-text",
    TONE_ACCENT: "highlight",
    TONE_WARNING: "alert",
    TONE_SUCCESS: "pass",
    TONE_FAINT: "faint-text",
    TONE_NOTICE: "notice",
}


@dataclass(frozen=True)
class ColumnSpec:
    """一列的版式契约：名字、显示宽度、对齐方式、语气。"""

    name: str
    width: int
    align: str
    tone: str


def _columns(widths: dict[str, int]) -> tuple[ColumnSpec, ...]:
    """按固定顺序拼一列定义；只有回听秒点列是数值列，右对齐。"""

    order = (
        ("事项", "item-text", TONE_PRIMARY),
        ("责任岗位", "owner-role", TONE_PRIMARY),
        ("期限", "due-date", TONE_PRIMARY),
        ("回听秒点", "evidence-label", TONE_ACCENT),
        ("会上原话", "evidence-text", TONE_MUTED),
        ("依据条款号", "basis", TONE_ACCENT),
        ("状态", "status", TONE_WARNING),
    )
    return tuple(
        ColumnSpec(
            name=name,
            width=int(widths[key]),
            align="right" if key == "evidence-label" else "left",
            tone=tone,
        )
        for name, key, tone in order
    )


#: 终端督办事项表：合计不超一屏，列宽取自 column-width.terminal.items。
TERMINAL_ITEM_COLUMNS = _columns(tokens.TERMINAL_COLUMNS["items"])

#: 导出督办事项表：供打印，列宽取自 column-width.export.items。
EXPORT_ITEM_COLUMNS = _columns(tokens.EXPORT_COLUMNS["items"])


def clause_labels(clause_ids: list[str]) -> str:
    """条款 id 列表 → 导出物里的条款号串（项号-条号，逐字可回指）。"""

    labels: list[str] = []
    for clause_id in clause_ids:
        clause = clause_by_id(clause_id)
        if clause is not None:
            labels.append(f"{clause.item_no}-{clause.sub_no}")
    return "、".join(labels) if labels else "-"


def item_row(item: Item) -> list[tuple[str, str]]:
    """一行督办事项的取值与语气（终端表与导出表同源）。"""

    basis = clause_labels(item.basis_clause_ids)
    status = "需补全" if item.needs_review else "待确认"
    return [
        (item.item_text, TONE_PRIMARY),
        (item.owner_role or "待指认", TONE_PRIMARY),
        (item.due_date or "待确认", TONE_PRIMARY),
        (seconds_label(item.evidence_start_ms), TONE_ACCENT),
        (item.evidence_text or "", TONE_MUTED),
        (basis, TONE_ACCENT if basis != "-" else TONE_FAINT),
        (status, TONE_WARNING if item.needs_review else TONE_PRIMARY),
    ]


def row_leading(name: str = "standard") -> int:
    """行间距（空行数）：行高令牌减一行正文后按行高基数折算。

    紧凑行不加空行（核查类表格要密度），可点行留一行呼吸位。
    """

    raw = tokens.px(tokens.TABLE["row-height"][name])
    text_line = tokens.px(tokens.FONT_SIZE["base"])
    baseline = tokens.px(tokens.TABLE["baseline-line-height"])
    return max(0, int((raw - text_line) / baseline) - 1)


def split_threshold() -> int:
    """单批事项超过多少行就提示分批导出（不静默截断）。"""

    return int(tokens.TABLE["max-rows-before-split"])


def console_width(columns: tuple[ColumnSpec, ...]) -> int:
    """渲染这组列需要的终端宽度：列宽 + 单元格内边距 + 余量。"""

    return sum(column.width for column in columns) + len(columns) * 2 + 2
