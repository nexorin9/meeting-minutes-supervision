"""核心界面接真实批次数据的渲染单测（任务 44）。

覆盖五件事：
1. 运行摘要渲染真实计数（转写 / 事项 / 待判定 / 降级），与 run-summary 同源；
2. 督办事项表行数与内部结构一致（每行每格来自真实 Item）；
3. 列宽、对齐一律取自设计令牌；
4. 筛选排序纯函数：按状态 / 责任岗位 / 期限可筛可选，排序后行序正确；
5. 无可核对数据时落到空态并给下一步动作，不留空白表。
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from minutes_supervision import tokens
from minutes_supervision.models import (
    ALL_STATUSES,
    STATUS_CONFIRMED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
    BatchResult,
    Item,
    Meeting,
    RosterEntry,
    Segment,
    Track,
)
from minutes_supervision.runsummary import build_run_summary
from minutes_supervision.ui import (
    ERR_UNKNOWN_SORT_FIELD,
    ERR_UNKNOWN_STATUS,
    STATUS_CODES,
    STATUS_LABELS,
    build_items_table,
    filter_and_sort,
    render_items_table,
    render_run_summary,
    summary_from_batch,
    summary_from_data,
)
from minutes_supervision.ui.states import state_style


def _render_console(width: int = 140) -> tuple[Console, io.StringIO]:
    """ Truecolor 终端，便于核对 ANSI 色值与固定列宽。"""

    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
    )
    return console, buffer


def _real_batch() -> BatchResult:
    """用模型构造一份真实形态批次（会议三元键 + 两轨 + 七段转写 + 四条事项）。"""

    meeting = Meeting(
        batch_id="2026-W46-院务会",
        meeting_id="MTG-046",
        meeting_date="2026-11-25",
        dept_code="YB-01",
        dept_name="院办",
        tracks=[
            Track(record_id="cam1", path="/inbox/cam1.wav", filename="主录音.wav", offset_sec=0.0),
            Track(record_id="cam2", path="/inbox/cam2.wav", filename="补录.wav", offset_sec=2.5),
        ],
        roster=[
            RosterEntry(role="设备科", participant="甲", seat="01"),
            RosterEntry(role="医务科", participant="乙", seat="02"),
            RosterEntry(role="护理部", participant="丙", seat="03"),
        ],
    )
    segments = [
        Segment(index=i, start_ms=i * 1000, end_ms=i * 1000 + 900, text=f"第{i}段发言", speaker="SPK1")
        for i in range(7)
    ]
    items = [
        Item(
            item_no="ITEM-001",
            item_text="设备科把 CT 机房通风系统检查一遍",
            owner_role="设备科",
            due_date="2026-12-01",
            evidence_text="设备科这边把通风系统检查一下",
            evidence_start_ms=13_000,
            evidence_end_ms=18_400,
            status=STATUS_CONFIRMED,
        ),
        Item(
            item_no="ITEM-002",
            item_text="医务科更新危急值报告回执流程",
            owner_role="医务科",
            due_date="2026-11-27",
            evidence_text="回执流程由医务科月底前更新",
            evidence_start_ms=30_000,
            evidence_end_ms=35_200,
            status=STATUS_PENDING_CONFIRM,
        ),
        Item(
            item_no="ITEM-003",
            item_text="护理部统计夜班人力缺口",
            owner_role="护理部",
            due_date="2026-11-29",
            evidence_text="夜班缺口让护理部先统计",
            evidence_start_ms=8_000,
            evidence_end_ms=12_600,
            status=STATUS_WRITTEN_BACK,
            needs_review=True,
        ),
        Item(
            item_no="ITEM-004",
            item_text="按制度补齐术前讨论记录",
            owner_role="设备科",
            due_date=None,
            evidence_text="术前讨论记录要补齐",
            evidence_start_ms=41_000,
            evidence_end_ms=44_100,
            status=STATUS_RECEIPTED,
        ),
    ]
    return BatchResult(batch_id=meeting.batch_id, meeting=meeting, segments=segments, items=items)


# ── 一、运行摘要接真实计数 ───────────────────────────────────────────


def test_summary_from_data_renders_real_counts():
    """运行摘要四个计数直接取真实批次事实，与 run-summary 数据源同源。"""

    batch = _real_batch()
    data = build_run_summary(
        batch.meeting,
        batch.segments,
        batch.items,
        error_codes=["llm_bad_status"],
        drift_rows=[],
        degraded=True,
        elapsed_ms=90_000,
    )
    summary = summary_from_data(data)
    assert summary.segment_count == len(batch.segments)
    assert summary.item_count == len(batch.items)
    assert summary.pending_count == sum(1 for item in batch.items if item.needs_review)
    assert summary.degraded_count == data.degraded_count

    console, buffer = _render_console()
    render_run_summary(console, summary)
    output = buffer.getvalue()
    assert "转写 7 段" in output
    assert "事项 4 条" in output
    assert "待判定 1 条" in output
    assert "降级 2 条" in output


def test_summary_from_batch_reads_meeting_facts():
    """从一批真实结果构造摘要：会议事实与计数逐项可读，缺事实留空不猜。"""

    batch = _real_batch()
    summary = summary_from_batch(batch)
    assert summary.batch_id == "2026-W46-院务会"
    assert summary.meeting_id == "MTG-046"
    assert summary.dept_name == "院办"
    assert summary.track_count == 2
    assert summary.item_count == 4
    assert summary.pending_count == 1

    no_meeting = BatchResult(batch_id="空批次", degraded=True, error_codes=["x"])
    empty = summary_from_batch(no_meeting)
    assert empty.meeting_id == ""
    assert empty.track_count == 0
    assert empty.degraded_count == 2


# ── 二、事项表行数与内部结构 ─────────────────────────────────────────


def test_items_table_rows_match_real_items():
    """每行每格都来自真实 Item，行数与内部结构一致。"""

    batch = _real_batch()
    table = build_items_table(batch.items)
    assert table.row_count == len(batch.items)
    assert table.row_count == 4
    for row, item in zip(table.rows, batch.items):
        assert row[0].text == item.item_text
        assert row[1].text == item.owner_role
        assert row[2].text == item.due_date or "待确认"
        assert row[0].width == table.columns[0].width
        assert len(row) == len(table.columns) == 7


def test_column_width_and_align_come_from_tokens():
    """列宽逐列等于令牌值，回听秒点是数值列走右对齐。"""

    table = build_items_table(_real_batch().items)
    widths = tokens.TERMINAL_COLUMNS["items"]
    keys = ("item-text", "owner-role", "due-date", "evidence-label", "evidence-text", "basis", "status")
    assert [column.width for column in table.columns] == [widths[key] for key in keys]
    assert sum(column.width for column in table.columns) == 100
    aligns = {column.name: column.align for column in table.columns}
    assert aligns["回听秒点"] == tokens.NUMERIC_ALIGN == "right"
    assert aligns["事项"] == tokens.TEXT_ALIGN == "left"
    assert table.columns[3].width == widths["evidence-label"]


def test_numeric_second_is_right_aligned_in_render():
    """渲染出的秒点列右对齐（固定列宽里右补空格），表头常驻。"""

    console, buffer = _render_console()
    table = build_items_table(_real_batch().items)
    render_items_table(console, table, state_style("default"), "default")
    output = buffer.getvalue()
    assert "回听秒点" in output  # 粘性表头
    assert "00:13" in output
    # 右对齐：秒点文本前有对齐空格（至少两列内边距）
    assert "  00:13" in output


# ── 三、筛选与排序 ───────────────────────────────────────────────────


def test_sort_by_due_date_puts_empty_last():
    """按期限排序后行序正确（无期限排末尾），不改动入参。"""

    items = _real_batch().items
    original = [item.item_no for item in items]
    ordered = filter_and_sort(items, sort_by="due_date")
    dated = [item.due_date for item in ordered if item.due_date]
    assert dated == sorted(dated)
    assert ordered[-1].due_date is None
    assert [item.item_no for item in items] == original  # 纯函数不改入参


def test_sort_by_status_follows_lifecycle_and_reverse():
    """按状态排序遵循业务状态机序位，降序反转。"""

    items = _real_batch().items
    ordered = filter_and_sort(items, sort_by="status")
    assert [item.status for item in ordered] == sorted(
        (item.status for item in items), key=lambda status: ALL_STATUSES.index(status)
    )
    reversed_items = filter_and_sort(items, sort_by="status", descending=True)
    assert [item.status for item in reversed_items] == list(reversed([item.status for item in ordered]))


def test_filter_by_status_owner_and_due():
    """状态 / 责任岗位 / 期限三列可筛可选，条件可叠加。"""

    items = _real_batch().items
    assert all(item.status == STATUS_CONFIRMED for item in filter_and_sort(items, status="已确认"))
    assert all(item.status == STATUS_CONFIRMED for item in filter_and_sort(items, status=STATUS_CONFIRMED))
    assert all(item.owner_role == "设备科" for item in filter_and_sort(items, owner_role="设备科"))
    assert all(
        item.due_date and item.due_date <= "2026-11-29"
        for item in filter_and_sort(items, due_before="2026-11-29")
    )
    assert all(
        item.due_date and item.due_date >= "2026-11-29"
        for item in filter_and_sort(items, due_after="2026-11-29")
    )
    both = filter_and_sort(items, owner_role="设备科", status="已确认")
    assert [item.item_no for item in both] == ["ITEM-001"]
    assert filter_and_sort(items) == items  # 无条件保持原序


def test_status_labels_cover_four_user_facing_states():
    """四个用户可见状态标签齐全，标签与状态码双向映射。"""

    for label in ("待确认", "已确认", "已写回", "已回执"):
        assert label in STATUS_LABELS.values()
        assert STATUS_CODES[label] in ALL_STATUSES
        assert STATUS_LABELS[STATUS_CODES[label]] == label


def test_bad_sort_field_and_status_raise_with_error_code():
    """筛错排序字段或状态给显式错误码，不静默返回。"""

    with pytest.raises(ValueError) as exc:
        filter_and_sort([], sort_by="不存在")
    assert ERR_UNKNOWN_SORT_FIELD in str(exc.value)
    with pytest.raises(ValueError) as exc:
        filter_and_sort([], status="不存在")
    assert ERR_UNKNOWN_STATUS in str(exc.value)


# ── 四、空态触发 ─────────────────────────────────────────────────────


def test_empty_table_triggers_empty_state_with_next_action():
    """无可核对数据时落到空态并给下一步动作，不留空白表。"""

    console, buffer = _render_console()
    render_items_table(console, build_items_table([]), state_style("default"), "default")
    output = buffer.getvalue()
    assert "本批没有待确认事项" in output
    assert "minutes_supervision batch" in output
