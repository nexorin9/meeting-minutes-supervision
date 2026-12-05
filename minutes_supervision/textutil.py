"""中文显示宽度与定宽排版工具。

终端表与导出表都按**显示宽度**对齐（一个汉字占两列，取自
``tokens.CJK_COLUMN_WIDTH``），数值列右对齐。放在包根是为了让 ``ui/``
与 ``export/`` 共用同一套宽度算法，不各写一份。
"""

from __future__ import annotations

import unicodedata

from .tokens import CJK_COLUMN_WIDTH

#: 东亚宽字符集合：这些字符占两列。
_WIDE_CHARS = frozenset({"W", "F"})


def display_width(text: str) -> int:
    """按显示宽度计算字符串长度（汉字与全角算两列）。"""

    width = 0
    for char in text:
        if unicodedata.east_asian_width(char) in _WIDE_CHARS:
            width += CJK_COLUMN_WIDTH
        elif unicodedata.combining(char):
            continue
        else:
            width += 1
    return width


def truncate(text: str, width: int) -> str:
    """超宽截断并补省略号；原词不改写，完整原词留在待核表里。"""

    if display_width(text) <= width:
        return text
    out = ""
    used = 0
    for char in text:
        char_width = CJK_COLUMN_WIDTH if unicodedata.east_asian_width(char) in _WIDE_CHARS else 1
        if used + char_width > width - 1:
            break
        out += char
        used += char_width
    return out + "…"


def pad(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐到固定列宽；数值列右对齐。"""

    filler = " " * max(0, width - display_width(text))
    return filler + text if align == "right" else text + filler


def seconds_label(milliseconds: int | None) -> str:
    """毫秒 → ``mm:ss``（督办事项表里的回听秒点列）。"""

    if milliseconds is None:
        return "--:--"
    total = max(0, int(milliseconds)) // 1000
    return f"{total // 60:02d}:{total % 60:02d}"
