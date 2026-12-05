"""任务 7：专名三态匹配器的四类断言。"""

from __future__ import annotations

import pytest

from minutes_supervision.terms.matcher import (
    KIND_EXACT,
    KIND_FUZZY,
    KIND_MISS,
    MatchError,
    match_term,
    normalize_term,
)


def test_exact_hit_after_normalization() -> None:
    """精确命中：全角空格/标点与职务后缀归一后逐字相等，matched 保留原词。"""

    result = match_term("王　明，主任", ["王明"])
    assert result.kind == KIND_EXACT
    assert result.score == 1.0
    assert result.matched == "王明"
    assert normalize_term("王　明，主任") == "王明"


def test_fuzzy_hit_carries_score() -> None:
    """近似命中：编辑距离达阈值，返回 fuzzy 与相似度分值供人工判断。"""

    result = match_term("医疗质量管路科", ["医疗质量管理科"], threshold=0.85)
    assert result.kind == KIND_FUZZY
    assert 0.85 <= result.score < 1.0
    assert result.matched == "医疗质量管理科"


def test_miss_below_threshold() -> None:
    """未命中：低于阈值一律 miss，不模糊放行；阈值可配。"""

    miss = match_term("邵彧", ["医务科", "护理部"])
    assert miss.kind == KIND_MISS
    assert miss.matched is None
    assert miss.score < 0.85

    # 同一组词把阈值抬高，近似也落未命中（不做「差不多就算命中」）。
    raised = match_term("医疗质量管路科", ["医疗质量管理科"], threshold=0.9)
    assert raised.kind == KIND_MISS

    with pytest.raises(MatchError) as excinfo:
        match_term("王明", ["王明"], threshold=0)
    assert excinfo.value.code == "threshold_invalid"


def test_same_name_different_person() -> None:
    """同名不同人：匹配器只判字符串命中、不绑定实体，消歧交名册索引层。"""

    # 候选表里两个实体都叫「王明」；此处只判定词形精确命中，返回该词原词。
    result = match_term("王明", ["王明", "王明"])
    assert result.kind == KIND_EXACT
    assert result.matched == "王明"
    assert result.is_hit
