"""任务 49：会前查上次——本地台账未销号查询、与只读视图对账、一页简报。

四类断言：空台账 / 有未销号 / 台账与视图不一致 / 按科室过滤。
既有只读视图函数由 test_adapters_conformance.py 覆盖，这里不改动其签名。
"""

from __future__ import annotations

from pathlib import Path

from minutes_supervision.ledger.db import LedgerDB
from minutes_supervision.ledger.query import (
    format_pre_meeting_brief,
    query_open_items,
    reconcile_with_view,
)
from minutes_supervision.ledger.states import (
    STATUS_CONFIRMED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
)
from minutes_supervision.models import Item


def _item(no: str, text: str, owner: str, due: str, *, status: str = STATUS_PENDING_CONFIRM) -> Item:
    return Item(
        item_no=no,
        item_text=text,
        owner_role=owner,
        due_date=due,
        status=status,
    )


def _seed(db: LedgerDB) -> None:
    """四类事项：三个未销号 + 一个已销号。"""

    db.upsert_item(
        _item("I-001", "补齐急诊设备巡检记录", "设备科", "2026-11-20", status=STATUS_PENDING_CONFIRM),
        meeting_id="YW-2026-044", dept_code="YW", meeting_date="2026-11-12",
        status=STATUS_PENDING_CONFIRM,
    )
    db.upsert_item(
        _item("I-002", "术前讨论记录归档", "医务科", "2026-11-25", status=STATUS_CONFIRMED),
        meeting_id="YW-2026-044", dept_code="YW", meeting_date="2026-11-12",
        status=STATUS_CONFIRMED,
    )
    db.upsert_item(
        _item("I-003", "急诊排班表公示", "护理部", "2026-11-30", status=STATUS_WRITTEN_BACK),
        meeting_id="YW-2026-045", dept_code="HL", meeting_date="2026-11-19",
        status=STATUS_WRITTEN_BACK,
    )
    db.upsert_item(
        _item("I-004", "已销号历史事项", "设备科", "2026-10-01", status=STATUS_RECEIPTED),
        meeting_id="YW-2026-040", dept_code="YW", meeting_date="2026-10-09",
        status=STATUS_RECEIPTED,
    )
    db.set_receipt("I-004", "RC-2026-0401", idempotency_key="k-004")


def test_empty_ledger(tmp_path: Path) -> None:
    """空台账：未销号为零，简报可打印且无 NaN/异常。"""

    with LedgerDB(tmp_path / "empty.db") as db:
        assert query_open_items(db) == []
        brief = format_pre_meeting_brief(query_open_items(db))
    assert "未销号条数：0" in brief
    assert "无" in brief
    assert "—" in brief


def test_open_items_and_brief(tmp_path: Path) -> None:
    """有未销号：三条未销号带出事项与回执号，简报给出岗位分布与期限边界。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        _seed(db)
        open_items = query_open_items(db)
        assert [item.item_no for item in open_items] == ["I-001", "I-002", "I-003"]
        assert {item.status for item in open_items} == {
            STATUS_PENDING_CONFIRM, STATUS_CONFIRMED, STATUS_WRITTEN_BACK
        }
        assert all(hasattr(item, "receipt_no") for item in open_items)
        brief = format_pre_meeting_brief(open_items)
    assert "未销号条数：3" in brief
    assert "设备科：1 条" in brief
    assert "最早期限：2026-11-20" in brief
    assert "最晚期限：2026-11-30" in brief


def test_ledger_view_mismatch(tmp_path: Path) -> None:
    """台账与视图不一致：两边各自的条目单列，一致的只留编号。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        _seed(db)
        # I-002 经完整写回链落 receipted；台账里已有 I-002 / I-004 两个回执
        db.advance_state("I-002", "writeback_success")
        db.advance_state("I-002", "receipt")
        db.set_receipt("I-002", "RC-002")
        # 视图里有 I-004（一致）、I-009（视图独有）；台账里 I-002 无对应单据
        view_items = [
            _item("I-004", "已销号历史事项", "设备科", "2026-10-01", status=STATUS_RECEIPTED),
            _item("I-009", "视图侧新增单据", "医务科", "2026-12-01", status=STATUS_RECEIPTED),
        ]
        result = reconcile_with_view(db, view_items=view_items)

    assert [item.item_no for item in result.ledger_only] == ["I-002"]
    assert [item.item_no for item in result.view_only] == ["I-009"]
    assert result.matched == ("I-004",)
    assert result.ledger_only[0].receipt_no == "RC-002"


def test_filter_by_dept_and_other_dimensions(tmp_path: Path) -> None:
    """按科室过滤（含会议号 / 状态 / 时间范围）：只返回命中的未销号事项。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        _seed(db)
        by_dept = query_open_items(db, dept_code="HL")
        assert [item.item_no for item in by_dept] == ["I-003"]

        by_meeting = query_open_items(db, meeting_id="YW-2026-044")
        assert [item.item_no for item in by_meeting] == ["I-001", "I-002"]

        by_status = query_open_items(db, statuses=(STATUS_CONFIRMED,))
        assert [item.item_no for item in by_status] == ["I-002"]

        by_range = query_open_items(db, date_from="2026-11-22", date_to="2026-11-30")
        assert [item.item_no for item in by_range] == ["I-002", "I-003"]

        combined = query_open_items(db, dept_code="YW", statuses=(STATUS_PENDING_CONFIRM,))
        assert [item.item_no for item in combined] == ["I-001"]
