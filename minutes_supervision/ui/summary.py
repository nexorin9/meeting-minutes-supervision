"""运行摘要：一屏的主角是那一行计数。

计数与 ``run-summary.json`` 一一对应，终端摘要与导出文件必须显示同一个数；
这里只负责版式，不负责统计。
"""

from __future__ import annotations

from dataclasses import dataclass

from rich import box
from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text

from .. import tokens
from ..models import BatchResult
from ..runsummary import RunSummaryData
from .states import StateStyle, state_style, terminal_tone_color

#: 运行摘要表的列宽取自令牌 column-width.terminal.run-summary。
_LABEL_WIDTH = int(tokens.TERMINAL_COLUMNS["run-summary"]["label"])
_VALUE_WIDTH = int(tokens.TERMINAL_COLUMNS["run-summary"]["value"])


@dataclass
class RunSummary:
    """一次批处理的可核对计数。"""

    batch_id: str
    meeting_id: str
    meeting_date: str
    dept_name: str
    track_count: int = 0
    segment_count: int = 0
    item_count: int = 0
    pending_count: int = 0
    degraded_count: int = 0
    elapsed_ms: int = 0

    @property
    def count_line(self) -> str:
        """主角行：四个计数，一眼看完。"""

        return (
            f"转写 {self.segment_count} 段 ｜ 事项 {self.item_count} 条"
            f" ｜ 待判定 {self.pending_count} 条 ｜ 降级 {self.degraded_count} 条"
        )

    @property
    def elapsed_label(self) -> str:
        seconds = self.elapsed_ms / 1000
        return f"{seconds:.1f} 秒"

    def rows(self) -> list[tuple[str, str]]:
        """次要信息行：批次、会议与耗时。"""

        return [
            ("批次号", self.batch_id),
            ("会议号", self.meeting_id),
            ("会议日期", self.meeting_date),
            ("科室", self.dept_name),
            ("音轨", f"{self.track_count} 条"),
            ("耗时", self.elapsed_label),
        ]


def summary_from_data(data: RunSummaryData) -> RunSummary:
    """从机器可读的 ``run-summary.json`` 数据源构造运行摘要。

    四个计数与 JSON 逐项同源：转写 / 事项 / 待判定 / 降级都直接取 ``data``，
    终端不再另写一套数字——这是任务 43「同一份数据源渲染」的界面侧落点。
    """

    return RunSummary(
        batch_id=data.batch_id,
        meeting_id=data.meeting_id,
        meeting_date=data.meeting_date,
        dept_name=data.dept_name or data.dept_code,
        track_count=data.track_count,
        segment_count=data.segment_count,
        item_count=data.item_count,
        pending_count=data.pending_count,
        degraded_count=data.degraded_count,
        elapsed_ms=data.elapsed_ms,
    )


def summary_from_batch(result: BatchResult) -> RunSummary:
    """从一批真实结果构造运行摘要（会议事实缺失时逐项留空，不猜）。"""

    meeting = result.meeting
    return RunSummary(
        batch_id=result.batch_id,
        meeting_id=meeting.meeting_id if meeting else "",
        meeting_date=meeting.meeting_date if meeting else "",
        dept_name=(meeting.dept_name or meeting.dept_code) if meeting else "",
        track_count=len(meeting.tracks) if meeting else 0,
        segment_count=len(result.segments),
        item_count=len(result.items),
        pending_count=sum(1 for item in result.items if item.needs_review),
        degraded_count=(1 if result.degraded else 0) + len(result.error_codes),
    )


def render_run_summary(
    console: Console, summary: RunSummary, style: StateStyle | None = None
) -> None:
    """渲染运行摘要：主角是计数行，其余是次要信息。"""

    style = style or state_style("default")
    console.print(Text(summary.count_line, style=Style(color=style.accent, bold=True)))

    grid = Table(
        box=box.SIMPLE_HEAD,
        show_edge=False,
        show_header=False,
        padding=(0, 1),
    )
    grid.add_column("", width=_LABEL_WIDTH)
    grid.add_column("", width=_VALUE_WIDTH)
    for label, value in summary.rows():
        grid.add_row(
            Text(label, style=Style(color=terminal_tone_color("muted", style))),
            Text(value, style=Style(color=style.fg)),
        )
    console.print(grid)
