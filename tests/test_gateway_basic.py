"""网关主干五条路径：配置读取 / 请求体构造 / 响应解析 / 401 不重试 / 5xx 重试上限。"""

from __future__ import annotations

import pytest

from minutes_supervision.config import LlmConfig, load_llm_config
from minutes_supervision.llm import gateway
from minutes_supervision.llm.gateway import LlmError, build_request, complete_json
from minutes_supervision.llm.schema import ITEMS_SCHEMA
from tests.fakes.llm_server import (
    MODE_OK,
    MODE_SERVER_ERROR,
    MODE_UNAUTHORIZED,
    llm_server,
)


def test_config_reads_all_env_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """配置读取：base_url / api_key / model / timeout / max_retries 全来自环境变量。"""

    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/")
    monkeypatch.setenv("LLM_API_KEY", "unit-key")
    monkeypatch.setenv("LLM_MODEL", "unit-model")
    monkeypatch.setenv("LLM_TIMEOUT", "12.5")
    monkeypatch.setenv("LLM_MAX_RETRIES", "4")

    config = load_llm_config()
    assert config.base_url == "http://127.0.0.1:9/"
    assert config.api_key == "unit-key"
    assert config.model == "unit-model"
    assert config.timeout == 12.5
    assert config.max_retries == 4
    assert config.endpoint == "http://127.0.0.1:9/v1/chat/completions"
    assert config.configured


def test_build_request_constructs_openai_compatible_body() -> None:
    """请求体构造：Bearer 头、messages、response_format=json_schema 逐字段正确。"""

    config = LlmConfig(
        base_url="http://127.0.0.1:9",
        api_key="unit-key",
        model="unit-model",
        timeout=30.0,
    )
    headers, body = build_request(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert headers == {
        "Content-Type": "application/json",
        "Authorization": "Bearer unit-key",
    }
    assert body["model"] == "unit-model"
    assert body["temperature"] == 0
    assert body["messages"] == [
        {"role": "system", "content": "系统提示"},
        {"role": "user", "content": "会议正文"},
    ]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == ITEMS_SCHEMA


def test_complete_json_parses_assistant_content() -> None:
    """响应解析：从 choices[0].message.content 取 JSON 对象。"""

    with llm_server(MODE_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 30.0)
        payload = complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert state.calls == 1
    assert isinstance(payload, dict)
    assert isinstance(payload.get("items"), list)
    assert payload["items"][0]["owner_role_candidate"] == "设备科"


def test_unauthorized_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """401 不重试直接降级：只发一次请求并抛 llm_unauthorized。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_UNAUTHORIZED) as (base_url, state):
        config = LlmConfig(base_url, "bad-key", "meeting-items", 2.0, max_retries=3)
        with pytest.raises(LlmError) as caught:
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert caught.value.code == "llm_unauthorized"
    assert state.calls == 1


def test_server_error_respects_retry_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """5xx 重试上限：max_retries=2 → 共 3 次请求，退避不真实等待。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_SERVER_ERROR) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0, max_retries=2)
        with pytest.raises(LlmError) as caught:
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert caught.value.code == "llm_bad_status"
    assert state.calls == 3
    assert caught.value.marker.status == "degraded"
