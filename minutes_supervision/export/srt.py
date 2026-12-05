"""字幕导出：按分段写 ``transcript.srt``。

秒点与督办事项表里的证据秒点互相对得上：``items.tsv`` 里的 ``mm:ss``
就是这里某一条 cue 的时间码，院办按秒点回听即可核到原话。
"""

from __future__ import annotations

from ..models import Segment
from ..textutil import seconds_label

__all__ = ["format_srt", "srt_timestamp", "seconds_label", "locate_seconds"]


def srt_timestamp(milliseconds: int) -> str:
    """毫秒 → ``HH:MM:SS,mmm``。"""

    ms = max(0, int(milliseconds))
    hours = ms // 3_600_000
    minutes = (ms % 3_600_000) // 60_000
    seconds = (ms % 60_000) // 1000
    remainder = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{remainder:03d}"


def format_srt(segments: list[Segment]) -> str:
    """把分段写成 SRT 文本。"""

    lines: list[str] = []
    for index, segment in enumerate(segments, start=1):
        label = f"[{segment.speaker}] " if segment.speaker else ""
        lines.append(str(index))
        lines.append(
            f"{srt_timestamp(segment.start_ms)} --> {srt_timestamp(segment.end_ms)}"
        )
        lines.append(f"{label}{segment.text}")
        lines.append("")
    return "\n".join(lines)


def locate_seconds(srt_text: str, label: str) -> list[int]:
    """在字幕里按 ``mm:ss`` 秒点定位 cue，返回命中的序号列表。

    ``items.tsv`` 的证据秒点与这里的 cue 时间码同源：cue 的起止时间码
    ``HH:MM:SS,mmm`` 第 3~8 位就是 ``mm:ss``，院办按秒点回听即可核到原话。
    """

    found: list[int] = []
    for block in srt_text.strip().split("\n\n"):
        rows = block.splitlines()
        if len(rows) < 3 or "-->" not in rows[1]:
            continue
        start, end = (part.strip() for part in rows[1].split("-->", 1))
        if start[3:8] <= label <= end[3:8]:
            found.append(int(rows[0]))
    return found
