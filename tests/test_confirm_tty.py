"""任务 51：TTY 逐条确认四条路径——确认 / 驳回 / 改期限 / 中断保留。

全部用注入的 ``action_provider`` 驱动，不读真实 stdin。
"""

from __future__ import annotations

from pathlib import Path

from minutes_supervision.confirm import confirm_one
from minutes_supervision.confirm.tty import (
    ConfirmSession,
    get_operator,
    parse_action,
    render_item,
    run_tty_confirm,
)
from minutes_supervision.ledger.audit import audits_for_item
from minutes_supervision.ledger.db import LedgerDB
from minutes_supervision.ledger.states import STATUS_CONFIRMED, STATUS_PENDING_CONFIRM
from minutes_supervision.models import Item


def _item(no: str = "I-001") -> Item:
    return Item(
        item_no=no,
        item_text="补齐急诊设备巡检记录",
        owner_role="设备科",
        owner_role_candidate="设备科",
        due_date="2026-11-20",
        evidence_text="设备科这边，下周五之前把巡检记录补齐。",
        evidence_start_ms=13800,
        evidence_end_ms=19600,
        basis_clause_ids=["core18-05-03"],
        status=STATUS_PENDING_CONFIRM,
        confirmed=False,
    )


def _setup(db: LedgerDB, *items: Item) -> None:
    for item in items:
        db.upsert_item(item, meeting_id="YW-2026-044", dept_code="YW", status=STATUS_PENDING_CONFIRM)


def test_render_and_parse() -> None:
    """逐条渲染六要素；终端简写映射到五个动作。"""

    text = render_item(_item())
    for fragment in ("事项", "责任岗位", "期限", "证据秒点", "原话", "依据条款号",
                     "13.800s", "19.600s", "core18-05-03"):
        assert fragment in text
    assert parse_action("y") == ("confirm", {})
    assert parse_action("驳回") == ("reject", {})
    assert parse_action("d 2026-12-01") == ("change_due", {"due_date": "2026-12-01"})
    assert parse_action("o 护理部") == ("change_owner", {"owner_role": "护理部"})
    assert parse_action("s") == ("skip", {})


def test_confirm(tmp_path: Path) -> None:
    """确认：纯函数置 confirmed/status；落库后状态与审计人/时间正确。"""

    original = _item()
    changed = confirm_one(original, "confirm", "院办秘书")
    assert changed.confirmed is True
    assert changed.status == STATUS_CONFIRMED
    assert original.confirmed is False  # 入参不被修改

    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, original)
        session = run_tty_confirm(
            [original],
            db=db,
            operator="院办秘书",
            action_provider=lambda item: ("confirm", {}),
        )
        assert [item.item_no for item in session.applied] == ["I-001"]
        assert db.get_status("I-001") == STATUS_CONFIRMED
        assert db.get_item("I-001").confirmed is True
        audit = audits_for_item(db, "I-001")[0]
    assert audit.operator == "院办秘书"
    assert audit.action == "confirm"
    assert audit.acted_at


def test_reject(tmp_path: Path) -> None:
    """驳回：状态回退 pending_confirm，原因进审计，随后不可直接写回。"""

    original = _item()
    changed = confirm_one(original, "reject", "院办秘书")
    assert changed.confirmed is False and changed.status == STATUS_PENDING_CONFIRM

    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, original)
        session = ConfirmSession().run(
            [original],
            db=db,
            operator="院办秘书",
            action_provider=lambda item: ("reject", {"reason": "期限不明确"}),
        )
        assert session.applied[0].status == STATUS_PENDING_CONFIRM
        assert db.get_status("I-001") == STATUS_PENDING_CONFIRM
        assert db.get_item("I-001").confirmed is False
        audit = audits_for_item(db, "I-001")[0]
    assert audit.action == "reject" and audit.reason == "期限不明确"


def test_change_due(tmp_path: Path) -> None:
    """改期限：只改 due_date，不推进状态、不算确认。"""

    original = _item()
    changed = confirm_one(original, "change_due", "院办秘书", due_date="2026-12-05")
    assert changed.due_date == "2026-12-05"
    assert changed.confirmed is False and changed.status == STATUS_PENDING_CONFIRM

    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, original)
        ConfirmSession().run(
            [original],
            db=db,
            operator="院办秘书",
            action_provider=lambda item: ("change_due", {"due_date": "2026-12-05"}),
        )
        assert db.get_item("I-001").due_date == "2026-12-05"
        assert db.get_status("I-001") == STATUS_PENDING_CONFIRM
        assert [a.action for a in audits_for_item(db, "I-001")] == ["change_due"]


def test_interrupt_keeps_confirmed_items(tmp_path: Path, monkeypatch) -> None:
    """Ctrl-C：中断时已确认条目保留，未处理条目保持未确认。"""

    monkeypatch.setenv("CONFIRM_OPERATOR", "院办秘书")
    first, second = _item("I-001"), _item("I-002")
    calls = 0

    def provider(item: Item) -> tuple[str, dict[str, object]]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return "confirm", {}
        raise KeyboardInterrupt

    with LedgerDB(tmp_path / "ledger.db") as db:
        _setup(db, first, second)
        session = run_tty_confirm([first, second], db=db, action_provider=provider)
        assert session.interrupted is True
        assert [item.item_no for item in session.applied] == ["I-001"]
        assert db.get_status("I-001") == STATUS_CONFIRMED
        assert db.get_status("I-002") == STATUS_PENDING_CONFIRM
        assert len(audits_for_item(db, "I-001")) == 1

    assert get_operator() == "院办秘书"
