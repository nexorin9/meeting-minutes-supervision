"""doctor：跑批之前的前端点能力检查。

回答信息科与院办秘书的一句话——「今天能不能跑」。逐条检查 ASR 模型清单、
试转写是否带说话人字段、模型清单、督办写回端点，以及必填环境变量是否齐备。
每个来源独立探测：一个挂掉不终止其余检查；凭据只报缺哪项环境变量，**不打印密钥值**。

退出码语义：0 全部可用；3 至少一条 ``[fail]``（端点不可达 / 未配置）。
凭据缺失只记 ``[warn]``，由使用方决定是否继续。
"""

from __future__ import annotations

import io
import sys
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import (
    AsrConfig,
    LlmConfig,
    SupervisionConfig,
    load_asr_config,
    load_llm_config,
    load_supervision_config,
    missing_env,
)

LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_FAIL = "fail"

PROBE_FILENAME = "doctor-probe.wav"


@dataclass(frozen=True)
class CheckResult:
    """一条检查结果：``level`` 取 ok / warn / fail，``message`` 可核对。"""

    name: str
    level: str
    message: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "level": self.level,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class DoctorReport:
    """结构化 doctor 结果，供 CLI 输出与测试断言。"""

    checks: list[CheckResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(check.level != LEVEL_FAIL for check in self.checks)

    @property
    def exit_code(self) -> int:
        return 0 if self.ok else 3

    def by_name(self, name: str) -> CheckResult | None:
        return next((check for check in self.checks if check.name == name), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "checks": [check.to_dict() for check in self.checks],
        }


@dataclass
class DoctorConfig:
    """doctor 的可注入配置：端点配置 + 试转写样本 + 探测函数。

    ``probe`` 签名为 ``(method, url, payload|None) -> (status, json|None, error)``；
    仅测试需要替换传输层时注入，生产路径留空走 httpx。
    """

    asr: AsrConfig | None = None
    llm: LlmConfig | None = None
    supervision: SupervisionConfig | None = None
    sample_wav: Path | None = None
    timeout: float = 3.0
    probe: Callable[[str, str, bytes | None], tuple[int | None, dict[str, Any] | None, str]] | None = None


def _default_probe(
    method: str, url: str, payload: bytes | None
) -> tuple[int | None, dict[str, Any] | None, str]:
    """真实 HTTP 探测：返回 (状态码, JSON 对象或 None, 错误说明)。"""

    try:
        response = httpx.request(
            method,
            url,
            content=payload,
            timeout=httpx.Timeout(5.0),
        )
    except httpx.TimeoutException as exc:
        return None, None, f"超时（{type(exc).__name__}）"
    except httpx.HTTPError as exc:
        return None, None, str(exc)
    try:
        body = response.json()
    except ValueError:
        body = None
    return response.status_code, body if isinstance(body, dict) else None, ""


def _probe_wav_bytes(sample: Path | None) -> bytes:
    """试转写样本：优先给定文件，否则生成 0.1 s 静音 wav（不依赖 tests 目录）。"""

    if sample is not None:
        return sample.read_bytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 1600)
    return buffer.getvalue()


def _speaker_present(payload: dict[str, Any] | None) -> bool:
    """响应里任一分段带非空 ``speaker`` 即视为支持说话人分离。"""

    if not isinstance(payload, dict):
        return False
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return False
    return any(
        isinstance(segment, dict) and bool(segment.get("speaker"))
        for segment in segments
    )


def _check_models(
    name: str,
    base_url: str | None,
    env_name: str,
    config: DoctorConfig,
    probe: Callable[[str, str, bytes | None], tuple[int | None, dict[str, Any] | None, str]],
) -> CheckResult:
    """GET /v1/models：未配置或连接失败记 fail。"""

    if not base_url:
        return CheckResult(name, LEVEL_FAIL, f"未配置 {env_name}，端点无法检查")
    url = f"{base_url.rstrip('/')}/v1/models"
    status, payload, error = probe("GET", url, None)
    if status is None:
        return CheckResult(name, LEVEL_FAIL, f"{url} 不可达：{error}")
    if status >= 400:
        return CheckResult(name, LEVEL_FAIL, f"{url} 返回 HTTP {status}")
    model_count = len(payload.get("data", [])) if isinstance(payload.get("data"), list) else 0
    return CheckResult(name, LEVEL_OK, f"{url} 可达，模型清单 {model_count} 项")


