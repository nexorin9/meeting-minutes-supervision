"""ASR 退避重试：超时与 5xx 指数退避，上限 3 次；401 不重试直接失败。

退避策略与模型网关共用语义，但这里只依赖 :class:`AsrError`，不耦合具体传输层。
``sleep`` 可注入，便于协议契约测试在不真实等待的情况下核对重试次数。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .errors import ASR_BAD_STATUS, ASR_MODEL_NOT_READY, ASR_TIMEOUT, AsrError

MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class RetryPolicy:
    """重试策略：仅超时与 5xx / 429 可重试，最多 3 次。"""

    max_attempts: int = MAX_ATTEMPTS
    base_delay: float = 0.5
    factor: float = 2.0
    retryable_statuses: tuple[int, ...] = (429, 500, 502, 503, 504)

    @property
    def attempts(self) -> int:
        return min(MAX_ATTEMPTS, max(1, self.max_attempts))

    def allows(self, error: AsrError) -> bool:
        if error.code in (ASR_TIMEOUT, ASR_MODEL_NOT_READY):
            return True
        return error.code == ASR_BAD_STATUS and error.status_code in self.retryable_statuses


def retry_asr(
    call: Callable[[], Any],
    *,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] | None = None,
) -> Any:
    """调用 ``call``；仅对可重试错误做指数退避，达到上限后原样抛出。"""

    active = policy or RetryPolicy()
    wait = sleep if sleep is not None else time.sleep
    for attempt in range(1, active.attempts + 1):
        try:
            return call()
        except AsrError as error:
            if not active.allows(error) or attempt == active.attempts:
                raise
            wait(active.base_delay * (active.factor ** (attempt - 1)))
    raise AssertionError("unreachable")  # pragma: no cover — 循环必在上面返回或抛出
