"""转写归一边界测试：脏标签 / 越界时间戳 / 空分段 / 全角标点。

每一类边界各有一条核心断言，另加一条分段合并与静音切分的规则断言。
"""

from __future__ import annotations

from minutes_supervision.models import Segment
from minutes_supervision.transcript import (
    WARN_TIME_RANGE_CLAMPED,
    clean_tags,
    merge_segments,
    normalize_punctuation,
    normalize_text,
)


def test_dirty_tags_are_removed_from_transcript_body():
    """情绪 / 事件标签不进纪要正文，中文内容原样保留。"""

    dirty = "各位好<|HAPPY|>今天开会<|BGM:紧张|>请大家发言。"
    assert clean_tags(dirty) == "各位好今天开会请大家发言。"
    assert "<|" not in normalize_text(dirty)


def test_inverted_timestamps_are_clamped_and_warned():
    """end < start 夹取到单调区间，并记带显式错误码的 warn。"""

    segments = [Segment(index=0, start_ms=5000, end_ms=3000, text="倒挂", speaker="SPK1", track="cam1")]
    merged, warns = merge_segments(segments)
    assert merged[0].start_ms == merged[0].end_ms == 5000
    assert any(WARN_TIME_RANGE_CLAMPED in warn for warn in warns)


def test_empty_segments_return_empty_result():
    """空输入不报错，返回空分段与空告警。"""

    assert merge_segments([]) == ([], [])


def test_fullwidth_punctuation_is_halfwidth_without_losing_chinese():
    """全角标点转半角，中文词句本身不变。"""

    fullwidth = "会议，。！？：；（）结束"
    assert normalize_punctuation(fullwidth) == "会议,.!?:;()结束"
    assert "会议" in normalize_text(fullwidth)


def test_merge_short_adjacent_segments_but_split_on_silence():
    """相邻同轨同人短句合并，超静音阈值与跨轨处切分。"""

    segments = [
        Segment(index=0, start_ms=0, end_ms=1000, text="第一句", speaker="SPK1", track="cam1"),
        Segment(index=1, start_ms=1100, end_ms=2000, text="第二句", speaker="SPK1", track="cam1"),
        Segment(index=2, start_ms=5000, end_ms=6000, text="第三句", speaker="SPK1", track="cam1"),
        Segment(index=3, start_ms=6100, end_ms=7000, text="别轨", speaker="SPK1", track="cam2"),
    ]
    merged, _warns = merge_segments(segments, gap_ms=500)
    assert len(merged) == 3
    assert merged[0].text == "第一句第二句"
    assert merged[1].text == "第三句"
