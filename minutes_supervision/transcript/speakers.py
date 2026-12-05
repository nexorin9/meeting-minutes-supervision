"""说话人归一：``SPK{n}`` 跨轨去歧义 + speakers.csv + 漂移告警。

源 ASR 只给录音内匿名编号；这里的编号是岗位归位的输入（spec.md R5），
必须先去歧义再交院办核对：

* 同一编号出现在多条轨上 → 用轨名做前缀，形如 ``SPK2@cam1``；只出现在一条轨
  上则保持原编号，避免给单轨会议平白加后缀。
* 编号缺失不静默丢弃：标为「未标注」并在备注里记显式错误码。
* 各轨首句时间与 ``offset_sec`` 声明偏差超 ±2 s 容差 → 运行摘要标红该轨，
  并降级为「分轨标注」。「标红」只写语义 tone 名，色值由 tokens.py 解析，
  本模块不写裸色值。
"""

from __future__ import annotations

import csv
import io
from dataclasses import asdict, dataclass
from typing import Any

from ..layout import TONE_WARNING
from ..models import Segment
from .segments import normalize_timestamps

#: 编号缺失时的占位标签（只标事实，不猜身份）。
MISSING_SPEAKER_LABEL = "未标注"
#: 轨名为空时的占位符，避免出现 ``SPK1@`` 这种空前缀。
UNKNOWN_TRACK = "unknown"

# 显式错误码：写进 csv 备注 / 漂移行的 code 字段。
WARN_SPEAKER_MISSING = "speakers_missing_label"
WARN_SPEAKER_DRIFT = "speakers_drift_exceeded"

#: 漂移降级标记（产品语义，不写姓名、不判身份）。
DRIFT_NOTE = "分轨标注"
#: 漂移判定容差（秒），由 detect_drift 的 tolerance_sec 覆盖。
DEFAULT_TOLERANCE_SEC = 2.0

#: speakers.csv 列顺序：编号 / 起止 / 时长 / 占比 / 所在轨 / 备注。
SPEAKER_CSV_HEADER = (
    "说话人编号",
    "起始时间(ms)",
    "结束时间(ms)",
    "发言时长(ms)",
    "发言时长占比",
    "所在轨",
    "备注",
)


@dataclass
class SpeakerRow:
    """speakers.csv 一行：一个（说话人编号，轨）组合的发言汇总。"""

    speaker: str
    start_ms: int
    end_ms: int
    duration_ms: int
    share: float
    track: str
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        """导出为普通字典，占比保留四位小数，便于对账。"""

        return {
            "speaker": self.speaker,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration_ms": self.duration_ms,
            "share": round(self.share, 4),
            "track": self.track,
            "note": self.note,
        }


@dataclass
class DriftRow:
    """一条漂移告警：偏差超容差的轨及其降级标记。"""

    track: str
    first_ms: int
    expected_ms: int
    delta_sec: float
    code: str
    note: str
    tone: str

    def to_dict(self) -> dict[str, Any]:
        """导出为普通字典，供运行摘要逐条渲染。"""

        return asdict(self)


def _track_token(track: str | None) -> str:
    """轨名占位：空轨名统一替换为 unknown。"""

    return (track or "").strip() or UNKNOWN_TRACK


def _label(segment: Segment) -> str:
    """原始编号占位：缺号统一替换为未标注。"""

    return (segment.speaker or "").strip() or MISSING_SPEAKER_LABEL


