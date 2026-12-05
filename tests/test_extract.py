"""事项抽取四条路径：完整三元组 / 省略主语句 / 无期限表态句 / 低置信拒判。"""

from __future__ import annotations

from typing import Any

import pytest

from minutes_supervision.config import LlmConfig
from minutes_supervision.extract.items import (
    PROMPT_VERSION,
    build_items,
    extract_candidates,
    prompt_hash,
)
from minutes_supervision.llm import audit
from minutes_supervision.models import (
    ISSUE_MISSING_DUE,
    ISSUE_NEEDS_REVIEW,
    STATUS_PENDING_CONFIRM,
    Meeting,
    Segment,
)
from tests.fakes.llm_server import MODE_CUSTOM, llm_server

SOURCE = "设备科下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。"


def make_item(**overrides: Any) -> dict[str, Any]:
    """构造一条满足结构化契约的候选，测试只覆盖差异字段。"""

    item: dict[str, Any] = {
        "item_text": "补齐全院急诊设备巡检记录",
        "owner_role_candidate": "设备科",
        "due_date_raw": "下周五之前",
        "evidence_quote": "设备科下周五之前把全院急诊设备的巡检记录补齐",
        "evidence_char_range": [0, 22],
        "confidence": 0.93,
        "needs_review": False,
    }
    item.update(overrides)
    return item


def run_extract(item: dict[str, Any]) -> list[Any]:
    """用协议替身返回给定条目，跑一遍 extract_candidates。"""

    with llm_server(MODE_CUSTOM, payload={"items": [item]}) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        candidates = extract_candidates(config, SOURCE)
    assert state.calls == 1
    return candidates


def built_items(item: dict[str, Any]) -> list[Any]:
    """把候选过规则层，得到内部事项。"""

    candidates = run_extract(item)
    meeting = Meeting(
        batch_id="B1", meeting_id="M1", meeting_date="2026-11-12", dept_code="YW"
    )
    segments = [Segment(index=0, start_ms=0, end_ms=5000, text=SOURCE, speaker="SPK1")]
    return build_items(candidates, segments, meeting)


def test_complete_triple_is_accepted() -> None:
    """完整三元组：岗位 / 事项 / 期限原话齐备，进写回候选并落审计版本。"""

    audit.clear_logs()
    candidates = run_extract(make_item())
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.owner_role_candidate == "设备科"
    assert candidate.due_date_raw == "下周五之前"
    assert candidate.item_text == "补齐全院急诊设备巡检记录"
    assert candidate.needs_review is False
    assert candidate.writeback_candidate is True

    log = audit.call_logs()[-1]
    assert log.prompt_version == PROMPT_VERSION
    assert log.prompt_hash == prompt_hash()

    item = built_items(make_item())[0]
    assert item.owner_role == "设备科"
    assert item.due_date_raw == "下周五之前"
    assert item.confirmed is False


def test_subject_ellipsis_without_owner_is_rejected() -> None:
    """省略主语句：岗位候选留空，不补写岗位，转人工复核。"""

    candidates = run_extract(
        make_item(
            item_text="下周一之前把设备巡检记录补齐",
            owner_role_candidate="",
            due_date_raw="下周一之前",
        )
    )
    candidate = candidates[0]
    assert candidate.owner_role_candidate == ""
    assert candidate.needs_review is True
    assert candidate.writeback_candidate is False
    assert "缺少关键字段 owner_role_candidate" in candidate.review_reasons


def test_statement_without_deadline_is_rejected() -> None:
    """无期限表态句：期限原话留空，保留 needs_review 且不进写回候选。"""

    items = built_items(make_item(due_date_raw=""))
    item = items[0]
    assert item.due_date_raw == ""
    assert item.needs_review is True
    assert ISSUE_MISSING_DUE in item.issues
    assert ISSUE_NEEDS_REVIEW in item.issues
    assert item.status == STATUS_PENDING_CONFIRM
    assert item.confirmed is False


def test_low_confidence_is_rejected() -> None:
    """低置信拒判：低于阈值转人工，状态不推进、不写回。"""

    candidates = run_extract(make_item(confidence=0.42))
    candidate = candidates[0]
    assert candidate.confidence == pytest.approx(0.42)
    assert candidate.needs_review is True
    assert candidate.writeback_candidate is False
    assert any("置信度" in reason for reason in candidate.review_reasons)

    item = built_items(make_item(confidence=0.42))[0]
    assert item.needs_review is True
    assert ISSUE_NEEDS_REVIEW in item.issues
    assert item.status == STATUS_PENDING_CONFIRM
    assert item.confirmed is False
