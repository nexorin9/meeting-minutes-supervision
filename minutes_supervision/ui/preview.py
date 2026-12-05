"""界面骨架页：把三块与导出报告页版式摆在同一屏，逐态可切换查看。

    python -m minutes_supervision.ui.preview --state hover

三块是运行摘要、督办事项表、TTY 确认面板；导出报告页按白底打印件的调色板
单独预览。只渲染静态假数据，不接业务逻辑——真实数据由批处理任务灌进来。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console
from rich.style import Style
from rich.text import Text

from .. import tokens
from ..layout import (
    EXPORT_ITEM_COLUMNS,
    TERMINAL_ITEM_COLUMNS,
    console_width,
    split_threshold,
)
from ..models import Item
from . import sample_data
from .confirm_panel import render_confirm_panel
from .export_page import render_export_page, render_export_state
from .items_table import build_items_table, render_items_table, render_progress
from .states import (
    ALL_STATES,
    STATE_EMPTY,
    STATE_ERROR,
    STATE_LOADING,
    state_style,
)
from .summary import render_run_summary


def _terminal_console(file=None) -> Console:
    """终端会话的 console：深色底，宽度按令牌列宽算。"""

    return Console(
        file=file,
        width=console_width(TERMINAL_ITEM_COLUMNS),
        style=Style(bgcolor=tokens.TERMINAL_BG),
        highlight=False,
    )


def _export_console(file=None) -> Console:
    """导出报告页的 console：白底打印件，宽度按导出列宽算。"""

    return Console(
        file=file,
        width=console_width(EXPORT_ITEM_COLUMNS),
        style=Style(bgcolor=tokens.EXPORT_BG),
        highlight=False,
    )


def _items_for_state(state: str, items: list[Item]) -> list[Item]:
    """按状态给事项：空态没事项、错态没判定、加载态还没抽出来。"""

    if state in {STATE_EMPTY, STATE_ERROR, STATE_LOADING}:
        return []
    return items


def render_skeleton(
    console: Console,
    state: str = "default",
    items=None,
    export_console: Console | None = None,
    *,
    summary=None,
) -> None:
    """渲染一个状态下的界面骨架。

    ``summary`` 可注入真实批次摘要（运行摘要直接渲染真实计数，进度条带真实
    批次与轨数）；不注入时沿用示例数据，骨架页与既有 API 不变。
    """

    items = items if items is not None else sample_data.demo_items()
    style = state_style(state)
    visible = _items_for_state(state, items)
    run_summary = summary or sample_data.demo_summary(visible)

    console.print(
        Text(
            f"界面状态：{style.label}　{style.note}",
            style=Style(color=style.accent, bold=True),
        )
    )
    render_run_summary(console, run_summary, style)

    if state == STATE_LOADING:
        render_progress(
            console,
            style,
            batch_id=run_summary.batch_id,
            track_count=run_summary.track_count,
        )

    table = build_items_table(visible)
    render_items_table(console, table, style, state)

    render_confirm_panel(console, visible, 0, style)

    if export_console is not None:
        export_console.print(
            Text("导出报告页版式（白底打印件）", style=Style(color=tokens.EXPORT_ACCENT, bold=True))
        )
        if state in {STATE_LOADING, STATE_ERROR, STATE_EMPTY}:
            render_export_state(export_console, state)
        else:
            render_export_page(export_console, sample_data.demo_meeting(), visible)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minutes-supervision-ui",
        description="界面骨架预览：运行摘要 / 督办事项表 / 确认面板 / 导出报告页版式",
    )
    parser.add_argument(
        "--state",
        default="default",
        choices=list(ALL_STATES),
        help="要查看的界面状态（默认 default）",
    )
    parser.add_argument(
        "--surface",
        default="both",
        choices=["terminal", "export", "both"],
        help="预览哪一块界面（默认两块都看）",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=0,
        help=f"演示用的事项条数；超过 {split_threshold()} 条会提示分批导出",
    )
    parser.add_argument("--out", type=Path, default=None, help="把预览写进文件而不是标准输出")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    items = sample_data.demo_items_bulk(args.rows) if args.rows else sample_data.demo_items()

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        handle = args.out.open("w", encoding="utf-8")
    else:
        handle = sys.stdout

    try:
        terminal_console = _terminal_console(handle)
        export_console = _export_console(handle) if args.surface in {"export", "both"} else None
        render_skeleton(
            terminal_console,
            state=args.state,
            items=items,
            export_console=export_console,
        )
    finally:
        if handle is not sys.stdout:
            handle.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
