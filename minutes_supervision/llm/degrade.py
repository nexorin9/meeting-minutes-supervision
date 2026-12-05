"""降级产物：模型不可达或修复仍失败时的显式「不可用」结果。

降级只保留「仅转写 + SRT + 待人工整理」标记，**不产出任何判定、不推进业务状态**。
标记为 dataclass，状态直接引用 :mod:`models` 常量，便于调用方核对未被推进。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models import STATUS_DEGRADED

#: 降级产物形态：转写 + 字幕 + 待人工整理，无事项判定。
MODE_TRANSCRIPT_SRT_MANUAL = "transcript_srt_manual_only"


@dataclass(frozen=True)
class DegradeMarker:
    """附在 :class:`LlmError` 上的降级标记。"""

    status: str = STATUS_DEGRADED
    mode: str = MODE_TRANSCRIPT_SRT_MANUAL
    reason_code: str = ""
    reason_detail: str = ""
    item_reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def needs_review(self) -> bool:
        """降级一律需要人工整理，不存在自动判定。"""

        return True

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "mode": self.mode,
            "reason_code": self.reason_code,
            "reason_detail": self.reason_detail,
            "item_reasons": list(self.item_reasons),
            "needs_review": self.needs_review,
        }


def make_degrade_marker(
    reason_code: str,
    reason_detail: str = "",
    item_reasons: list[str] | tuple[str, ...] | None = None,
) -> DegradeMarker:
    """构造一个状态为 ``degraded`` 的降级标记，逐条原因只记录不猜判。"""

    return DegradeMarker(
        reason_code=reason_code,
        reason_detail=reason_detail,
        item_reasons=tuple(item_reasons or ()),
    )
