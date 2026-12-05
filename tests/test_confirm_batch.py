"""任务 52：``--confirm-file`` 批量确认——xlsx / csv 输入、含非法行、空文件。"""

from __future__ import annotations

from pathlib import Path

import csv

from openpyxl import Workbook

from minutes_supervision.confirm.batch import (
    BATCH_ACTION_INVALID,
    BATCH_DUE_DATE_INVALID,
    BATCH_ITEM_NOT_FOUND,
    REJECTED_FILE,
    process_confirm_file,
    read_confirm_file,
)
from minutes_supervision.ledger.audit import audits_for_item
from minutes_supervision.ledger.db import LedgerDB
from minutes_supervision.ledger.states import STATUS_CONFIRMED, STATUS_PENDING_CONFIRM
from minutes_supervision.models import Item

HEADERS = ["item_no", "action", "operator", "confirm_time", "due_date", "owner_role", "reason"]


def _items() -> list[Item]:
    return [
        Item(item_no="I-001", item_text="事项一", owner_role="设备科", due_date="2026-11-20", status=STATUS_PENDING_CONFIRM),
        Item(item_no="I-002", item_text="事项二", owner_role="医务科", due_date="2026-11-25", status=STATUS_PENDING_CONFIRM),
        Item(item_no="I-003", item_text="事项三", owner_role="护理部", due_date="2026-11-30", status=STATUS_PENDING_CONFIRM),
        Item(item_no="I-004", item_text="事项四", owner_role="设备科", due_date="2026-12-01", status=STATUS_PENDING_CONFIRM),
    ]


def _setup(db: LedgerDB, items: list[Item]) -> None:
    for item in items:
        db.upsert_item(item, meeting_id="YW-2026-044", dept_code="YW", status=STATUS_PENDING_CONFIRM)


def _write_csv(path: Path, rows: list[list[str]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADERS)
        writer.writerows(rows)
    return path


def _write_xlsx(path: Path, rows: list[list[str]]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(HEADERS)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    return path


def _valid_rows() -> list[list[str]]:
    return [
        ["I-001", "确认", "院办秘书", "2026-11-20T09:00:00+00:00", "", "", ""],
        ["I-002", "change_due", "院办秘书", "2026-11-20T09:05:00+00:00", "2026-12-10", "", ""],
        ["I-003", "改派", "院办秘书", "2026-11-20T09:10:00+00:00", "", "护理部", ""],
    ]


def test_csv_input(tmp_path: Path) -> None:
    """csv 输入：三行合法动作全部接受，状态/内容/审计按文件字段落库。"""

    items = _items()
    source = _write_csv(tmp_path / "confirm.csv", _valid_rows())
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, items)
        result = process_confirm_file(source, db=db, items=items, output_dir=tmp_path)

    assert result.counts == {"total": 3, "accepted": 3, "rejected": 0}
    with LedgerDB(tmp_path / "ledger.db") as db:
        assert db.get_status("I-001") == STATUS_CONFIRMED
        assert db.get_item("I-002").due_date == "2026-12-10"
        assert db.get_item("I-003").owner_role == "护理部"
        audits = audits_for_item(db, "I-001")
    assert audits[0].operator == "院办秘书"
    assert audits[0].acted_at == "2026-11-20T09:00:00+00:00"


def test_xlsx_input(tmp_path: Path) -> None:
    """xlsx 输入：与 csv 同样的映射与落库语义。"""

    items = _items()
    source = _write_xlsx(tmp_path / "confirm.xlsx", _valid_rows())
    assert len(read_confirm_file(source)) == 3

    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, items)
        result = process_confirm_file(source, db=db, items=items, output_dir=tmp_path)

    assert result.counts["accepted"] == 3
    with LedgerDB(tmp_path / "ledger.db") as db:
        assert db.get_status("I-001") == STATUS_CONFIRMED
        assert db.get_item("I-002").due_date == "2026-12-10"
        assert [a.action for a in audits_for_item(db, "I-003")] == ["change_owner"]


def test_invalid_rows_are_reported(tmp_path: Path) -> None:
    """含非法行：三类错误各进 rejected TSV 并计数，合法行不受影响。"""

    items = _items()
    rows = _valid_rows()[:1] + [
        ["I-999", "确认", "院办秘书", "2026-11-20T09:20:00+00:00", "", "", ""],
        ["I-002", "乱动作", "院办秘书", "2026-11-20T09:25:00+00:00", "", "", ""],
        ["I-003", "change_due", "院办秘书", "2026-11-20T09:30:00+00:00", "11/30/2026", "", ""],
    ]
    source = _write_csv(tmp_path / "confirm.csv", rows)
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, items)
        result = process_confirm_file(source, db=db, items=items, output_dir=tmp_path)

    assert result.counts == {"total": 4, "accepted": 1, "rejected": 3}
    assert [row.code for row in result.rejected] == [
        BATCH_ITEM_NOT_FOUND, BATCH_ACTION_INVALID, BATCH_DUE_DATE_INVALID
    ]
    assert result.rejected_path == tmp_path / REJECTED_FILE
    lines = result.rejected_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == ["line_no", "item_no", "action", "code", "detail"]
    assert len(lines) == 4
    with LedgerDB(tmp_path / "ledger.db") as db:
        assert db.get_status("I-001") == STATUS_CONFIRMED
        assert db.get_status("I-003") == STATUS_PENDING_CONFIRM
        assert db.get_item("I-002").due_date == "2026-11-25"  # 非法行未改动


def test_empty_file(tmp_path: Path) -> None:
    """空文件：零接受零拒绝，仍生成只含表头的 rejected 清单。"""

    items = _items()
    source = _write_csv(tmp_path / "empty.csv", [])
    assert read_confirm_file(source) == []
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, items)
        result = process_confirm_file(source, db=db, items=items, output_dir=tmp_path)

    assert result.counts == {"total": 0, "accepted": 0, "rejected": 0}
    assert result.rejected == []
    assert result.rejected_path.read_text(encoding="utf-8").strip().split("\t") == [
        "line_no", "item_no", "action", "code", "detail"
    ]
    with LedgerDB(tmp_path / "ledger.db") as db:
        assert db.get_status("I-001") == STATUS_PENDING_CONFIRM
