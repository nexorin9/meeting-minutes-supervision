"""失败语义四条路径：一次修复成功 / 修复后仍失败 / 端点不可达 / 超时。

降级验收以「业务状态未被推进」为准绳：仅用 :mod:`models` 的状态常量断言，
不依赖台账模块。
"""

from __future__ import annotations

import pytest

from minutes_supervision.config import LlmConfig
from minutes_supervision.extract.items import extract_candidates
from minutes_supervision.llm import audit, gateway
from minutes_supervision.llm.gateway import LlmError
from minutes_supervision.models import (
    STATUS_CONFIRMED,
    STATUS_DEGRADED,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
)
from tests.fakes.llm_server import (
    MODE_REPAIR_THEN_OK,
    MODE_SCHEMA_INVALID,
    MODE_TIMEOUT,
    llm_server,
)

ADVANCED_STATUSES = (STATUS_CONFIRMED, STATUS_WRITTEN_BACK, STATUS_RECEIPTED)


def test_one_repair_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """一次修复成功：校验失败回传附加指令，第二次返回合法结构化结果。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    audit.clear_logs()
    with llm_server(MODE_REPAIR_THEN_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        candidates = extract_candidates(config, "设备科下周五之前把巡检记录补齐。")

    assert state.calls == 2
    assert len(candidates) == 4
    assert "结构化契约校验失败" in str(state.requests[1]["messages"][1]["content"])
    logs = audit.call_logs()
    assert len(logs) == 2
    assert logs[1].is_repair_retry is True
    assert logs[1].is_degraded is False


def test_repair_still_fails_marks_needs_review_and_does_not_advance() -> None:
    """修复后仍失败：逐条记原因、标 needs_review，批状态 degraded 不推进。"""

    audit.clear_logs()
    with llm_server(MODE_SCHEMA_INVALID) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        with pytest.raises(LlmError) as caught:
            extract_candidates(config, "设备科下周五之前把巡检记录补齐。")

    assert state.calls == 2
    assert caught.value.code == "llm_repair_failed"
    marker = caught.value.marker
    assert marker.status == STATUS_DEGRADED
    assert marker.status not in ADVANCED_STATUSES
    assert marker.needs_review is True
    assert marker.item_reasons, "逐条失败原因不得为空"
    assert audit.call_logs()[-1].is_degraded is True


def test_unreachable_endpoint_degrades_without_advancing() -> None:
    """端点不可达：显式不可用结果 + 「仅转写+SRT+待人工整理」降级标记。"""

    config = LlmConfig("http://127.0.0.1:1", "local-fixture", "meeting-items", 0.2)
    with pytest.raises(LlmError) as caught:
        extract_candidates(config, "会议正文")

    assert caught.value.code == "llm_unreachable"
    marker = caught.value.marker
    assert marker.status == STATUS_DEGRADED
    assert marker.status not in ADVANCED_STATUSES
    assert marker.mode == "transcript_srt_manual_only"
    assert marker.needs_review is True


def test_timeout_degrades_without_advancing(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时：退避重试耗尽后抛 llm_timeout，状态保持 degraded。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_TIMEOUT, timeout_sec=0.05) as (base_url, state):
        config = LlmConfig(
            base_url, "local-fixture", "meeting-items", 0.01, max_retries=2
        )
        with pytest.raises(LlmError) as caught:
            extract_candidates(config, "会议正文")

    assert caught.value.code == "llm_timeout"
    assert state.calls == 3
    assert caught.value.marker.status == STATUS_DEGRADED
    assert caught.value.marker.status not in ADVANCED_STATUSES