def _check_speaker(
    asr: AsrConfig,
    config: DoctorConfig,
    probe: Callable[[str, str, bytes | None], tuple[int | None, dict[str, Any] | None, str]],
) -> CheckResult:
    """POST 试转写：端点挂记 fail；响应缺 speaker 记 warn（能力降级）。"""

    if not asr.base_url:
        return CheckResult("asr_speaker", LEVEL_FAIL, "未配置 ASR_BASE_URL，无法试转写")
    try:
        wav = _probe_wav_bytes(config.sample_wav)
    except OSError as exc:
        return CheckResult("asr_speaker", LEVEL_FAIL, f"试转写样本读取失败：{exc}")

    url = asr.endpoint
    status, payload, error = probe("POST", url, wav)
    if status is None:
        return CheckResult("asr_speaker", LEVEL_FAIL, f"{url} 不可达：{error}")
    if status >= 400:
        return CheckResult("asr_speaker", LEVEL_FAIL, f"{url} 返回 HTTP {status}")
    if not _speaker_present(payload):
        return CheckResult(
            "asr_speaker",
            LEVEL_WARN,
            "试转写响应缺 speaker 字段：说话人分离可能不可用",
        )
    return CheckResult("asr_speaker", LEVEL_OK, "试转写响应含 speaker 字段")


def _check_supervision(
    supervision: SupervisionConfig,
    probe: Callable[[str, str, bytes | None], tuple[int | None, dict[str, Any] | None, str]],
) -> CheckResult:
    """督办写回端点：只读 GET 探活，4xx（如 405）也说明端点存活。"""

    if not supervision.base_url:
        return CheckResult(
            "supervision_items", LEVEL_FAIL, "未配置 SUPERVISION_BASE_URL，写回端点无法检查"
        )
    url = supervision.items_endpoint
    status, _payload, error = probe("GET", url, None)
    if status is None:
        return CheckResult("supervision_items", LEVEL_FAIL, f"{url} 不可达：{error}")
    return CheckResult("supervision_items", LEVEL_OK, f"{url} 可达（HTTP {status}）")


def _check_credentials() -> CheckResult:
    """只列缺失的环境变量名，绝不读取 / 打印变量值。"""

    names = ("ASR_API_KEY", "LLM_API_KEY", "SUPERVISION_TOKEN")
    absent = missing_env(*names)
    if not absent:
        return CheckResult("credentials", LEVEL_OK, "必填凭据环境变量齐备")
    return CheckResult(
        "credentials",
        LEVEL_WARN,
        "缺环境变量：" + ", ".join(absent),
        "只报缺失项名称，不打印密钥值",
    )


def run_doctor(config: DoctorConfig | None = None) -> DoctorReport:
    """逐条探测所有出站端点，返回结构化结果（任一条 fail 即退出码 3）。"""

    cfg = config or DoctorConfig()
    asr = cfg.asr if cfg.asr is not None else load_asr_config()
    llm = cfg.llm if cfg.llm is not None else load_llm_config()
    supervision = (
        cfg.supervision if cfg.supervision is not None else load_supervision_config()
    )
    probe = cfg.probe or _default_probe

    checks = [
        _check_models("asr_models", asr.base_url, "ASR_BASE_URL", cfg, probe),
        _check_speaker(asr, cfg, probe),
        _check_models("llm_models", llm.base_url, "LLM_BASE_URL", cfg, probe),
        _check_supervision(supervision, probe),
        _check_credentials(),
    ]
    return DoctorReport(checks=checks)


def print_report(report: DoctorReport, stream: Any = None) -> None:
    """逐行打印 ``[ok] / [warn] / [fail]``，挂掉的来源不中断其余输出。"""

    target = stream if stream is not None else sys.stdout
    for check in report.checks:
        line = f"[{check.level}] {check.name}：{check.message}"
        if check.detail:
            line += f"（{check.detail}）"
        print(line, file=target)
    total = len(report.checks)
    failed = sum(1 for check in report.checks if check.level == LEVEL_FAIL)
    warned = sum(1 for check in report.checks if check.level == LEVEL_WARN)
    print(
        f"doctor 汇总：{total} 项，失败 {failed}，警告 {warned}，"
        f"结论 {'可用' if report.ok else '不可用'}",
        file=target,
    )


__all__ = [
    "LEVEL_FAIL",
    "LEVEL_OK",
    "LEVEL_WARN",
    "CheckResult",
    "DoctorConfig",
    "DoctorReport",
    "print_report",
    "run_doctor",
]
