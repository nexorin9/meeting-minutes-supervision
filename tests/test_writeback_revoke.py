"""任务 47：撤回成功 / 404 单据不存在 / 幂等命中不回滚三条断言。

撤回走 PATCH ``/api/v1/supervision/items/{item_id}``，体仅 ``status=revoked``
与 Bearer；审计行记谁 / 何时 / 原因，供 ledger 接手。
"""

from __future__ import annotations

import httpx
import pytest

from minutes_supervision.config import SupervisionConfig
from minutes_supervision.writeback.client import WB_NOT_FOUND, STATUS_REVOKED, WritebackError, revoke_item
from minutes_supervision.writeback.idempotency import LedgerStub
from tests.fakes.writeback_stack import writeback_stub


def _config(base_url: str) -> SupervisionConfig:
    return SupervisionConfig(base_url=base_url, token="tok-local", db_dsn=None, timeout=5.0)


def test_revoke_success_writes_audit_line() -> None:
    """撤回成功：PATCH 带 status=revoked + Bearer，审计行含谁/何时/原因。"""

    ledger = LedgerStub()
    with writeback_stub() as (base_url, handler):
        with httpx.Client(timeout=5.0) as http:
            result = revoke_item(
                "ID-ITEM-1",
                config=_config(base_url),
                client=http,
                idempotency_key="KEY-1",
                actor="院办主管",
                reason="重复督办",
                ledger=ledger,
            )

    assert result.receipt_no == "RC-ID-ITEM-1"
    assert result.idempotent_hit is False
    assert result.audit.status == STATUS_REVOKED
    assert result.audit.actor == "院办主管"
    assert result.audit.reason == "重复督办"
    assert result.audit.revoked_at

    sent = handler.requests[0]
    assert sent["method"] == "PATCH"
    assert sent["path"] == "/api/v1/supervision/items/ID-ITEM-1"
    assert sent["body"] == {"status": "revoked"}
    assert sent["headers"]["authorization"] == "Bearer tok-local"
    assert sent["headers"]["idempotency-key"] == "KEY-1"
    assert ledger.audits() == [result.audit.to_dict()]


def test_revoke_404_item_missing() -> None:
    """撤回 404：单据不存在即失败，不写回执也不记审计行。"""

    ledger = LedgerStub()
    with writeback_stub("revoke_404") as (base_url, _handler):
        with httpx.Client(timeout=5.0) as http:
            with pytest.raises(WritebackError) as excinfo:
                revoke_item("ID-MISSING", config=_config(base_url), client=http, ledger=ledger)
    assert excinfo.value.code == WB_NOT_FOUND
    assert excinfo.value.status_code == 404
    assert ledger.audits() == []
    assert ledger.records() == {}


def test_idempotent_hit_does_not_roll_back_or_create_second_doc() -> None:
    """幂等命中不回滚：本地命中与服务端 409 都只取既有回执，不重复 PATCH。"""

    ledger = LedgerStub()
    with writeback_stub() as (base_url, handler):
        with httpx.Client(timeout=5.0) as http:
            first = revoke_item(
                "ID-ITEM-1",
                config=_config(base_url),
                client=http,
                idempotency_key="KEY-1",
                actor="院办主管",
                reason="重复督办",
                ledger=ledger,
            )
            second = revoke_item(
                "ID-ITEM-1",
                config=_config(base_url),
                client=http,
                idempotency_key="KEY-1",
                actor="另一位主管",
                reason="重投不得回滚",
                ledger=ledger,
            )
    assert len(handler.requests) == 1  # 没有第二次 PATCH
    assert first.receipt_no == second.receipt_no
    assert second.idempotent_hit is True
    assert len(ledger.audits()) == 1  # 幂等命中不追加审计行
    assert len(ledger.records()) == 1  # 不新建第二张单

    fresh = LedgerStub()
    with writeback_stub("revoke_409") as (base_url, handler):
        with httpx.Client(timeout=5.0) as http:
            conflict = revoke_item(
                "ID-ITEM-1",
                config=_config(base_url),
                client=http,
                idempotency_key="KEY-2",
                ledger=fresh,
            )
    assert len(handler.requests) == 1
    assert conflict.idempotent_hit is True
    assert conflict.receipt_no == "RC-EXIST"
    assert fresh.records() == {}
