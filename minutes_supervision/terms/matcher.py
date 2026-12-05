"""专名三态匹配器：精确命中 / 编辑距离近似 / 未命中。

判定算子见 spec.md 规则表 R6：专名须命中院内名册；未命中 / 同音近似进
待核表。本模块只做字符串层面的三态判定，不替业务绑定实体——同名不同人的
消歧交给 :mod:`minutes_supervision.terms.roster`，宁可进待核表也不猜错人。

两条不变量：

* **原词不改写**：归一化只用于比较，原词原样保留在 MatchResult.matched，
  便于待核表呈现给人工核对；
* **不模糊放行**：近似分低于阈值一律落未命中，不做「差不多就算命中」。

近似命中给相似度分值（0~1）供人工判断，阈值可配（默认 0.85）。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable

from rapidfuzz import fuzz

# --- 三态与错误码 --------------------------------------------------------

KIND_EXACT = "exact"
KIND_FUZZY = "fuzzy"
KIND_MISS = "miss"
ALL_KINDS = (KIND_EXACT, KIND_FUZZY, KIND_MISS)

#: 默认近似阈值：低于此分一律未命中。
DEFAULT_THRESHOLD = 0.85

ERR_THRESHOLD_INVALID = "threshold_invalid"

#: 职务后缀噪声：归一化比较时剥掉，原词不变。
#: 只剥一层，且剥完不得为空，避免「副主任」整词被抹成空串。
ROLE_SUFFIXES: tuple[str, ...] = (
    "主任医师",
    "副主任医师",
    "副主任",
    "主任",
    "副总",
    "院长",
    "副院长",
    "局长",
    "副局长",
    "处长",
    "副处长",
    "科长",
    "副科长",
    "所长",
    "副所长",
    "校长",
    "副校长",
    "书记",
    "护士长",
    "大夫",
    "医生",
    "医师",
    "老师",
    "教授",
    "同志",
)


class MatchError(ValueError):
    """匹配器入参非法。``code`` 是可核对的机器可读错误码。"""

    def __init__(self, detail: str, code: str = ERR_THRESHOLD_INVALID) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {detail}")


@dataclass(frozen=True)
class MatchResult:
    """三态判定结果。

    ``kind`` 取 ``exact`` / ``fuzzy`` / ``miss``；``score`` 为相似度（精确
    命中为 1.0，未命中为最佳候选分，恒 < 阈值）；``matched`` 是命中项的
    **原词**（非归一化形），未命中时为 ``None``。
    """

    kind: str
    score: float
    matched: str | None = None

    @property
    def is_hit(self) -> bool:
        """是否命中（精确或近似都算命中）。"""
        return self.kind in (KIND_EXACT, KIND_FUZZY)

    def to_dict(self) -> dict[str, object]:
        """供运行摘要 / 审计落 JSON。"""
        return {"kind": self.kind, "score": self.score, "matched": self.matched}


def normalize_term(text: str) -> str:
    """术语归一化：全角折叠、去空白、剥职务后缀噪声。

    NFKC 把全角标点与全角字母数字折成半角，再去所有空白（含全角空格）与
    标点，最后剥一层职务后缀。剥完为空时回退到未剥后缀的结果，避免「主任」
    这类整词噪声被抹成空串后误命中。归一化只用于比较，不改写调用方的原词。
    """

    folded = unicodedata.normalize("NFKC", text)
    cleaned = "".join(
        char
        for char in folded
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )
    for suffix in ROLE_SUFFIXES:
        if len(cleaned) > len(suffix) and cleaned.endswith(suffix):
            stripped = cleaned[: -len(suffix)]
            return stripped if stripped else cleaned
    return cleaned


def match_term(word: str, names: Iterable[str], threshold: float = DEFAULT_THRESHOLD) -> MatchResult:
    """对 ``word`` 与候选词表做三态判定。

    精确命中优先：归一化后逐字相等即返回 ``kind=exact, score=1.0``；否则
    用 rapidfuzz 取最佳编辑距离相似度，达到 ``threshold`` 才返回 ``fuzzy``
    并附分值，低于阈值（含空词）一律 ``miss``，不做模糊放行。

    同名不同人（候选表里出现重复词）时不在此处消歧：匹配器只判定字符串
    命中并返回该词原词，实体绑定由名册索引层负责。

    :raises MatchError: ``threshold`` 不在 ``(0, 1]`` 内（错误码
        ``threshold_invalid``）。
    """

    if not 0.0 < threshold <= 1.0:
        raise MatchError(f"近似阈值须在 (0, 1] 内，收到 {threshold!r}")

    target = normalize_term(word)
    best_name: str | None = None
    best_score = 0.0
    for name in names:
        candidate = normalize_term(name)
        if not candidate:
            continue
        # 精确命中：归一化后相等，直接返回，原词作 matched。
        if candidate == target and target:
            return MatchResult(KIND_EXACT, 1.0, name)
        score = fuzz.ratio(target, candidate) / 100.0
        if score > best_score:
            best_name, best_score = name, score

    if not target:
        return MatchResult(KIND_MISS, 0.0, None)
    if best_score >= threshold:
        return MatchResult(KIND_FUZZY, round(best_score, 4), best_name)
    return MatchResult(KIND_MISS, round(best_score, 4), None)
