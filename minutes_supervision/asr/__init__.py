"""ASR 出站通道：院内转写服务的 OpenAI 兼容端点。"""

from .client import AsrError, transcribe_track

__all__ = ["AsrError", "transcribe_track"]
