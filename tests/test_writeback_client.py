"""任务 45：写回客户端四条契约断言。

请求头 / 请求体逐字段（含无签字字段负向断言）、回执解析、缺回执判失败、
未确认拒绝。协议替身只在 tests/fakes/writeback_stack.py 中出现。
"""

from __future__ import annotations

import httpx
import pytest

from minutes_supervision.config import SupervisionConfig
from minutes_supervision.models import Item, Meeting, Receipt, STATUS_CONFIRMED
from minutes_supervision.writeback.client import (
    WB_BAD_RESPONSE,
    WB_MISSING_RECEIPT,
    WB_UNCONFIRMED,
    WRITEBACK_FIELDS,
    WritebackError,
    build_writeback_body,
    parse_receipt,
    writeback_one,
)
from minutes_supervision.writeback.idempotency import key_for
from tests.fakes.writeback_stack import writeback_stub


def _meeting() -> Meeting:
    return Meeting(
        batch_id="B-2026-12-01",
        meeting_id="YB-2026-018",
        meeting_date="2026-12-01",
        dept_code="YB",
    )


def _item(confirmed: bool = True) -> Item:
    return Item(
        item_no="ITEM-1",
        item_text="下周一前补齐设备巡检表",
        owner_role="设备科主任",
        due_date="2026-12-07",
        evidence_text="下周一之前把巡检表补齐",
        evidence_start_ms=1200,
        evidence_end_ms=4600,
        speaker_label="SPK3",
        basis_clause_ids=["core-5-3", "core-5-8"],
        status=STATUS_CONFIRMED,
        confirmed=confirmed,
    )


def _config(base_url: str) -> SupervisionConfig:
    return SupervisionConfig(base_url=base_url, token="tok-local", db_dsn=None, timeout=5.0)


def test_headers_and_body_field_by_field() -> None:
    """请求头 Bearer + Idempotency-Key、请求体 13 字段逐字段对齐，无签字字段。"""

    meeting, item = _meeting(), _item()
    with writeback_stub() as (base_url, handler):
        with httpx.Client(timeout=5.0) as http:
            writeback_one(item, meeting, config=_config(base_url), client=http)

        assert len(handler.requests) == 1
        sent = handler.requests[0]
        assert sent["method"] == "POST"
        assert sent["path"] == "/api/v1/supervision/items"
        assert sent["headers"]["authorization"] == "Bearer tok-local"
        assert sent["headers"]["idempotency-key"] == key_for(item, meeting)
        assert "application/json" in sent["headers"]["content-type"]

        expected = {
            "meeting_id": "YB-2026-018",
            "meeting_date": "2026-12-01",
            "dept_code": "YB",
            "item_no": "ITEM-1",
            "item_text": "下周一前补齐设备巡检表",
            "owner_role": "设备科主任",
            "due_date": "2026-12-07",
            "evidence_start_ms": 1200,
            "evidence_end_ms": 4600,
            "evidence_text": "下周一之前把巡检表补齐",
            "speaker_label": "SPK3",
            "basis_clause_ids": ["core-5-3", "core-5-8"],
            "status": "confirmed",
        }
        assert sent["body"] == expected
        assert list(sent["body"]) == list(WRITEBACK_FIELDS)
        assert build_writeback_body(item, meeting) == expected
        # 负向断言：任何签字 / 代签 / 电子签名字段都不得出现
        forbidden = ("sign", "signed", "signature", "签字", "代签", "签名", "电子签")
        assert not any(
            token in key.lower() or token in key for key in sent["body"] for token in forbidden
        )


def test_receipt_parsing_extracts_receipt_no_and_item_id() -> None:
    """回执解析：提取 receipt_no 与 item_id，缺项不冒充成功。"""

    direct = parse_receipt(
        {"receipt_no": "RC-X", "item_id": "ID-X"}, item_no="ITEM-1", idempotency_key="k"
    )
    assert isinstance(direct, Receipt)
    assert (direct.receipt_no, direct.item_id, direct.item_no, direct.idempotency_key) == (
        "RC-X", "ID-X", "ITEM-1", "k"
    )

    meeting, item = _meeting(), _item()
    with writeback_stub() as (base_url, _handler):
        with httpx.Client(timeout=5.0) as http:
            receipt = writeback_one(item, meeting, config=_config(base_url), client=http)
    assert receipt.receipt_no == "RC-ITEM-1"
    assert receipt.item_id == "ID-ITEM-1"
    assert receipt.idempotency_key == key_for(item, meeting)


@pytest.mark.parametrize("scenario", ["missing_receipt", "bad_json"])
def test_missing_receipt_is_failure(scenario: str) -> None:
    """缺回执号（含非法 JSON）即失败，不把无回执当成功。"""

    meeting, item = _meeting(), _item()
    expected_code = WB_MISSING_RECEIPT if scenario == "missing_receipt" else WB_BAD_RESPONSE
    with writeback_stub(scenario) as (base_url, _handler):
        with httpx.Client(timeout=5.0) as http:
            with pytest.raises(WritebackError) as excinfo:
                writeback_one(item, meeting, config=_config(base_url), client=http)
    assert excinfo.value.code == expected_code

    with pytest.raises(WritebackError) as direct:
        parse_receipt({"item_id": "ID-1"})
    assert direct.value.code == WB_MISSING_RECEIPT


def test_unconfirmed_item_is_rejected_before_any_request() -> None:
    """未确认拒绝：confirmed=false 连请求体都不拼装，不发网络请求。"""

    meeting, item = _meeting(), _item(confirmed=False)
    with pytest.raises(WritebackError) as excinfo:
        build_writeback_body(item, meeting)
    assert excinfo.value.code == WB_UNCONFIRMED

    with writeback_stub() as (base_url, handler):
        with httpx.Client(timeout=5.0) as http:
            with pytest.raises(WritebackError):
                writeback_one(item, meeting, config=_config(base_url), client=http)
        assert handler.requests == []
