"""唯一模型出口：``POST {LLM_BASE_URL}/v1/chat/completions``。

业务层只依赖本模块，不 import 任何厂商 SDK；换院内部署或换厂商只改环境变量。
协议固定为 OpenAI-compatible 一种，结构化输出走 ``response_format={"type":"json_schema"}``。

超时与 5xx / 429 做指数退避，重试上限来自 ``LlmConfig.max_retries``
（``LLM_MAX_RETRIES``，即首次之外的重试次数）；401 / 403 不重试直接降级。
端点不可达不抛未捕获异常，而是抛带降级标记的 :class:`LlmError`，由调用方转降级路径：
**模型不可达时只出转写与待人工整理标记，不产出任何判定、不推进任何业务状态。**
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from ..config import LlmConfig
from .audit import (
    CallLog,
    elapsed_ms,
    prompt_version_for_hash,
    record_call,
    sha256_text,
)
from .degrade import DegradeMarker, make_degrade_marker

ERROR_MESSAGES = {
    "llm_not_configured": "未配置 LLM_BASE_URL，模型通道不可用",
    "llm_unreachable": "模型端点不可达",
    "llm_timeout": "模型端点超时",
    "llm_unauthorized": "模型端点拒绝凭据（401/403）",
    "llm_bad_status": "模型端点返回异常状态",
    "llm_bad_response": "模型响应不是合法 JSON",
    "llm_empty_content": "模型响应没有内容",
    "llm_repair_failed": "一次修复重试后仍未通过结构化校验",
}

#: 可重试状态：429 限流与常见 5xx；401 / 403 绝不在列。
RETRYABLE_STATUSES = (429, 500, 502, 503, 504)
RETRY_BASE_DELAY = 0.2
RETRY_FACTOR = 2.0

# 退避等待可注入；协议测试把 _sleep 换成空函数即可零等待核对重试次数。
_sleep = time.sleep


class LlmError(Exception):
    """模型调用失败。``code`` 为可核对的机器可读错误码，``marker`` 为降级标记。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        marker: DegradeMarker | None = None,
    ) -> None:
        self.code = code
        self.message = ERROR_MESSAGES.get(code, code)
        self.detail = detail
        self.marker = marker if marker is not None else make_degrade_marker(code, detail)
        super().__init__(f"[{code}] {self.message}" + (f"：{detail}" if detail else ""))


def build_request(
    config: LlmConfig,
    system_prompt: str,
    user_content: str,
    json_schema: dict[str, Any],
) -> tuple[dict[str, str], dict[str, Any]]:
    """构造请求头与请求体（协议级，供测试逐字段断言）。"""

    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    body = {
        "model": config.model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "meeting_items",
                "strict": True,
                "schema": json_schema,
            },
        },
    }
    return headers, body


def _hash_json(value: Any) -> tuple[str, int]:
    """稳定序列化后取 sha256 与字节数；正文不进入审计表。"""

    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest(), len(raw)


def _post_with_retry(
    http: httpx.Client,
    config: LlmConfig,
    headers: dict[str, str],
    body: dict[str, Any],
    counter: list[int],
) -> httpx.Response:
    """仅对超时 / 5xx / 429 指数退避；401 / 403 与其它 4xx 立即失败。"""

    attempts = max(0, config.max_retries) + 1
    for attempt in range(1, attempts + 1):
        counter[0] = attempt - 1
        try:
            response = http.post(
                config.endpoint, headers=headers, json=body, timeout=config.timeout
            )
        except httpx.TimeoutException as exc:
            if attempt == attempts:
                raise LlmError("llm_timeout", str(exc)) from exc
            _sleep(RETRY_BASE_DELAY * (RETRY_FACTOR ** (attempt - 1)))
            continue
        except httpx.HTTPError as exc:
            raise LlmError("llm_unreachable", str(exc)) from exc

        if response.status_code in (401, 403):
            raise LlmError("llm_unauthorized", f"HTTP {response.status_code}")
        if response.status_code in RETRYABLE_STATUSES:
            if attempt == attempts:
                raise LlmError("llm_bad_status", f"HTTP {response.status_code}")
            _sleep(RETRY_BASE_DELAY * (RETRY_FACTOR ** (attempt - 1)))
            continue
        if response.status_code >= 400:
            raise LlmError("llm_bad_status", f"HTTP {response.status_code}")
        return response
    raise AssertionError("unreachable")  # pragma: no cover — 循环必返回或抛出


def _extract_content(payload: Any) -> dict[str, Any]:
    """解析 assistant 消息里的 JSON 对象，协议异常分类为明确错误码。"""

    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LlmError("llm_bad_response", "缺少 choices[0].message.content") from exc

    if not content or not str(content).strip():
        raise LlmError("llm_empty_content")

    text = str(content).strip()
    if text.startswith("```"):  # 少数端点会用围栏包裹 JSON
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LlmError("llm_bad_response", str(exc)) from exc
    if not isinstance(data, dict):
        raise LlmError("llm_bad_response", "顶层不是对象")
    return data


def _complete_json(
    config: LlmConfig,
    system_prompt: str,
    user_content: str,
    json_schema: dict[str, Any],
    *,
    client: httpx.Client | None = None,
    is_repair_retry: bool = False,
) -> dict[str, Any]:
    """带审计的内部调用；``complete_json`` 与修复重试共用同一落库路径。"""

    if not config.configured:
        raise LlmError("llm_not_configured")

    started = time.perf_counter()
    headers, body = build_request(config, system_prompt, user_content, json_schema)
    request_hash, request_bytes = _hash_json(body)
    prompt_hash = sha256_text(system_prompt)
    retries = 0
    response_payload: Any = None
    error_code = ""

    owns_client = client is None
    http = client or httpx.Client(timeout=config.timeout)
    counter: list[int] = [0]
    try:
        response = _post_with_retry(http, config, headers, body, counter)
        retries = counter[0]
        try:
            response_payload = response.json()
        except ValueError as exc:
            raise LlmError("llm_bad_response", str(exc)) from exc
        return _extract_content(response_payload)
    except LlmError as exc:
        retries = counter[0]
        error_code = exc.code
        raise
    finally:
        if owns_client:
            http.close()
        response_hash, response_bytes = (
            _hash_json(response_payload) if response_payload is not None else ("", 0)
        )
        record_call(
            CallLog(
                base_url=config.base_url,
                model=config.model,
                request_sha256=request_hash,
                request_bytes=request_bytes,
                response_sha256=response_hash,
                response_bytes=response_bytes,
                duration_ms=elapsed_ms(started),
                retries=retries,
                is_degraded=bool(error_code),
                is_repair_retry=is_repair_retry,
                error_code=error_code,
                prompt_version=prompt_version_for_hash(prompt_hash),
                prompt_hash=prompt_hash,
            )
        )


def complete_json(
    config: LlmConfig,
    system_prompt: str,
    user_content: str,
    json_schema: dict[str, Any],
    *,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """发起一次结构化调用并返回解析后的 JSON 对象（对外签名保持不变）。"""

    return _complete_json(
        config, system_prompt, user_content, json_schema, client=client
    )
