"""句级分段合并与毫秒时间戳统一。

把 ASR 返回的句级分段整理成可直接当证据锚的时间轴：

* 秒 → 毫秒统一（``seconds_to_ms``）；
* 每段 ``start_ms <= end_ms``，跨段 start / end 单调不减；
* ``end < start`` 的倒挂值夹取到合法区间，并记带显式错误码的 warn；
* 相邻同说话人、同轨且间隔不超过静音阈值的短句合并；超过阈值即切分，
  静音阈值 ``gap_ms`` 可配。

时间戳夹取只保证「可核对」，不替人工判断内容 —— 被夹取的分段仍带 warn
进入运行摘要，由院办复核。
"""

from __future__ import annotations

from ..models import Segment

#: 默认静音阈值（毫秒）：间隔大于它就不合并，保留段落切分。
DEFAULT_GAP_MS = 500

# 显式错误码：warn 字符串以 ``[code]`` 开头，机器可按码过滤、人可读中文原因。
WARN_TIME_RANGE_CLAMPED = "segments_time_range_clamped"
WARN_TIME_NON_MONOTONIC = "segments_time_non_monotonic"
WARN_END_NON_MONOTONIC = "segments_end_non_monotonic"

WARN_MESSAGES = {
    WARN_TIME_RANGE_CLAMPED: "分段 end_ms < start_ms，已夹取 end_ms 至 start_ms",
    WARN_TIME_NON_MONOTONIC: "分段 start_ms 回退，已夹取到前一段起点",
    WARN_END_NON_MONOTONIC: "分段 end_ms 回退，已夹取到前一段终点",
}


def _warn(code: str, detail: str) -> str:
    """按「错误码 + 中文原因」拼一条 warn。"""

    return f"[{code}] {WARN_MESSAGES[code]}：{detail}"


def _as_ms(value: object) -> int:
    """标量 → 非负整数毫秒；异常值按 0 处理，不静默改其它字段。"""

    try:
        return max(0, int(round(float(value))))  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 0


def seconds_to_ms(seconds: float) -> int:
    """秒 → 毫秒（四舍五入）；负值夹到 0。供调用方统一入参单位。"""

    return _as_ms(float(seconds) * 1000)


def normalize_timestamps(segments: list[Segment]) -> tuple[list[Segment], list[str]]:
    """统一整数毫秒并夹取越界时间戳。

    返回 ``(规范化分段, warns)``。原分段不被原地修改；warn 按错误码区分
    倒挂夹取、起点回退、终点回退三类，便于运行摘要逐类计数。
    """

    warns: list[str] = []
    result: list[Segment] = []
    prev_start = 0
    prev_end = 0

    for segment in segments:
        raw_start = _as_ms(segment.start_ms)
        raw_end = _as_ms(segment.end_ms)
        start, end = raw_start, raw_end

        if end < start:
            warns.append(
                _warn(
                    WARN_TIME_RANGE_CLAMPED,
                    f"分段 {segment.index} end_ms={raw_end} < start_ms={raw_start}",
                )
            )
            end = start

        if start < prev_start:
            warns.append(
                _warn(
                    WARN_TIME_NON_MONOTONIC,
                    f"分段 {segment.index} start_ms={start} < 前一段 start_ms={prev_start}",
                )
            )
            start = prev_start

        if end < prev_end:
            warns.append(
                _warn(
                    WARN_END_NON_MONOTONIC,
                    f"分段 {segment.index} end_ms={end} < 前一段 end_ms={prev_end}",
                )
            )
            end = prev_end

        if end < start:
            end = start

        result.append(
            Segment(
                index=segment.index,
                start_ms=start,
                end_ms=end,
                text=segment.text,
                speaker=segment.speaker,
                track=segment.track,
            )
        )
        prev_start, prev_end = start, end

    return result, warns


def merge_segments(
    segments: list[Segment],
    gap_ms: int = DEFAULT_GAP_MS,
) -> tuple[list[Segment], list[str]]:
    """合并相邻同说话人短句，超静音阈值切分，并统一毫秒时间戳。

    ``gap_ms`` 是静音阈值（毫秒）：下一段起点与上一段终点的间隔不超过阈值
    才合并；超过阈值（含负间隔造成的重叠之外的正常停顿）就保留切分。
    跨轨、跨说话人绝不合并。返回 ``(合并后分段, warns)``，空输入返回空列表。
    """

    threshold = max(0, int(gap_ms))
    normalized, warns = normalize_timestamps(segments)

    merged: list[Segment] = []
    for segment in normalized:
        if not merged:
            merged.append(segment)
            continue

        previous = merged[-1]
        same_speaker = (previous.speaker or "") == (segment.speaker or "")
        same_track = (previous.track or "") == (segment.track or "")
        gap = segment.start_ms - previous.end_ms
        if same_speaker and same_track and gap <= threshold:
            merged[-1] = Segment(
                index=previous.index,
                start_ms=previous.start_ms,
                end_ms=max(previous.end_ms, segment.end_ms),
                text=previous.text + segment.text,
                speaker=previous.speaker,
                track=previous.track,
            )
        else:
            merged.append(segment)

    # 合并后重新编号，保证 index 与导出顺序一致。
    renumbered = [
        Segment(
            index=index,
            start_ms=item.start_ms,
            end_ms=item.end_ms,
            text=item.text,
            speaker=item.speaker,
            track=item.track,
        )
        for index, item in enumerate(merged)
    ]
    return renumbered, warns
