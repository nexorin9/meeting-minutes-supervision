"""任务 46：409 / 422 / 403 / 连接拒绝四条路径 + 单条失败不中断整批 + 重放。

批状态独立断言：任一失败都不得把整批标成全部成功。
"""

from __future__ import annotations

import socket
from pathlib import Path

import httpx
import pytest

from minutes_supervision.config import SupervisionConfig
from minutes_supervision.models import Item, Meeting, STATUS_CONFIRMED
from minutes_supervision.writeback.client import WB_FORBIDDEN, WB_UNREACHABLE, WB_VALIDATION
from minutes_supervision.writeback.idempotency import LedgerStub, key_for
from minutes_supervision.writeback.replay import (
    KIND_NEEDS_FIX,
    KIND_PERMISSION,
    KIND_UNREACHABLE,
    read_failed_items,
    replay_batch,
    replay_failed,
)
from tests.fakes.writeback_stack import writeback_stub


def _meeting() -> Meeting:
    return Meeting(
        batch_id="B-2026-12-01",
        meeting_id="YB-2026-018",
        meeting_date="2026-12-01",
        dept_code="YB",
    )


def _item(no: str, text: str) -> Item:
    return Item(
        item_no=no,
        item_text=text,
        owner_role="设备科主任",
        due_date="2026-12-07",
        evidence_text=text,
        evidence_start_ms=1000,
        evidence_end_ms=2000,
        status=STATUS_CONFIRMED,
        confirmed=True,
    )


def _items() -> list[Item]:
    return [
        _item("ITEM-1", "补齐设备巡检表"),
        _item("ITEM-2", "核对该院设备台账"),
        _item("ITEM-3", "上报季度设备清单"),
    ]


def _config(base_url: str) -> SupervisionConfig:
    return SupervisionConfig(base_url=base_url, token="tok-local", db_dsn=None, timeout=5.0)


def _http() -> httpx.Client:
    return httpx.Client(timeout=5.0)


def test_409_resolves_existing_receipt_as_idempotent_hit() -> None:
    """409 → 取既有回执号视为幂等命中，不记失败、不新建单据。"""

    items = _items()
    ledger = LedgerStub()
    with writeback_stub("409") as (base_url, handler):
        with _http() as http:
            outcome = replay_batch(
                items[:1], _meeting(), config=_config(base_url), client=http, ledger=ledger
            )
    assert outcome.idempotent_hits == ["ITEM-1"]
    assert outcome.failures == []
    assert outcome.all_success is True
    assert handler.requests[0]["headers"]["idempotency-key"] == key_for(items[0], _meeting())
    assert ledger.records() == {}


def test_422_records_field_errors_and_batch_is_not_all_success(tmp_path: Path) -> None:
    """422 → 字段级原因进待修清单；其余条继续写，批状态 partial。"""

    items = _items()
    path = tmp_path / "failed-items.tsv"
    responses = {"ITEM-1": (422, {"errors": [{"field": "due_date", "message": "期限格式不可解析"}]})}
    with writeback_stub(item_responses=responses) as (base_url, handler):
        with _http() as http:
            outcome = replay_batch(
                items[:2],
                _meeting(),
                config=_config(base_url),
                client=http,
                ledger=LedgerStub(),
                failed_path=path,
            )

    assert len(handler.requests) == 2  # 单条失败不中断整批
    assert outcome.receipts[0].item_no == "ITEM-2"
    assert outcome.failed == 1
    assert outcome.all_success is False
    assert outcome.status == "partial"
    failure = outcome.failures[0]
    assert failure.code == WB_VALIDATION and failure.kind == KIND_NEEDS_FIX
    assert any("due_date" in reason for reason in failure.field_errors)
    assert "due_date" in path.read_text(encoding="utf-8")
    assert read_failed_items(path)[0].idempotency_key == key_for(items[0], _meeting())


def test_403_terminates_batch_and_marks_permission(tmp_path: Path) -> None:
    """403 → 记权限问题并终止该批，后续条目不再投递。"""

    items = _items()
    responses = {"ITEM-1": (403, {"error": {"message": "forbidden"}})}
    with writeback_stub(item_responses=responses) as (base_url, handler):
        with _http() as http:
            outcome = replay_batch(
                items,
                _meeting(),
                config=_config(base_url),
                client=http,
                ledger=LedgerStub(),
                failed_path=tmp_path / "failed-items.tsv",
            )

    assert len(handler.requests) == 1
    assert outcome.terminated is True
    assert outcome.status == "terminated" and outcome.all_success is False
    assert outcome.failures[0].code == WB_FORBIDDEN
    assert outcome.failures[0].kind == KIND_PERMISSION


def test_connection_refused_is_unreachable_and_not_all_success(tmp_path: Path) -> None:
    """连接拒绝 → 记端点不可达，逐条失败且绝不整批标成功。"""

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    base_url = f"http://127.0.0.1:{closed_port}"
    items = _items()
    with _http() as http:
        outcome = replay_batch(
            items[:2],
            _meeting(),
            config=_config(base_url),
            client=http,
            ledger=LedgerStub(),
            failed_path=tmp_path / "failed-items.tsv",
        )
    assert outcome.failed == 2
    assert all(
        failure.code == WB_UNREACHABLE and failure.kind == KIND_UNREACHABLE
        for failure in outcome.failures
    )
    assert outcome.all_success is False
    assert outcome.status == "partial"


def test_replay_only_failed_items_reuses_key_without_second_doc(tmp_path: Path) -> None:
    """重放只投失败项，沿用原幂等键；409 命中既有回执不产生第二张单。"""

    meeting, items, ledger = _meeting(), _items(), LedgerStub()
    path = tmp_path / "failed-items.tsv"
    responses = {"ITEM-1": (422, {"errors": [{"field": "owner_role", "message": "岗位缺失"}]})}

    with writeback_stub(item_responses=responses) as (base_url, handler):
        with _http() as http:
            first = replay_batch(
                items[:2], meeting, config=_config(base_url), client=http, ledger=ledger, failed_path=path
            )
    assert first.receipts[0].item_no == "ITEM-2"
    assert [failure.item_no for failure in read_failed_items(path)] == ["ITEM-1"]
    assert len(ledger.records()) == 1

    original_key = key_for(items[0], meeting)
    with writeback_stub("409") as (base_url, handler):
        with _http() as http:
            second = replay_failed(
                items,
                meeting,
                config=_config(base_url),
                client=http,
                ledger=ledger,
                failed_path=path,
            )
    assert len(handler.requests) == 1
    assert handler.requests[0]["body"]["item_no"] == "ITEM-1"
    assert handler.requests[0]["headers"]["idempotency-key"] == original_key
    assert second.idempotent_hits == ["ITEM-1"] and second.receipts == []
    assert len(ledger.records()) == 1  # 未新建第二张单
    assert read_failed_items(path) == []  # 重放命中后清单清空
