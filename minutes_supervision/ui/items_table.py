"""督办事项表：版式计算、筛选排序与终端渲染。

列宽走令牌、数值列右对齐（等宽数字，终端里靠固定列宽对齐）、行高走令牌；
表头是粘性表头（``SIMPLE_HEAD`` 在滚动区顶部保留表头并加发丝分隔线），
行悬停可高亮指定行；超过阈值的行数提示分批导出，不静默截断。

筛选排序是一个不碰渲染的纯函数 :func:`filter_and_sort`，状态与岗位、期限
三列都可筛可选；筛错字段给显式错误码，不静默返回。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rich import box
from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text

from ..layout import (
    TERMINAL_ITEM_COLUMNS,
    ColumnSpec,
    TONE_MUTED,
    item_row,
    row_leading,
    split_threshold,
)
from ..models import (
    ALL_STATUSES,
    STATUS_CONFIRMED,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
    Item,
)
from .states import (
    PROGRESS_PHASES,
    STATE_DISABLED,
    STATE_EMPTY,
    STATE_ERROR,
    STATE_FOCUS,
    STATE_HOVER,
    STATE_LOADING,
    STATE_PRESSED,
    EMPTY_PENDING,
    ERROR_MODEL_DEGRADED,
    StateStyle,
    base_bg,
    empty_notice,
    error_notice,
    feedback_notice,
    state_style,
    terminal_role_color,
    terminal_tone_color,
)

#: 筛选排序的错误码：未知排序字段 / 未知状态一律显式报错，不静默忽略。
ERR_UNKNOWN_SORT_FIELD = "ui_unknown_sort_field"
ERR_UNKNOWN_STATUS = "ui_unknown_status"

#: 业务状态码 → 中文标签（与事项表「状态」列口径一致）。
STATUS_LABELS: dict[str, str] = {
    STATUS_PENDING_CONFIRM: "待确认",
    STATUS_CONFIRMED: "已确认",
    STATUS_WRITTEN_BACK: "已写回",
    STATUS_RECEIPTED: "已回执",
    STATUS_DEGRADED: "已降级",
    STATUS_FAILED: "已失败",
}

#: 中文标签 → 业务状态码；筛选时两种写法都接受。
STATUS_CODES: dict[str, str] = {label: code for code, label in STATUS_LABELS.items()}

#: 排序字段白名单：状态、责任岗位、期限三列可筛可选。
SORT_FIELDS = ("status", "owner_role", "due_date")

#: 数值列（表头名）：渲染时右对齐并走等宽数字令牌。
_NUMERIC_COLUMN = "回听秒点"


def _status_rank(status: str) -> tuple[int, str]:
    """状态码 → 迁移序位：未知状态排末尾，同档按码名稳定排序。"""

    try:
        return (ALL_STATUSES.index(status), status)
    except ValueError:
        return (len(ALL_STATUSES), status)


def _due_key(item: Item) -> tuple[bool, str]:
    """期限排序键：无期限排末尾，其余按 ``YYYY-MM-DD`` 字典序（即时间序）。"""

    return (not bool(item.due_date), item.due_date or "")


def filter_and_sort(
    items: list[Item],
    *,
    status: str | None = None,
    owner_role: str | None = None,
    due_before: str | None = None,
    due_after: str | None = None,
    sort_by: str | None = None,
    descending: bool = False,
) -> list[Item]:
    """按状态 / 责任岗位 / 期限筛选并可排序，返回新列表（不改动入参）。

    - ``status``：中文标签（待确认 / 已确认 / 已写回 / 已回执）或业务状态码，二者等价；
    - ``owner_role``：责任岗位精确匹配；
    - ``due_before`` / ``due_after``：期限不晚于 / 不早于（含端点，``YYYY-MM-DD``）；
    - ``sort_by``：``status`` / ``owner_role`` / ``due_date`` 三列之一；None 保持原序；
    - ``descending``：反转排序方向。

    筛错字段给显式错误码，不静默返回空集。
    """

    wanted_status: str | None = None
    if status:
        wanted_status = STATUS_CODES.get(status, status)
        if wanted_status not in ALL_STATUSES:
            raise ValueError(
                f"[{ERR_UNKNOWN_STATUS}] 未知状态 {status!r}，"
                f"可用状态：{'、'.join(STATUS_LABELS.values())}"
            )

    if sort_by is not None and sort_by not in SORT_FIELDS:
        raise ValueError(
            f"[{ERR_UNKNOWN_SORT_FIELD}] 未知排序字段 {sort_by!r}，可用字段：{'、'.join(SORT_FIELDS)}"
        )

    result = [
        item
        for item in items
        if (wanted_status is None or item.status == wanted_status)
        and (owner_role is None or item.owner_role == owner_role)
        and (due_before is None or (item.due_date is not None and item.due_date <= due_before))
        and (due_after is None or (item.due_date is not None and item.due_date >= due_after))
    ]

    if sort_by == "status":
        result.sort(key=lambda item: _status_rank(item.status), reverse=descending)
    elif sort_by == "owner_role":
        result.sort(key=lambda item: (item.owner_role is None, item.owner_role or ""), reverse=descending)
    elif sort_by == "due_date":
        result.sort(key=_due_key, reverse=descending)
    return result


@dataclass(frozen=True)
class Cell:
    """单元格：取值、语气、对齐方式、显示宽度。"""

    text: str
    tone: str
    align: str
    width: int


@dataclass
class ItemsTable:
    """事项表的版式结果：列定义 + 行 + 分批提示。"""

    columns: tuple[ColumnSpec, ...]
    rows: list[list[Cell]] = field(default_factory=list)
    split_hint: str = ""

    @property
    def row_count(self) -> int:
        return len(self.rows)


def build_items_table(
    items: list[Item], columns: tuple[ColumnSpec, ...] = TERMINAL_ITEM_COLUMNS
) -> ItemsTable:
    """把事项列表算成表格版式。"""

    rows: list[list[Cell]] = []
    for item in items:
        cells: list[Cell] = []
        for (text, tone), spec in zip(item_row(item), columns):
            cells.append(Cell(text=text, tone=tone, align=spec.align, width=spec.width))
        rows.append(cells)

    hint = ""
    threshold = split_threshold()
    if len(rows) > threshold:
        hint = (
            f"本批 {len(rows)} 条事项超过 {threshold} 行，请按议题或责任岗位分批导出；"
            "本表未做截断，导出物同样保留全部条目。"
        )
    return ItemsTable(columns=columns, rows=rows, split_hint=hint)


def _active_row(state: str) -> int | None:
    """指针 / 焦点所在行；没有交互时返回 ``None``（整表同态）。"""

    if state in {STATE_HOVER, STATE_PRESSED, STATE_FOCUS}:
        return 0
    return None


def _cell_style(cell: Cell, style: StateStyle, focused: bool) -> Style:
    """单元格样式：语气取色；焦点态的当前格另加强调色与下划线。"""

    color = terminal_tone_color(cell.tone, style)
    if focused:
        color = style.accent
    return Style(color=color, bold=style.bold, underline=focused)


def render_items_table(
    console: Console,
    table: ItemsTable,
    style: StateStyle | None = None,
    state: str | None = None,
) -> None:
    """渲染督办事项表到终端。

    ``box.SIMPLE_HEAD`` 是终端里的粘性表头：表头常驻首行并以发丝线分隔正文；
    数值列（回听秒点）走令牌右对齐，固定列宽等价于等宽 tabular-nums。
    """

    style = style or state_style(state or "default")
    state = state or style.name

    if state == STATE_ERROR:
        render_error_state(console, style)
        return
    # 无可核对数据：显式空态或默认类状态下的一张空表，都落到空态给下一步动作，
    # 不留一张空白表；加载态由 render_progress 接管，不在此判空。
    if state == STATE_EMPTY or (table.row_count == 0 and state != STATE_LOADING):
        render_empty_state(console, style)
        return

    grid = Table(
        box=box.SIMPLE_HEAD,
        show_edge=False,
        expand=False,
        padding=(0, 1),
        leading=row_leading("compact"),
        header_style=Style(color=terminal_tone_color(TONE_MUTED, style), bold=True),
    )
    for spec in table.columns:
        grid.add_column(
            spec.name,
            width=spec.width,
            justify=spec.align,
            no_wrap=True,
            overflow="ellipsis",
        )

    active = _active_row(state)
    for index, row in enumerate(table.rows):
        row_bg = style.bg if active is None or index == active else base_bg()
        cells = []
        for position, cell in enumerate(row):
            cell_style = _cell_style(cell, style, focused=active is not None and index == active and position == 0)
            cells.append(Text(cell.text, style=cell_style))
        grid.add_row(*cells, style=Style(bgcolor=row_bg))

    console.print(grid)

    if state == STATE_DISABLED:
        console.print(Text(style.note, style=Style(color=style.fg)))
    if table.split_hint:
        console.print(Text(table.split_hint, style=Style(color=style.accent)))


def render_empty_state(
    console: Console, style: StateStyle | None = None, kind: str = EMPTY_PENDING
) -> None:
    """空态：给说明与下一步动作，不给空白页。

    ``kind`` 支持名单为空 / 无待确认事项 / 本批无新增督办三种；
    默认沿用原「无待确认事项」文案，骨架页与既有 API 不受影响。
    """

    style = style or state_style(STATE_EMPTY)
    notice = empty_notice(kind)
    console.print(Text(notice.message, style=Style(color=style.fg)))
    console.print(Text(notice.action, style=Style(color=style.accent)))


def render_error_state(
    console: Console, style: StateStyle | None = None, kind: str = ERROR_MODEL_DEGRADED
) -> None:
    """错态：给可读原因与处置建议，不显示堆栈。

    ``kind`` 支持端点不可达 / 模型降级 / 字段缺失 / 权限不足四类；
    默认沿用模型降级文案，既有 API 不受影响。
    """

    style = style or state_style(STATE_ERROR)
    notice = error_notice(kind)
    console.print(Text(notice.title, style=Style(color=terminal_role_color(notice.tone), bold=True)))
    console.print(Text(notice.advice, style=Style(color=style.accent)))


def render_progress(
    console: Console,
    style: StateStyle | None = None,
    *,
    batch_id: str = "",
    track_count: int = 0,
    stage: int = 0,
) -> None:
    """加载态：分阶段进度（转写 / 抽取 / 规则 / 导出）+ 当前批次与轨数。

    进度条与文案的色值走令牌（``style.accent`` 取加载态 tint）；阶段进度按
    ``stage`` 推进，0 表示全部待办。超过两秒的操作因此有即时反馈。
    """

    from rich.progress import BarColumn, Progress, TextColumn

    style = style or state_style(STATE_LOADING)
    progress = Progress(
        TextColumn("{task.description}"),
        BarColumn(complete_style=style.accent, finished_style=style.accent),
        TextColumn("{task.completed}/{task.total}"),
        console=console,
        transient=False,
    )
    current = max(0, min(stage, len(PROGRESS_PHASES)))
    for index, phase in enumerate(PROGRESS_PHASES):
        task_id = progress.add_task(phase, total=1)
        if index < current:
            progress.update(task_id, completed=1)
    head = f"批处理进度（批次 {batch_id or '当前批次'} ｜ 音轨 {track_count} 条）"
    console.print(Text(head, style=Style(color=style.accent, bold=True)))
    console.print(progress)
    console.print(Text("阶段：转写 → 抽取 → 规则 → 导出", style=Style(color=style.fg)))
    console.print(Text(style.note, style=Style(color=style.fg)))


def render_feedback(
    console: Console,
    kind: str,
    *,
    detail: str = "",
    style: StateStyle | None = None,
) -> None:
    """toast 式文本反馈：确认成功 / 写回成功 / 单条失败。

    用富文本前缀（如 ``[写回成功]``）而非真实 toast 库或 emoji 图标；
    单条失败给出失败条目定位提示，方便院办按错误码逐条重放。
    """

    notice = feedback_notice(kind)
    style = style or state_style("default")
    message = f"{notice.prefix} {detail or notice.hint}".strip()
    console.print(Text(message, style=Style(color=terminal_role_color(notice.tone), bold=True)))
