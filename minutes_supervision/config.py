"""环境变量配置面：凭据与端点一律从环境变量读，代码里不出现真值。

三个出站通道（院内离线网）：

* ``ASR_BASE_URL`` / ``ASR_API_KEY`` / ``ASR_MODEL`` / ``ASR_TIMEOUT``
  —— 院内 ASR 服务的 OpenAI 兼容转写端点。
* ``LLM_BASE_URL`` / ``LLM_API_KEY`` / ``LLM_MODEL`` / ``LLM_TIMEOUT``
  —— 模型通道，唯一协议族为 OpenAI-compatible。
* ``SUPERVISION_BASE_URL`` / ``SUPERVISION_TOKEN``
  —— 院内督办系统写回端点。

``SUPERVISION_DB_DSN`` 是可选的只读 SQL 视图（会前查上次用）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMEOUT = 60.0
DEFAULT_MAX_RETRIES = 3
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _timeout(name: str, default: float = DEFAULT_TIMEOUT) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _retries(name: str, default: int = DEFAULT_MAX_RETRIES) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


@dataclass(frozen=True)
class AsrConfig:
    """ASR 出站配置。"""

    base_url: str | None
    api_key: str | None
    model: str
    timeout: float

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/v1/audio/transcriptions"

    @property
    def configured(self) -> bool:
        return bool(self.base_url)


@dataclass(frozen=True)
class LlmConfig:
    """模型通道配置（单一 OpenAI-compatible 协议族）。"""

    base_url: str | None
    api_key: str | None
    model: str
    timeout: float
    max_retries: int = DEFAULT_MAX_RETRIES

    @property
    def endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/v1/chat/completions"

    @property
    def configured(self) -> bool:
        return bool(self.base_url)


@dataclass(frozen=True)
class SupervisionConfig:
    """院内督办系统写回配置。"""

    base_url: str | None
    token: str | None
    db_dsn: str | None
    timeout: float = DEFAULT_TIMEOUT

    @property
    def items_endpoint(self) -> str:
        return f"{self.base_url.rstrip('/')}/api/v1/supervision/items"

    @property
    def configured(self) -> bool:
        return bool(self.base_url)


def load_asr_config() -> AsrConfig:
    return AsrConfig(
        base_url=_env("ASR_BASE_URL"),
        api_key=_env("ASR_API_KEY"),
        model=_env("ASR_MODEL") or "sensevoice",
        timeout=_timeout("ASR_TIMEOUT"),
    )


def load_llm_config() -> LlmConfig:
    return LlmConfig(
        base_url=_env("LLM_BASE_URL"),
        api_key=_env("LLM_API_KEY"),
        model=_env("LLM_MODEL") or "meeting-items",
        timeout=_timeout("LLM_TIMEOUT"),
        max_retries=_retries("LLM_MAX_RETRIES"),
    )


def load_supervision_config() -> SupervisionConfig:
    return SupervisionConfig(
        base_url=_env("SUPERVISION_BASE_URL"),
        token=_env("SUPERVISION_TOKEN"),
        db_dsn=_env("SUPERVISION_DB_DSN"),
        timeout=_timeout("SUPERVISION_TIMEOUT"),
    )


def missing_env(*names: str) -> list[str]:
    """返回未设置的必填环境变量名（用于 doctor 与错误文案）。"""

    return [name for name in names if _env(name) is None]


def ledger_db_path() -> Path:
    """本地台账 SQLite 路径：默认 ``<项目根>/data/ledger.db``，可用环境变量覆盖。"""

    raw = _env("LEDGER_DB_PATH")
    return Path(raw) if raw else PROJECT_ROOT / "data" / "ledger.db"
