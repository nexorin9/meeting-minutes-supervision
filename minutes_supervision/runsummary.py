"""运行摘要：机器可读的 ``run-summary.json`` 与终端摘要共用同一份数据。

一屏的主角是那一行计数，文件里的主角是同样的计数。这里只定义一次数据结构
:class:`RunSummaryData`，JSON 与终端文本都从它的 :meth:`~RunSummaryData.to_dict`
渲染，避免两处各写一套数字而对不上。

可选的外部模块（说话人漂移、模型审计）缺失时按空数据降级，不让摘要拖垮导出包。
所有降级与失败都带显式错误码，院办逐条可核对。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .layout import split_threshold
from .models import Item, Meeting, Segment

#: 可选模块不可用 / 漂移检测失败时的显式错误码。
ERR_DRIFT_DETECTION = "run_drift_detect_failed"


@dataclass
class ErrorRecord:
    """一条可核对的错误记录：错误码 + 目标 + 说明。"""

    code: str
    target: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        """落盘的字典形态（字段名固定，便于逐条核对）。"""

        return {"code": self.code, "target": self.target, "detail": self.detail}


def _error_record(value: str | dict[str, Any] | ErrorRecord) -> ErrorRecord:
    """把上游给的错误码统一成 :class:`ErrorRecord`。"""

    if isinstance(value, ErrorRecord):
        return value
    if isinstance(value, dict):
        return ErrorRecord(
            code=str(value.get("code") or ""),
            target=str(value.get("target") or value.get("file") or ""),
            detail=str(value.get("detail") or value.get("message") or ""),
        )
    return ErrorRecord(code=str(value), target="", detail="")


@dataclass
class RunSummaryData:
    """一次批处理的全部摘要事实：计数、漂移、错误码、耗时与降级标记。"""

    batch_id: str
    meeting_id: str = ""
    meeting_date: str = ""
    dept_code: str = ""
    dept_name: str = ""
    track_count: int = 0
    segment_count: int = 0
    item_count: int = 0
    pending_count: int = 0
    #: 降级数 = 上游模型降级（1 条）+ 每条漂移告警 + 每条错误码。
    degraded_count: int = 0
    track_drift: list[dict[str, Any]] = field(default_factory=list)
    error_codes: list[ErrorRecord] = field(default_factory=list)
    elapsed_ms: int = 0
    degraded: bool = False
    model_calls: int = 0
    row_limit: int = field(default_factory=split_threshold)

    @property
    def split_hint(self) -> str:
        """超出行上限时给出分批导出提示；未超限返回空串。"""

        if self.item_count <= self.row_limit:
            return ""
        return (
            f"本批 {self.item_count} 行超过 {self.row_limit} 行上限："
            f"请分批导出，全部 {self.item_count} 行均已保留，未做截断"
        )

    @property
    def truncated(self) -> bool:
        """导出物是否静默截断：本系统一律不截断，恒为 False。"""

        return False

    def add_error(self, value: str | dict[str, Any] | ErrorRecord) -> None:
        """追加一条错误码并同步降级计数与标记（写盘失败时调用）。"""

        self.error_codes.append(_error_record(value))
        self.degraded_count += 1
        self.degraded = True

    def to_dict(self) -> dict[str, Any]:
        """唯一真源：JSON 与终端文本都从这里取数，逐项不会分叉。"""

        return {
            "batch_id": self.batch_id,
            "meeting_key": {
                "meeting_id": self.meeting_id,
                "meeting_date": self.meeting_date,
                "dept_code": self.dept_code,
            },
            "meeting_id": self.meeting_id,
            "meeting_date": self.meeting_date,
            "dept_code": self.dept_code,
            "dept_name": self.dept_name,
            "track_count": self.track_count,
            "segment_count": self.segment_count,
            "item_count": self.item_count,
            "pending_count": self.pending_count,
            "degraded_count": self.degraded_count,
            "degraded": self.degraded,
            "track_drift": [dict(row) for row in self.track_drift],
            "error_codes": [error.to_dict() for error in self.error_codes],
            "elapsed_ms": self.elapsed_ms,
            "model_calls": self.model_calls,
            "row_limit": self.row_limit,
            "split_hint": self.split_hint,
            "truncated": self.truncated,
        }

    def as_ui_summary(self) -> Any:
        """适配成 ``ui/summary.py`` 的 ``RunSummary``，复用其终端版式。

        延迟导入让 rich 成为可选依赖；数字直接从本对象取，不与 JSON 另写一套。
        """

        from .ui.summary import RunSummary

        return RunSummary(
            batch_id=self.batch_id,
            meeting_id=self.meeting_id,
            meeting_date=self.meeting_date,
            dept_name=self.dept_name,
            track_count=self.track_count,
            segment_count=self.segment_count,
            item_count=self.item_count,
            pending_count=self.pending_count,
            degraded_count=self.degraded_count,
            elapsed_ms=self.elapsed_ms,
        )


def build_run_summary(
    meeting: Meeting,
    segments: list[Segment],
    items: list[Item],
    *,
    error_codes: Sequence[str | dict[str, Any] | ErrorRecord] = (),
    drift_rows: list[dict[str, Any]] | None = None,
    degraded: bool = False,
    model_calls: int | None = None,
    elapsed_ms: int = 0,
) -> RunSummaryData:
    """从一批事实构造摘要；可选模块缺失时按空数据降级。"""

    if drift_rows is None:
        drift_rows = _detect_drift(meeting, segments)
    if model_calls is None:
        model_calls = _audit_call_count()

    pending_count = sum(1 for item in items if item.needs_review)
    errors = [_error_record(value) for value in error_codes]
    degraded_count = (1 if degraded else 0) + len(drift_rows) + len(errors)
    return RunSummaryData(
        batch_id=meeting.batch_id,
        meeting_id=meeting.meeting_id,
        meeting_date=meeting.meeting_date,
        dept_code=meeting.dept_code,
        dept_name=meeting.dept_name,
        track_count=len(meeting.tracks),
        segment_count=len(segments),
        item_count=len(items),
        pending_count=pending_count,
        degraded_count=degraded_count,
        track_drift=[dict(row) for row in drift_rows],
        error_codes=errors,
        elapsed_ms=max(0, int(elapsed_ms)),
        degraded=bool(degraded or drift_rows or errors),
        model_calls=max(0, int(model_calls)),
    )


def _detect_drift(meeting: Meeting, segments: list[Segment]) -> list[dict[str, Any]]:
    """选做漂移检测：说话人模块缺失或检测异常都返回空列表，不拖垮导出。"""

    try:
        from .transcript.speakers import detect_drift
    except ImportError:
        return []
    offsets = {
        track.filename: track.offset_sec
        for track in meeting.tracks
    }
    try:
        return detect_drift(segments, offsets)
    except Exception:  # noqa: BLE001 — 可选检测失败只留错误码
        return [ErrorRecord(code=ERR_DRIFT_DETECTION, target="drift").to_dict()]


def _audit_call_count() -> int:
    """选读模型审计表的调用次数；审计模块缺失时按 0 次降级。"""

    try:
        from .llm.audit import call_logs
    except ImportError:
        return 0
    try:
        return len(call_logs())
    except Exception:  # noqa: BLE001 — 审计不可影响主路径
        return 0


def render_terminal_lines(summary: RunSummaryData) -> list[str]:
    """终端摘要：逐字从 ``to_dict()`` 取数，与 JSON 数字逐项相等。"""

    data = summary.to_dict()
    lines = [
        f"转写 {data['segment_count']} 段 ｜ 事项 {data['item_count']} 条"
        f" ｜ 待判定 {data['pending_count']} 条 ｜ 降级 {data['degraded_count']} 条",
        f"批次号 {data['batch_id']}",
        f"会议号 {data['meeting_id']} ｜ 日期 {data['meeting_date']}"
        f" ｜ 科室 {data['dept_name'] or data['dept_code']}",
        f"音轨 {data['track_count']} 条 ｜ 错误码 {len(data['error_codes'])} 条"
        f" ｜ 耗时 {data['elapsed_ms']} ms ｜ 模型调用 {data['model_calls']} 次",
        f"是否降级 {'是' if data['degraded'] else '否'}"
        f" ｜ 漂移轨 {len(data['track_drift'])} 条 ｜ 行上限 {data['row_limit']}",
    ]
    for error in data["error_codes"]:
        lines.append(f"  [{error['code']}] {error['target']} {error['detail']}".rstrip())
    for row in data["track_drift"]:
        lines.append(
            f"  [漂移] {row.get('track', '')} {row.get('code', '')} {row.get('note', '')}".rstrip()
        )
    if data["split_hint"]:
        lines.append(data["split_hint"])
    return lines


def render_terminal_summary(summary: RunSummaryData) -> str:
    """终端摘要文本（行间以换行连接，供落文件或直接打印）。"""

    return "\n".join(render_terminal_lines(summary)) + "\n"


def write_run_summary(path: Path, summary: RunSummaryData) -> int:
    """落盘 ``run-summary.json``，返回文本行数。"""

    text = json.dumps(summary.to_dict(), ensure_ascii=False, indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return len(text.splitlines())
