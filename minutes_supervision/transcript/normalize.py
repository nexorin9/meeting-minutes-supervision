"""转写正文清洗：特殊标签剔除 + 空白与全角标点归一。

FunASR 一类的转写器会把情绪 / 事件标记写成 ``<|HAPPY|>`` / ``<|BGM|>``，
这类标记是管线内部信号，不能混进纪要正文（spec.md「特殊标签清洗」）；
院办导出的正文只保留人说的话。

全角标点转半角时只动标点符号本身，不翻译、不删改中文词句，
「保留中文语义」是硬约束。归一函数供导出前调用，不改动既有导出链路。
"""

from __future__ import annotations

import re

# 完整标签：<|HAPPY|> / <|BGM:紧张|> / <| laughter |>
_COMPLETE_TAG_RE = re.compile(r"<\|.*?\|>", re.DOTALL)
# 尾巴上没闭合的残缺标签：<|SAD ……（丢弃到结尾，避免半截标记漏进正文）
_DANGLING_TAG_RE = re.compile(r"<\|.*\Z", re.DOTALL)
# 连续空白（含制表符、换行）压成单个半角空格
_WHITESPACE_RE = re.compile(r"\s+")

# 全角区 U+FF01..U+FF5E → 半角区 U+0021..U+007E，逐字符一一对应。
_FULLWIDTH_ASCII = {chr(0xFF01 + i): chr(0x21 + i) for i in range(0x5E)}

# CJK 标点里确有半角对应物的少数几个，其余（顿号、书名号、省略号等）
# 是中文特有标点，没有半角替身，保持原样以保留中文语义。
_CJK_PUNCTUATION = {
    "\u3000": " ",  # 全角空格 → 半角空格
    "\u3002": ".",  # 。 → .
    "\u3010": "[",  # 【 → [
    "\u3011": "]",  # 】 → ]
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
}

# str.translate 按 Unicode 码位查表，必须经 maketrans 转成整数键。
_PUNCTUATION_TABLE = str.maketrans({**_FULLWIDTH_ASCII, **_CJK_PUNCTUATION})


def clean_tags(text: str) -> str:
    """剔除 ``<|...|>`` 情绪 / 事件标签，保留说话内容。

    完整标签与尾部残缺标签都会清掉；中文词句本身不动。
    """

    if not text:
        return ""
    cleaned = _COMPLETE_TAG_RE.sub("", text)
    return _DANGLING_TAG_RE.sub("", cleaned)


def normalize_punctuation(text: str) -> str:
    """全角标点转半角，保留中文语义。

    全角区字符按码位平移到半角；中文特有标点（如 ``、`` / ``《》`` /
    ``……``）没有半角替身，原样保留。
    """

    if not text:
        return ""
    return text.translate(_PUNCTUATION_TABLE)


def normalize_text(text: str) -> str:
    """导出前的一次性归一：去标签 → 标点半角 → 空白压平。

    三个步骤都是逐字符的确定变换，同一段脏转写每次归一结果相同。
    """

    cleaned = clean_tags(text or "")
    normalized = normalize_punctuation(cleaned)
    return _WHITESPACE_RE.sub(" ", normalized).strip()
