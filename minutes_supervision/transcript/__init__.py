"""转写归一与说话人归一（核心差异化模块 M2）。

三件事：清洗 ``<|...|>`` 情绪 / 事件标签并把全角标点归一；把句级分段合并、
统一毫秒时间戳；把匿名 ``SPK{n}`` 按轨去歧义，产出 speakers.csv 并检测
各轨时间轴漂移。产物都是确定性基线，模型不可达时仍可交付。
"""

from __future__ import annotations

from .normalize import clean_tags, normalize_punctuation, normalize_text
from .segments import (
    DEFAULT_GAP_MS,
    WARN_END_NON_MONOTONIC,
    WARN_TIME_NON_MONOTONIC,
    WARN_TIME_RANGE_CLAMPED,
    WARN_MESSAGES,
    merge_segments,
    normalize_timestamps,
    seconds_to_ms,
)
from .speakers import (
    DEFAULT_TOLERANCE_SEC,
    DRIFT_NOTE,
    MISSING_SPEAKER_LABEL,
    SPEAKER_CSV_HEADER,
    WARN_SPEAKER_DRIFT,
    WARN_SPEAKER_MISSING,
    SpeakerRow,
    DriftRow,
    build_speakers,
    detect_drift,
    render_speakers_csv,
)

__all__ = [
    "clean_tags",
    "normalize_punctuation",
    "normalize_text",
    "DEFAULT_GAP_MS",
    "WARN_TIME_RANGE_CLAMPED",
    "WARN_TIME_NON_MONOTONIC",
    "WARN_END_NON_MONOTONIC",
    "WARN_MESSAGES",
    "merge_segments",
    "normalize_timestamps",
    "seconds_to_ms",
    "MISSING_SPEAKER_LABEL",
    "DEFAULT_TOLERANCE_SEC",
    "DRIFT_NOTE",
    "SPEAKER_CSV_HEADER",
    "WARN_SPEAKER_MISSING",
    "WARN_SPEAKER_DRIFT",
    "SpeakerRow",
    "DriftRow",
    "build_speakers",
    "render_speakers_csv",
    "detect_drift",
]
