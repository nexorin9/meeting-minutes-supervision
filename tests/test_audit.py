"""审计三条断言：正常落一条 / 降级标记 / 请求正文不入库。"""

from __future__ import annotations

import hashlib
import json

import pytest

from minutes_supervision.config import LlmConfig
from minutes_supervision.llm import audit, gateway
from minutes_supervision.llm.gateway import LlmError, build_request, complete_json
from minutes_supervision.llm.schema import ITEMS_SCHEMA
from tests.fakes.llm_server import MODE_OK, MODE_SERVER_ERROR, llm_server


def test_normal_call_logs_one_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """正常调用：落一条审计记录，钩子收到同一条，关键字段齐全。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    audit.clear_logs()
    audit.clear_hooks()
    received: list[audit.CallLog] = []
    audit.register_hook(received.append)

    with llm_server(MODE_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    logs = audit.call_logs()
    assert state.calls == 1
    assert len(logs) == 1
    assert received == logs
    log = logs[0]
    assert log.base_url == base_url
    assert log.model == "meeting-items"
    assert len(log.request_sha256) == 64
    assert len(log.response_sha256) == 64
    assert log.duration_ms >= 0
    assert log.retries == 0
    assert log.is_degraded is False
    assert log.is_repair_retry is False


def test_degraded_call_is_marked(monkeypatch: pytest.MonkeyPatch) -> None:
    """降级调用：审计记录标 is_degraded，并记下退避重试次数与错误码。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    audit.clear_logs()
    audit.clear_hooks()
    with llm_server(MODE_SERVER_ERROR) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0, max_retries=2)
        with pytest.raises(LlmError):
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    log = audit.call_logs()[-1]
    assert state.calls == 3
    assert log.is_degraded is True
    assert log.retries == 2
    assert log.error_code == "llm_bad_status"
    assert log.response_sha256 == ""


def test_request_body_never_stored_in_log() -> None:
    """敏感信息保护：审计表只有哈希与长度，找不到请求正文与会议原文。"""

    audit.clear_logs()
    audit.clear_hooks()
    secret = "机密原文-ONLY-IN-REQUEST-9f3a"
    with llm_server(MODE_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        complete_json(config, "系统提示", secret, ITEMS_SCHEMA)

    log = audit.call_logs()[-1]
    stored = json.dumps([item.to_dict() for item in audit.call_logs()], ensure_ascii=False)
    assert secret not in stored
    assert "系统提示" not in stored

    _, body = build_request(config, "系统提示", secret, ITEMS_SCHEMA)
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    assert log.request_bytes == len(raw)
    assert log.request_sha256 == hashlib.sha256(raw).hexdigest()