def build_speakers(segments: list[Segment]) -> list[dict]:
    """汇总各说话人在各轨的发言，产出 speakers.csv 的数据行。

    同一编号跨轨出现时按轨名加后缀去歧义；单轨会议保持原编号。
    ``share`` 是该（编号，轨）发言时长占全批总发言时长的比例（0~1）。
    空输入返回空列表；编号缺失的行带 ``speakers_missing_label`` 备注。
    """

    normalized, _warns = normalize_timestamps(segments)
    if not normalized:
        return []

    labels = [_label(segment) for segment in normalized]
    tracks = [_track_token(segment.track) for segment in normalized]

    # 一个编号出现在几条轨上 —— 决定要不要加 @track 后缀。
    label_tracks: dict[str, set[str]] = {}
    for label, track in zip(labels, tracks):
        label_tracks.setdefault(label, set()).add(track)

    groups: dict[tuple[str, str], list[Segment]] = {}
    for label, track, segment in zip(labels, tracks, normalized):
        groups.setdefault((label, track), []).append(segment)

    total_ms = sum(max(0, segment.end_ms - segment.start_ms) for segment in normalized)

    rows: list[SpeakerRow] = []
    for (label, track), group in groups.items():
        duration_ms = sum(max(0, segment.end_ms - segment.start_ms) for segment in group)
        display = f"{label}@{track}" if len(label_tracks[label]) > 1 else label
        note = ""
        if label == MISSING_SPEAKER_LABEL:
            note = f"[{WARN_SPEAKER_MISSING}] 编号缺失，需院办核对参会人"
        rows.append(
            SpeakerRow(
                speaker=display,
                start_ms=min(segment.start_ms for segment in group),
                end_ms=max(segment.end_ms for segment in group),
                duration_ms=duration_ms,
                share=duration_ms / total_ms if total_ms else 0.0,
                track=track,
                note=note,
            )
        )

    # 按起始时间排序，院办核对时跟字幕顺序一致。
    rows.sort(key=lambda row: (row.start_ms, row.speaker))
    return [row.to_dict() for row in rows]


def render_speakers_csv(rows: list[dict]) -> str:
    """把 build_speakers 的行渲染成 speakers.csv 文本（UTF-8 字符串）。

    占比写成一位小数的百分数；备注列保留显式错误码，便于院办逐条核对。
    """

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(SPEAKER_CSV_HEADER)
    for row in rows:
        share = float(row.get("share") or 0.0)
        writer.writerow(
            [
                row.get("speaker", ""),
                int(row.get("start_ms") or 0),
                int(row.get("end_ms") or 0),
                int(row.get("duration_ms") or 0),
                f"{share * 100:.1f}%",
                row.get("track", ""),
                row.get("note", ""),
            ]
        )
    return buffer.getvalue()


def detect_drift(
    segments: list[Segment],
    offsets: dict[str, float],
    tolerance_sec: float = DEFAULT_TOLERANCE_SEC,
) -> list[dict]:
    """检测各轨首句相对 ``offset_sec`` 声明的时间漂移。

    偏差绝对值超 ``tolerance_sec``（默认 ±2 s）即返回一条告警：标红该轨
    （``tone`` 取语义 tone 名 ``warning``），并标记「分轨标注」。偏差在容差
    内或轨内没有分段的，不产生告警。
    """

    tolerance = max(0.0, float(tolerance_sec))
    normalized, _warns = normalize_timestamps(segments)

    first_ms_by_track: dict[str, int] = {}
    for segment in normalized:
        track = _track_token(segment.track)
        first_ms = first_ms_by_track.get(track)
        if first_ms is None or segment.start_ms < first_ms:
            first_ms_by_track[track] = segment.start_ms

    rows: list[DriftRow] = []
    for track, first_ms in sorted(first_ms_by_track.items()):
        declared = float(offsets.get(track, 0.0) or 0.0)
        expected_ms = int(round(declared * 1000))
        delta_sec = (first_ms - expected_ms) / 1000.0
        if abs(delta_sec) > tolerance + 1e-9:
            rows.append(
                DriftRow(
                    track=track,
                    first_ms=first_ms,
                    expected_ms=expected_ms,
                    delta_sec=round(delta_sec, 3),
                    code=WARN_SPEAKER_DRIFT,
                    note=DRIFT_NOTE,
                    tone=TONE_WARNING,
                )
            )
    return [row.to_dict() for row in rows]
