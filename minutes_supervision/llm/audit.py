"""可审计调用元数据：只存哈希与长度，不存请求正文与会议原文。

每次模型调用落一条 :class:`CallLog`：base_url / model / 请求与响应哈希 / 耗时 /
重试次数 / 是否降级 / 是否走了修复重试。注册 :func:`register_hook` 可以把这些
元数据接到台账侧；钩子是可选的，且永不因为自身异常影响模型主路径。
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

Hook = Callable[["CallLog"], None]


@dataclass
class CallLog:
    """一次模型调用的审计记录。正文只以 sha256 与字节数出现。"""

    base_url: str | None
    model: str
    request_sha256: str
    request_bytes: int
    response_sha256: str
    response_bytes: int
    duration_ms: int
    retries: int
    is_degraded: bool
    is_repair_retry: bool
    error_code: str = ""
    prompt_version: str = ""
    prompt_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# 审计表（进程内）。真实台账可经 register_hook 接走，正文永远不落这里。
_CALL_LOGS: list[CallLog] = []
_HOOKS: list[Hook] = []
_PROMPT_VERSIONS: dict[str, str] = {}


def register_hook(hook: Hook) -> None:
    """注册可选审计钩子；网关每次调用后以 :class:`CallLog` 回调一次。"""

    if hook not in _HOOKS:
        _HOOKS.append(hook)


def clear_hooks() -> None:
    """清空钩子（测试隔离用）。"""

    _HOOKS.clear()


def record_call(log: CallLog) -> None:
    """落一条审计记录；钩子异常被吞掉，不影响模型调用结果。"""

    _CALL_LOGS.append(log)
    for hook in list(_HOOKS):
        try:
            hook(log)
        except Exception:  # noqa: BLE001 — 审计不可影响主路径
            continue


def call_logs() -> list[CallLog]:
    """返回审计表快照。"""

    return list(_CALL_LOGS)


def clear_logs() -> None:
    """清空审计表（测试隔离用）。"""

    _CALL_LOGS.clear()


def mark_last_call_degraded(code: str) -> None:
    """把最近一次修复重试标记为降级：传输成功但结构化修复仍失败。"""

    if _CALL_LOGS:
        log = _CALL_LOGS[-1]
        log.is_degraded = True
        log.error_code = code


def register_prompt(version: str, prompt: str) -> None:
    """登记提示词版本与其哈希，便于事后解释「为什么这条判成这样」。"""

    _PROMPT_VERSIONS[sha256_text(prompt)] = version


def prompt_version_for_hash(digest: str) -> str:
    """按提示词哈希回查版本；未登记的提示词返回空串。"""

    return _PROMPT_VERSIONS.get(digest, "")


def sha256_text(text: str) -> str:
    """中文文本稳定哈希。"""

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def elapsed_ms(start: float) -> int:
    """单调计时器的耗时（毫秒）。"""

    return max(0, int(round((time.perf_counter() - start) * 1000)))
