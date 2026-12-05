"""协议兼容性七条路径 + 降级不推进状态 + 业务层不 import 厂商 SDK。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from minutes_supervision.config import LlmConfig
from minutes_supervision.extract.items import extract_candidates
from minutes_supervision.llm import audit, gateway
from minutes_supervision.llm.gateway import LlmError, complete_json
from minutes_supervision.llm.schema import ITEMS_SCHEMA
from minutes_supervision.models import (
    STATUS_CONFIRMED,
    STATUS_DEGRADED,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
)
from tests.fakes.llm_server import (
    MODE_OK,
    MODE_RATE_LIMITED,
    MODE_REPAIR_THEN_OK,
    MODE_SERVER_ERROR,
    MODE_TIMEOUT,
    MODE_UNPARSEABLE,
    llm_server,
)

ADVANCED_STATUSES = (STATUS_CONFIRMED, STATUS_WRITTEN_BACK, STATUS_RECEIPTED)


def test_structured_ok() -> None:
    """路径 1：结构化正常返回，抽出四条候选。"""

    with llm_server(MODE_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        candidates = extract_candidates(config, "会议转写正文占位")

    assert state.calls == 1
    assert len(candidates) == 4


def test_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """路径 2：超时 → llm_timeout + degraded 标记。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_TIMEOUT, timeout_sec=0.05) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 0.01, max_retries=1)
        with pytest.raises(LlmError) as caught:
            extract_candidates(config, "会议正文")

    assert caught.value.code == "llm_timeout"
    assert state.calls == 2
    assert caught.value.marker.status == STATUS_DEGRADED


def test_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    """路径 3：429 退避重试耗尽后报 llm_bad_status。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_RATE_LIMITED) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0, max_retries=2)
        with pytest.raises(LlmError) as caught:
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert caught.value.code == "llm_bad_status"
    assert state.calls == 3
    assert caught.value.marker.status == STATUS_DEGRADED


def test_server_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """路径 4：5xx 退避重试耗尽后不抛未捕获异常。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    with llm_server(MODE_SERVER_ERROR) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0, max_retries=2)
        with pytest.raises(LlmError) as caught:
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert caught.value.code == "llm_bad_status"
    assert state.calls == 3


def test_unparseable_response() -> None:
    """路径 5：响应不可解析 → llm_bad_response，不重试。"""

    with llm_server(MODE_UNPARSEABLE) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        with pytest.raises(LlmError) as caught:
            complete_json(config, "系统提示", "会议正文", ITEMS_SCHEMA)

    assert caught.value.code == "llm_bad_response"
    assert state.calls == 1
    assert caught.value.marker.status == STATUS_DEGRADED


def test_schema_failure_repair_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """路径 6：校验失败 → 附加指令回传一次 → 修复成功。"""

    monkeypatch.setattr(gateway, "_sleep", lambda _: None)
    audit.clear_logs()
    with llm_server(MODE_REPAIR_THEN_OK) as (base_url, state):
        config = LlmConfig(base_url, "local-fixture", "meeting-items", 2.0)
        candidates = extract_candidates(config, "会议转写正文占位")

    assert state.calls == 2
    assert len(candidates) == 4
    assert "结构化契约校验失败" in str(state.requests[1]["messages"][1]["content"])
    assert audit.call_logs()[-1].is_repair_retry is True


def test_endpoint_unreachable_degrades() -> None:
    """路径 7：端点不可达 → 显式降级且无 confirmed / written_back 记录。"""

    config = LlmConfig("http://127.0.0.1:1", "local-fixture", "meeting-items", 0.2)
    produced: list[object] = []
    with pytest.raises(LlmError) as caught:
        produced = extract_candidates(config, "会议正文")

    marker = caught.value.marker
    assert caught.value.code == "llm_unreachable"
    assert marker.status == STATUS_DEGRADED
    assert marker.status not in ADVANCED_STATUSES
    assert marker.mode == "transcript_srt_manual_only"
    assert produced == [], "降级不得产出任何候选"
    assert all(
        getattr(item, "status") not in ADVANCED_STATUSES for item in produced
    )


def test_business_modules_never_import_vendor_sdk(project_root: Path) -> None:
    """业务层只经 llm/gateway.py 出口调用，不 import 任何厂商 SDK。"""

    vendor_sdks = {
        "openai",
        "anthropic",
        "dashscope",
        "zhipuai",
        "langchain",
        "llama_index",
        "cohere",
        "mistralai",
    }
    package = project_root / "minutes_supervision"
    targets = [package / "extract" / "items.py", package / "extract" / "prompt.py"]
    targets += sorted((package / "rules").glob("*.py"))
    targets += sorted((package / "export").glob("*.py"))
    targets += [package / "llm" / "gateway.py"]
    assert targets

    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert not (imported & vendor_sdks), f"{path.name} 不得 import 厂商 SDK：{imported & vendor_sdks}"
