"""任务 48：7 态状态机 + 2 旁支态、非法跃迁拒绝、幂等迁移。

逐条覆盖迁移表中的每一条合法迁移；四条非法跃迁必须抛带显式错误码的
:class:`StateTransitionError`；同一动作重复执行不报错且不改写状态。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from minutes_supervision.ledger import states
from minutes_supervision.ledger.db import LedgerDB, apply_migrations
from minutes_supervision.ledger.states import (
    LEDGER_STATUSES,
    STATE_ACTION_NOT_ALLOWED,
    STATE_ILLEGAL_TRANSITION,
    STATUS_CONFIRMED,
    STATUS_DRAFT,
    STATUS_EXTRACTED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_TRANSCRIBED,
    STATUS_WRITTEN_BACK,
    StateTransitionError,
    Transition,
)
from minutes_supervision.models import Item

ITEM_NO = "I-001"


def _item() -> Item:
    return Item(item_no=ITEM_NO, item_text="补齐急诊设备巡检记录", owner_role="设备科", due_date="2026-11-20")


# --- 全部合法迁移逐条断言 -------------------------------------------------

@pytest.mark.parametrize(
    "transition",
    [t for t in states.TRANSITION_TABLE if t.source != t.target],
    ids=lambda t: f"{t.source}--{t.action}-->{t.target}",
)
def test_every_legal_transition(transition: Transition, tmp_path: Path) -> None:
    """迁移表里的每一条合法迁移都能由对应动作推进并留下迁移行。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), meeting_id="YW-2026-044", dept_code="YW", status=transition.source)
        assert db.get_status(ITEM_NO) == transition.source

        assert db.advance_state(ITEM_NO, transition.action, operator="测试员") == transition.target
        assert db.get_status(ITEM_NO) == transition.target

        records = db.transitions_for(ITEM_NO)
        assert len(records) == 1
        assert (records[0].from_status, records[0].to_status, records[0].action) == (
            transition.source,
            transition.target,
            transition.action,
        )
        assert records[0].operator == "测试员"


def test_transition_table_covers_nine_states() -> None:
    """7 主态 + 2 旁支态齐全，且表内自检通过。"""

    assert len(LEDGER_STATUSES) == 9
    assert set(("draft", "transcribed", "extracted", "pending_confirm", "confirmed",
                "written_back", "receipted", "degraded", "failed")) == set(LEDGER_STATUSES)
    states.validate_transition_table()
    assert states.can_transition(STATUS_DRAFT, STATUS_TRANSCRIBED)
    assert not states.can_transition(STATUS_DRAFT, STATUS_RECEIPTED)


# --- 四条非法迁移拒绝断言 -------------------------------------------------

@pytest.mark.parametrize(
    ("source", "target"),
    [
        (STATUS_DRAFT, STATUS_RECEIPTED),          # 跳过整条主链
        (STATUS_DRAFT, STATUS_CONFIRMED),          # 未经转写/抽取/确认闸门
        (STATUS_PENDING_CONFIRM, STATUS_WRITTEN_BACK),  # 绕过 confirm
        (STATUS_RECEIPTED, STATUS_PENDING_CONFIRM),     # 终态回退
    ],
)
def test_illegal_transitions_rejected(source: str, target: str) -> None:
    """非法跃迁抛明确错误码，错误信息可核对源与目标。"""

    with pytest.raises(StateTransitionError) as excinfo:
        states.assert_transition(source, target)
    assert excinfo.value.code == STATE_ILLEGAL_TRANSITION
    assert source in str(excinfo.value) and target in str(excinfo.value)


def test_actions_cannot_bypass_confirm_or_writeback() -> None:
    """只有确认动作能进 confirmed，只有写回成功动作能进 written_back/receipted。"""

    assert states.target_for_action(STATUS_PENDING_CONFIRM, "confirm") == STATUS_CONFIRMED
    assert states.target_for_action(STATUS_CONFIRMED, "writeback_success") == STATUS_WRITTEN_BACK
    assert states.target_for_action(STATUS_WRITTEN_BACK, "receipt") == STATUS_RECEIPTED
    for source, action in (
        (STATUS_PENDING_CONFIRM, "writeback_success"),
        (STATUS_DRAFT, "confirm"),
        (STATUS_CONFIRMED, "receipt"),
    ):
        with pytest.raises(StateTransitionError) as excinfo:
            states.target_for_action(source, action)
        assert excinfo.value.code == STATE_ACTION_NOT_ALLOWED


# --- 幂等断言 -------------------------------------------------------------

def test_repeated_transition_is_idempotent(tmp_path: Path) -> None:
    """同一动作重复执行不报错，状态不倒退也不重写。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), status=STATUS_DRAFT)
        assert db.advance_state(ITEM_NO, "transcribe") == STATUS_TRANSCRIBED
        assert db.advance_state(ITEM_NO, "transcribe") == STATUS_TRANSCRIBED
        assert db.get_status(ITEM_NO) == STATUS_TRANSCRIBED
        assert [r.to_status for r in db.transitions_for(ITEM_NO)] == [
            STATUS_TRANSCRIBED,
            STATUS_TRANSCRIBED,
        ]


def test_migrations_are_idempotent(tmp_path: Path) -> None:
    """重复执行迁移不报错、不重建表、不丢数据。"""

    connection = sqlite3.connect(str(tmp_path / "migration.db"))
    assert apply_migrations(connection) == 1
    assert apply_migrations(connection) == 1
    db = LedgerDB(tmp_path / "migration.db")
    assert db.schema_version() == 1
    try:
        db.upsert_item(_item(), status=STATUS_DRAFT)
        assert apply_migrations(connection) == 1
        assert db.get_status(ITEM_NO) == STATUS_DRAFT
    finally:
        db.close()
        connection.close()


def test_db_path_from_config_can_be_injected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """默认路径取 config.ledger_db_path()，注入 path 时优先用注入值。"""

    configured = tmp_path / "configured.db"
    monkeypatch.setenv("LEDGER_DB_PATH", str(configured))
    with LedgerDB() as db:
        assert db.path == configured
        _ = db.connection
    assert configured.exists()

    injected = tmp_path / "injected.db"
    with LedgerDB(injected) as db:
        assert db.path == injected
        _ = db.connection
    assert injected.exists()


def test_confirm_then_reject_keeps_pending_status(tmp_path: Path) -> None:
    """驳回自环原地记因，不改变状态；之后仍可确认。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), status=STATUS_PENDING_CONFIRM)
        assert db.advance_state(ITEM_NO, "reject", operator="秘书", reason="期限不明确") == STATUS_PENDING_CONFIRM
        assert db.get_status(ITEM_NO) == STATUS_PENDING_CONFIRM
        assert db.transitions_for(ITEM_NO)[0].reason == "期限不明确"
        assert db.advance_state(ITEM_NO, "confirm", operator="秘书") == STATUS_CONFIRMED
