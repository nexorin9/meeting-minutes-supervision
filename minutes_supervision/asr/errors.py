"""ASR 错误码：六类核心失败各有明确机器可读码与中文原因。

核心六类：连接拒绝、超时、401、模型未就绪、响应缺 ``segments``、
响应缺 ``speaker``。其余码为协议兼容（配置缺失 / 409 / 422 / 非法响应）。
缺 ``speaker`` 时 ``degraded=True``：拒绝进入岗位映射分支，绝不伪造编号。
"""

from __future__ import annotations

ASR_NOT_CONFIGURED = "asr_not_configured"
ASR_UNREACHABLE = "asr_unreachable"
ASR_TIMEOUT = "asr_timeout"
ASR_UNAUTHORIZED = "asr_unauthorized"
ASR_CONFLICT = "asr_conflict"
ASR_VALIDATION_ERROR = "asr_validation_error"
ASR_MODEL_NOT_READY = "asr_model_not_ready"
ASR_BAD_STATUS = "asr_bad_status"
ASR_BAD_RESPONSE = "asr_bad_response"
ASR_MISSING_SEGMENTS = "asr_missing_segments"
ASR_MISSING_SPEAKER = "asr_missing_speaker"
ASR_FILE_MISSING = "asr_file_missing"

CORE_CODES = (
    ASR_UNREACHABLE,
    ASR_TIMEOUT,
    ASR_UNAUTHORIZED,
    ASR_MODEL_NOT_READY,
    ASR_MISSING_SEGMENTS,
    ASR_MISSING_SPEAKER,
)

ERROR_MESSAGES = {
    ASR_NOT_CONFIGURED: "未配置 ASR_BASE_URL，无法转写",
    ASR_UNREACHABLE: "转写端点不可达（连接被拒绝）",
    ASR_TIMEOUT: "转写端点超时",
    ASR_UNAUTHORIZED: "转写端点拒绝凭据（401）",
    ASR_CONFLICT: "转写端点返回 409 冲突",
    ASR_VALIDATION_ERROR: "转写端点返回 422 字段校验失败",
    ASR_MODEL_NOT_READY: "ASR 模型未就绪（429 / 503）",
    ASR_BAD_STATUS: "转写端点返回异常状态",
    ASR_BAD_RESPONSE: "转写响应不是合法 JSON",
    ASR_MISSING_SEGMENTS: "转写响应缺少 segments 字段",
    ASR_MISSING_SPEAKER: "转写响应缺少 speaker 字段，禁止进入岗位映射",
    ASR_FILE_MISSING: "待转写音频不存在",
}


class AsrError(Exception):
    """转写失败。``code`` 是可核对的机器可读错误码。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        status_code: int | None = None,
        degraded: bool = False,
    ) -> None:
        self.code = code
        self.message = ERROR_MESSAGES.get(code, code)
        self.detail = detail
        self.status_code = status_code
        self.degraded = degraded
        super().__init__(f"[{code}] {self.message}" + (f"：{detail}" if detail else ""))
