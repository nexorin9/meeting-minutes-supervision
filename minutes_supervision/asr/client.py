"""转写客户端：``POST {ASR_BASE_URL}/v1/audio/transcriptions``。

协议与院内 ASR 服务的 OpenAI 兼容转写端点一致：

* 请求：multipart，``file`` 字段带音频，``model`` / ``language`` / ``response_format=verbose_json``
* 头：``Authorization: Bearer $ASR_API_KEY``
* 超时：``$ASR_TIMEOUT``（秒）
* 响应：``{"text": ..., "segments": [{"id", "start", "end", "text", "speaker"}]}``，
  ``start`` / ``end`` 单位为秒

六类错误码见 :mod:`asr.errors`；超时与 5xx 由 :mod:`asr.retry` 指数退避最多 3 次，
401 不重试。**响应缺 speaker 时拒绝进入岗位映射分支并标 degraded，绝不伪造编号。**
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from ..config import AsrConfig
from ..ledger.query import item_from_mapping
from ..models import Item, Segment
from .errors import (
    ASR_BAD_RESPONSE,
    ASR_BAD_STATUS,
    ASR_CONFLICT,
    ASR_FILE_MISSING,
    ASR_MISSING_SEGMENTS,
    ASR_MISSING_SPEAKER,
    ASR_MODEL_NOT_READY,
    ASR_NOT_CONFIGURED,
    ASR_TIMEOUT,
    ASR_UNREACHABLE,
    ASR_UNAUTHORIZED,
    ASR_VALIDATION_ERROR,
    ERROR_MESSAGES,
    AsrError,
)
from .retry import RetryPolicy, retry_asr

__all__ = [
    "ERROR_MESSAGES",
    "AsrError",
    "build_request",
    "item_from_response",
    "parse_response",
    "speaker_mapping_allowed",
    "transcribe_track",
]


def _ms(value: Any) -> int:
    try:
        return max(0, int(round(float(value) * 1000)))
    except (TypeError, ValueError):
        return 0


def build_request(config: AsrConfig, path: Path) -> tuple[dict[str, str], dict[str, Any]]:
    """构造请求头与表单体（协议级，供测试逐字段断言）。"""

    headers: dict[str, str] = {}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    files = {"file": (path.name, path.read_bytes(), "application/octet-stream")}
    data = {
        "model": config.model,
        "language": "zh",
        "response_format": "verbose_json",
    }
    return headers, {"files": files, "data": data}


def speaker_mapping_allowed(payload: dict[str, Any]) -> bool:
    """硬闸门：每段都有非空 speaker 才允许进入岗位映射分支。"""

    segments = payload.get("segments") if isinstance(payload, dict) else None
    if not isinstance(segments, list) or not segments:
        return False
    return all(
        isinstance(segment, dict) and bool(str(segment.get("speaker") or "").strip())
        for segment in segments
    )


def parse_response(payload: dict[str, Any], track_label: str = "") -> list[Segment]:
    """把 verbose_json 响应解析成内部分段；缺 speaker 直接拒绝并标 degraded。"""

    if not isinstance(payload, dict):
        raise AsrError(ASR_BAD_RESPONSE, "顶层不是对象")
    segments = payload.get("segments")
    if not isinstance(segments, list):
        raise AsrError(ASR_MISSING_SEGMENTS)
    if not segments:
        raise AsrError(ASR_MISSING_SEGMENTS, "segments 为空")

    parsed: list[Segment] = []
    for index, raw in enumerate(segments):
        if not isinstance(raw, dict):
            raise AsrError(ASR_BAD_RESPONSE, f"segments[{index}] 不是对象")
        speaker = raw.get("speaker")
        if not speaker:
            # 绝不伪造 SPK{n}：缺编号即整批降级，拒绝进入岗位映射
            raise AsrError(
                ASR_MISSING_SPEAKER,
                f"segments[{index}] 无 speaker",
                degraded=True,
            )
        parsed.append(
            Segment(
                index=index,
                start_ms=_ms(raw.get("start")),
                end_ms=_ms(raw.get("end")),
                text=str(raw.get("text") or "").strip(),
                speaker=str(speaker),
                track=track_label,
            )
        )
    return parsed


def item_from_response(payload: dict[str, Any], track_label: str = "") -> Item:
    """正式接口形态：verbose_json → 内部分段 → 内部 Item。

    先经 :func:`parse_response` 的 speaker 硬闸门；证据秒点与原话取首段，
    其余字段从响应顶层按列名别名归一。
    """

    segments = parse_response(payload, track_label=track_label)
    mapping = {key: value for key, value in payload.items() if key != "segments"}
    first = segments[0]
    mapping.setdefault("evidence_start_ms", first.start_ms)
    mapping.setdefault("evidence_end_ms", first.end_ms)
    mapping.setdefault("evidence_text", first.text)
    return item_from_mapping(mapping, source="asr")


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status in (401, 403):
        raise AsrError(ASR_UNAUTHORIZED, f"HTTP {status}", status_code=status)
    if status == 409:
        raise AsrError(ASR_CONFLICT, f"HTTP {status}", status_code=status)
    if status == 422:
        raise AsrError(ASR_VALIDATION_ERROR, f"HTTP {status}", status_code=status)
    if status in (429, 503):
        raise AsrError(ASR_MODEL_NOT_READY, f"HTTP {status}", status_code=status)
    if status >= 500:
        raise AsrError(ASR_BAD_STATUS, f"HTTP {status}", status_code=status)
    if status >= 400:
        raise AsrError(ASR_BAD_STATUS, f"HTTP {status}", status_code=status)


def transcribe_track(
    config: AsrConfig,
    path: Path,
    *,
    client: httpx.Client | None = None,
    track_label: str = "",
    max_retries: int = 3,
    sleep: Callable[[float], None] | None = None,
) -> list[Segment]:
    """转写一条音轨，返回内部分段列表。

    ``client`` 便于测试注入本地协议替身；生产路径默认新建一个 httpx 客户端。
    ``max_retries`` 与 ``sleep`` 仅影响退避重试（上限 3 次、401 不重试）。
    """

    if not config.configured:
        raise AsrError(ASR_NOT_CONFIGURED)
    if not path.exists():
        raise AsrError(ASR_FILE_MISSING, str(path))

    headers, parts = build_request(config, path)
    owns_client = client is None
    http = client or httpx.Client(timeout=config.timeout)

    def post() -> httpx.Response:
        try:
            response = http.post(
                config.endpoint,
                headers=headers,
                files=parts["files"],
                data=parts["data"],
                timeout=config.timeout,
            )
        except httpx.TimeoutException as exc:
            raise AsrError(ASR_TIMEOUT, str(exc)) from exc
        except httpx.HTTPError as exc:
            raise AsrError(ASR_UNREACHABLE, str(exc)) from exc
        _raise_for_status(response)
        return response

    try:
        response = retry_asr(
            post,
            policy=RetryPolicy(max_attempts=max_retries),
            sleep=sleep if sleep is not None else time.sleep,
        )
    finally:
        if owns_client:
            http.close()

    try:
        payload = response.json()
    except ValueError as exc:
        raise AsrError(ASR_BAD_RESPONSE, str(exc)) from exc

    return parse_response(payload, track_label=track_label)
