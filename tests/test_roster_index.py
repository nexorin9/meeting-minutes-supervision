"""任务 25：名册与别名索引的四类断言。"""

from __future__ import annotations

import pytest

from minutes_supervision.models import RosterEntry
from minutes_supervision.terms.roster import (
    AMBIGUOUS,
    EMPTY_ROSTER,
    RESOLVED,
    RosterIndexError,
    build_index,
    resolve,
)


def test_plain_alias_resolves_to_entity() -> None:
    """普通别名：别名、姓名与规范名都归到同一实体；近似命中带分值。"""

    index = build_index(
        [RosterEntry(role="医务科", participant="王明")],
        {"医务科": ["医政科"]},
    )
    result = resolve("医政科", index)
    assert result.kind == RESOLVED
    assert result.entity_id == "R0001"
    assert result.canonical == "医务科"
    assert resolve("王明", index).entity_id == "R0001"

    fuzzy_index = build_index([RosterEntry(role="医疗质量管理科", participant="邵彧")])
    fuzzy = resolve("医疗质量管路科", fuzzy_index)
    assert fuzzy.kind == RESOLVED
    assert fuzzy.score >= 0.85


def test_conflicting_alias_is_ambiguous() -> None:
    """别名冲突：同一别名指向两个不同实体，标歧义、不自动落任一实体。"""

    index = build_index(
        [
            RosterEntry(role="医务科", participant="王明"),
            RosterEntry(role="医疗质量管理科", participant="李明"),
        ],
        {"医务科": ["王主任"], "医疗质量管理科": ["王主任"]},
    )
    result = resolve("王主任", index)
    assert result.kind == AMBIGUOUS
    assert result.entity_id is None
    assert set(result.candidates) == {"医务科·王明", "医疗质量管理科·李明"}
    assert result.needs_review
    assert index.is_ambiguous("王主任")


def test_same_name_different_people_is_ambiguous() -> None:
    """同名不同人：两条岗位表同名不同人，归一时只进待核表。"""

    index = build_index(
        [
            RosterEntry(role="医务科", participant="王明", dept="医务科"),
            RosterEntry(role="医务科", participant="李明", dept="医务科"),
        ]
    )
    result = resolve("医务科", index)
    assert result.kind == AMBIGUOUS
    assert result.entity_id is None
    assert len(result.candidates) == 2  # 两个同名岗位，不能合并成一人


def test_empty_roster_degrades_everything() -> None:
    """空名册：整体降级为全部进待核表，并在运行摘要可见的 warnings 标出。"""

    index = build_index([], None)
    assert index.empty
    assert any("空名册" in warning for warning in index.warnings)
    result = resolve("王明", index)
    assert result.kind == EMPTY_ROSTER
    assert result.needs_review


def test_invalid_alias_table_has_error_code() -> None:
    """别名表格式错误给出机器可读错误码，不静默忽略。"""

    with pytest.raises(RosterIndexError) as excinfo:
        build_index([RosterEntry(role="医务科")], {"医务科": 42})  # type: ignore[dict-item]
    assert excinfo.value.code == "alias_format_invalid"
