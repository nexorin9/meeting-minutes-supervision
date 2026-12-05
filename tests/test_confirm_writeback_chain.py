"""任务 53：确认 → 写回 → 回执三步状态序列，驳回后无法写回。"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from minutes_supervision.confirm import apply_confirmation
from minutes_supervision.config import SupervisionConfig
from minutes_supervision.ledger.audit import audits_for_item, record_writeback
from minutes_supervision.ledger.db import LedgerDB
from minutes_supervision.ledger.states import (
    STATUS_CONFIRMED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
    STATE_ACTION_NOT_ALLOWED,
    StateTransitionError,
)
from minutes_supervision.models import Item, Meeting, Receipt
from minutes_supervision.writeback.client import WB_UNCONFIRMED, WritebackError, writeback_one

MEETING = Meeting(
    batch_id="2026-W45-院务会",
    meeting_id="YW-2026-044",
    meeting_date="2026-11-12",
    dept_code="YW",
)


def _item(no: str = "I-001") -> Item:
    return Item(
        item_no=no,
        item_text="补齐急诊设备巡检记录",
        owner_role="设备科",
        due_date="2026-11-20",
        evidence_text="设备科这边，下周五之前补齐。",
        evidence_start_ms=13800,
        evidence_end_ms=19600,
        status=STATUS_PENDING_CONFIRM,
        confirmed=False,
    )


def _setup(db: LedgerDB, item: Item) -> None:
    db.upsert_item(item, meeting_id=MEETING.meeting_id, dept_code=MEETING.dept_code,
                   status=STATUS_PENDING_CONFIRM)


def test_confirm_writeback_receipt_status_sequence(tmp_path: Path) -> None:
    """确认 → 写回 → 回执三步状态序列正确，回执号进台账与审计。"""

    item = _item()
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, item)

        confirmed = apply_confirmation(
            db, item, "confirm", "院办秘书", meeting_id=MEETING.meeting_id,
            acted_at="2026-11-20T09:30:00+00:00",
        )
        assert confirmed.confirmed is True and confirmed.status == STATUS_CONFIRMED
        assert db.get_status("I-001") == STATUS_CONFIRMED
        # 确认后写回体可构造
        writeback_body = db.get_item("I-001")
        assert writeback_body is not None and writeback_body.confirmed is True

        assert db.advance_state("I-001", "writeback_success", operator="系统") == STATUS_WRITTEN_BACK
        receipt = Receipt(item_no="I-001", receipt_no="RC-2026-0441", item_id="ITEM-9",
                          idempotency_key="k-001", written_at="2026-11-21T10:00:00+00:00")
        db.set_receipt("I-001", receipt.receipt_no, idempotency_key=receipt.idempotency_key)
        record_writeback(db, writeback_body, receipt, operator="系统")
        assert db.advance_state("I-001", "receipt", operator="系统") == STATUS_RECEIPTED

        sequence = [(r.from_status, r.to_status, r.action) for r in db.transitions_for("I-001")]
        assert sequence == [
            (STATUS_PENDING_CONFIRM, STATUS_CONFIRMED, "confirm"),
            (STATUS_CONFIRMED, STATUS_WRITTEN_BACK, "writeback_success"),
            (STATUS_WRITTEN_BACK, STATUS_RECEIPTED, "receipt"),
        ]
        assert db.get_item("I-001").status == STATUS_RECEIPTED
        actions = [audit.action for audit in audits_for_item(db, "I-001")]
        assert actions == ["confirm", "writeback"]


def test_reject_blocks_writeback(tmp_path: Path) -> None:
    """驳回后事项回退 pending_confirm，写回入口与状态机双重拒绝。"""

    item = _item()
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, item)
        rejected = apply_confirmation(
            db, item, "reject", "院办秘书", meeting_id=MEETING.meeting_id,
            reason="责任岗位需复核",
        )
        assert rejected.confirmed is False and rejected.status == STATUS_PENDING_CONFIRM
        assert db.get_status("I-001") == STATUS_PENDING_CONFIRM

        stored = db.get_item("I-001")
        with pytest.raises(WritebackError) as excinfo:
            writeback_one(stored, MEETING, config=SupervisionConfig(
                base_url="http://supervision.local", token="t", db_dsn=None,
            ))
        assert excinfo.value.code == WB_UNCONFIRMED

        with pytest.raises(StateTransitionError) as transition_exc:
            db.advance_state("I-001", "writeback_success", operator="系统")
        assert transition_exc.value.code == STATE_ACTION_NOT_ALLOWED
        assert db.get_status("I-001") == STATUS_PENDING_CONFIRM
        assert [r.action for r in db.transitions_for("I-001")] == ["reject"]


def test_writeback_via_mock_endpoint_keeps_receipt(tmp_path: Path) -> None:
    """确认后经协议替身写回，拿到回执号并落台账（幂等键一致）。"""

    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"receipt_no": "RC-MOCK-001", "item_id": "ITEM-1"})

    item = _item()
    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, item)
        apply_confirmation(db, item, "confirm", "院办秘书", meeting_id=MEETING.meeting_id)
        stored = db.get_item("I-001")
        config = SupervisionConfig(base_url="http://supervision.local", token="t", db_dsn=None)
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            receipt = writeback_one(stored, MEETING, client=client, config=config)
        assert receipt.receipt_no == "RC-MOCK-001"
        assert len(sent) == 1
        assert sent[0].headers.get("Idempotency-Key") == receipt.idempotency_key
        db.set_receipt("I-001", receipt.receipt_no, idempotency_key=receipt.idempotency_key)
        assert db.advance_state("I-001", "writeback_success") == STATUS_WRITTEN_BACK
        assert db.advance_state("I-001", "receipt") == STATUS_RECEIPTED
