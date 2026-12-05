"""R2 证据可定位：秒点区间合法 + 原话能在转写中原样定位。

每条督办事项都要能一键回听：``0 ≤ evidence_start_ms < evidence_end_ms ≤ 音频时长``，
且 ``evidence_text`` 能在转写正文里原样搜到。定位不到就标「证据不可定位」——
一条查不到原话的事项不该被督办到科室头上。

四项区间校验：起点非负、终点大于起点、不越音频时长、批内顺序单调。
模型给出的字符区间与实际命中位置偏差超过阈值时只记 warn，不阻断导出。

``build_index`` / ``locate_quote`` / ``check_evidence`` 原有位置参数保持不变，
新增能力全部走仅关键字参数，既有调用方无需改动。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..models import (
    ISSUE_EVIDENCE_NOT_FOUND,
    ISSUE_EVIDENCE_RANGE_INVALID,
    Item,
    Segment,
)

#: 字符区间偏差 warn：命中了原话，但模型给的区间不可靠，交人工核对。
WARN_EVIDENCE_OFFSET = "证据定位偏差超阈值（warn）"

#: 偏差阈值（字符）。归一转写正文与模型输入同源，正常应完全一致。
EVIDENCE_OFFSET_TOLERANCE = 2


@dataclass
class TranscriptIndex:
    """转写正文索引：正文 + 每段在正文中的字符区间 + 定位告警。"""

    text: str
    spans: list[tuple[int, int, Segment]]
    warnings: list[str] = field(default_factory=list)


def build_index(segments: list[Segment]) -> TranscriptIndex:
    """把分段拼成正文，并记录每段的字符区间。"""

    parts: list[str] = []
    spans: list[tuple[int, int, Segment]] = []
    cursor = 0
    for segment in segments:
        piece = segment.text
        start = cursor
        parts.append(piece)
        cursor += len(piece)
        spans.append((start, cursor, segment))
    return TranscriptIndex(text="".join(parts), spans=spans)


def locate_quote(index: TranscriptIndex, quote: str) -> tuple[int, int, Segment] | None:
    """在正文中原样定位原话，返回 ``(起始字符, 结束字符, 所在分段)``。"""

    needle = (quote or "").strip()
    if not needle:
        return None
    position = index.text.find(needle)
    if position < 0:
        return None
    end = position + len(needle)
    for start, stop, segment in index.spans:
        if start <= position and end <= stop:
            return position, end, segment
    return None


def _add_issue(item: Item, code: str) -> None:
    """幂等写入问题码。"""

    if code not in item.issues:
        item.issues.append(code)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def evidence_warnings(items: list[Item]) -> list[str]:
    """收集运行摘要用的定位偏差 warn（不阻断导出）。"""

    return [
        f"{item.item_no}：{WARN_EVIDENCE_OFFSET}"
        for item in items
        if WARN_EVIDENCE_OFFSET in item.issues
    ]


def check_evidence(
    item: Item,
    index: TranscriptIndex,
    duration_ms: int | None = None,
    *,
    expected_char_range: tuple[int, int] | list[int] | None = None,
    previous_start_ms: int | None = None,
) -> Item:
    """校验证据秒点并回填空缺区间。

    原话命中后返回字符区间；模型没给秒点时用命中分段的秒点回填。
    四项校验任一失败即 ``ISSUE_EVIDENCE_RANGE_INVALID`` 并转人工；
    字符区间偏差只记 :data:`WARN_EVIDENCE_OFFSET`，不影响 needs_review。
    """

    located = locate_quote(index, item.evidence_text)
    if located is None:
        _add_issue(item, ISSUE_EVIDENCE_NOT_FOUND)
        item.needs_review = True
        return item

    char_start, char_end, segment = located
    if item.evidence_start_ms is None or item.evidence_end_ms is None:
        item.evidence_start_ms = segment.start_ms
        item.evidence_end_ms = segment.end_ms
    if item.speaker_label is None:
        item.speaker_label = segment.speaker

    start = _as_int(item.evidence_start_ms)
    end = _as_int(item.evidence_end_ms)
    invalid = start is None or end is None or start < 0 or end <= start
    if duration_ms is not None and end is not None and end > duration_ms:
        invalid = True
    if previous_start_ms is not None and start is not None and start < previous_start_ms:
        invalid = True
    if invalid:
        _add_issue(item, ISSUE_EVIDENCE_RANGE_INVALID)
        item.needs_review = True

    if expected_char_range is not None and len(expected_char_range) == 2:
        expected_start = _as_int(expected_char_range[0])
        expected_end = _as_int(expected_char_range[1])
        # [0, 0] 是上游占位写法，不是可信区间，不据此记 warn。
        if (
            expected_start is not None
            and expected_end is not None
            and expected_end > expected_start
            and (
                abs(expected_start - char_start) > EVIDENCE_OFFSET_TOLERANCE
                or abs(expected_end - char_end) > EVIDENCE_OFFSET_TOLERANCE
            )
        ):
            _add_issue(item, WARN_EVIDENCE_OFFSET)
            index.warnings.append(
                f"{item.item_no or '无编号'}：原话字符区间 "
                f"({expected_start}, {expected_end}) 与实际 ({char_start}, {char_end}) 偏差超阈值"
            )

    return item
