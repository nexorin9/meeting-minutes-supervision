"""说话人归一边界测试：跨轨同编号 / 编号缺失 / 单轨单人 / 漂移超容差。

每类边界各有一条核心断言，另加一条 speakers.csv 表头断言。
"""

from __future__ import annotations

import pytest

from minutes_supervision.layout import TONE_WARNING
from minutes_supervision.models import Segment
from minutes_supervision.transcript import (
    DRIFT_NOTE,
    MISSING_SPEAKER_LABEL,
    SPEAKER_CSV_HEADER,
    WARN_SPEAKER_MISSING,
    build_speakers,
    detect_drift,
    render_speakers_csv,
)


def test_same_label_on_different_tracks_is_disambiguated():
    """同一 SPK2 出现在两条轨上，按轨名加前缀去歧义。"""

    segments = [
        Segment(index=0, start_ms=0, end_ms=1000, text="甲", speaker="SPK2", track="cam1"),
        Segment(index=1, start_ms=1000, end_ms=2000, text="乙", speaker="SPK2", track="cam2"),
    ]
    rows = build_speakers(segments)
    assert {row["speaker"] for row in rows} == {"SPK2@cam1", "SPK2@cam2"}


def test_missing_speaker_label_is_flagged_not_dropped():
    """编号缺失不静默丢弃，标未标注并记显式错误码。"""

    rows = build_speakers([Segment(index=0, start_ms=0, end_ms=1000, text="无人", speaker=None, track="cam1")])
    assert rows[0]["speaker"] == MISSING_SPEAKER_LABEL
    assert WARN_SPEAKER_MISSING in rows[0]["note"]


def test_single_track_single_speaker_has_full_share():
    """单轨单人只有一行，编号不加后缀，时长占比为 1。"""

    segments = [
        Segment(index=0, start_ms=0, end_ms=1000, text="甲", speaker="SPK1", track="cam1"),
        Segment(index=1, start_ms=1000, end_ms=2000, text="乙", speaker="SPK1", track="cam1"),
    ]
    rows = build_speakers(segments)
    assert len(rows) == 1 and rows[0]["speaker"] == "SPK1"
    assert rows[0]["share"] == pytest.approx(1.0)


def test_drift_beyond_tolerance_is_flagged_and_downgraded():
    """首句比 offset_sec 晚 2.5 s，超 ±2 s 容差：标红该轨并标分轨标注。"""

    segments = [
        Segment(index=0, start_ms=0, end_ms=1000, text="甲", speaker="SPK1", track="cam1"),
        Segment(index=1, start_ms=2500, end_ms=3500, text="乙", speaker="SPK2", track="cam2"),
    ]
    drifts = detect_drift(segments, offsets={"cam1": 0.0, "cam2": 0.0})
    assert len(drifts) == 1
    assert drifts[0]["track"] == "cam2"
    assert drifts[0]["tone"] == TONE_WARNING
    assert drifts[0]["note"] == DRIFT_NOTE


def test_speakers_csv_has_required_columns():
    """speakers.csv 表头覆盖编号 / 起止 / 时长 / 占比 / 所在轨 / 备注。"""

    rows = build_speakers([Segment(index=0, start_ms=0, end_ms=1000, text="甲", speaker="SPK1", track="cam1")])
    assert render_speakers_csv(rows).splitlines()[0] == ",".join(SPEAKER_CSV_HEADER)
