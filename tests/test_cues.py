"""录音内称呼线索归位边界测试（任务 27）。

四类用例各一条核心断言：职务称呼命中 / 科室指代命中 / 线索矛盾 /
线索与岗位表冲突。线索只记类型与出处秒点，不保存姓氏。
"""

from __future__ import annotations

from minutes_supervision.models import RosterEntry, Segment
from minutes_supervision.roles import (
    CUE_DEPT,
    CUE_ORG,
    CUE_TITLE,
    CUE_UNMATCHED,
    ROLE_AMBIGUOUS,
    ROLE_BOUND,
    map_cues,
)

ROSTER = [
    RosterEntry(role="设备科主任", participant="傅昶", seat="主录", dept="设备科"),
    RosterEntry(role="医务科", participant="陆则民", seat="补录", dept="医务科"),
]


def _seg(index: int, start_ms: int, text: str, speaker: str = "SPK1") -> Segment:
    """构造一条带出处秒点的转写分段。"""

    return Segment(
        index=index,
        start_ms=start_ms,
        end_ms=start_ms + 1000,
        text=text,
        speaker=speaker,
        track="主录",
    )


def test_title_cue_hits_roster_with_second_point():
    """职务称呼：「张主任」命中设备科主任候选，记出处秒点，不留姓氏。"""

    result = map_cues([_seg(0, 1200, "张主任先把设备巡检表报一下")], ROSTER)

    assert len(result.matches) == 1
    match = result.matches[0]
    assert match.code == ROLE_BOUND and not match.ambiguous
    assert [(c.role, c.cue_ms, c.cue_kind) for c in match.candidates] == [
        ("设备科主任", 1200, CUE_TITLE)
    ]
    assert "张" not in str([c.to_dict() for c in match.candidates])


def test_department_reference_cue_hits_roster():
    """科室指代：「科里那边」借上文「设备科那块」消解，命中候选并记秒点。"""

    segments = [
        _seg(0, 0, "设备科那块先说"),
        _seg(1, 1000, "科里那边负责巡检表"),
    ]
    result = map_cues(segments, ROSTER)

    dept_candidates = [
        candidate
        for match in result.matches
        for candidate in match.candidates
        if candidate.cue_kind == CUE_DEPT
    ]
    assert len(dept_candidates) == 1
    assert dept_candidates[0].role == "设备科主任"
    assert dept_candidates[0].cue_ms == 1000

    org_candidates = [
        candidate
        for match in result.matches
        for candidate in match.candidates
        if candidate.cue_kind == CUE_ORG
    ]
    assert [candidate.role for candidate in org_candidates] == ["设备科主任"]


def test_conflicting_cues_are_parallel_not_chosen():
    """线索矛盾：同一编号既被称主任又被指医务科，并列候选标歧义不择一。"""

    segments = [
        _seg(0, 0, "张主任先说"),
        _seg(1, 1000, "医务科那块补充"),
    ]
    result = map_cues(segments, ROSTER)

    assert len(result.matches) == 1
    match = result.matches[0]
    assert match.ambiguous is True and match.code == ROLE_AMBIGUOUS
    assert {c.role for c in match.candidates} == {"设备科主任", "医务科"}
    assert result.review == []


def test_cue_conflicting_with_roster_goes_to_review_only():
    """线索与岗位表冲突：岗位表没有「总务科」，线索单独命中只进待核清单。"""

    result = map_cues([_seg(0, 3000, "总务科那块补一句")], ROSTER)

    assert result.matches == []
    assert len(result.review) == 1
    assert result.review[0].code == CUE_UNMATCHED
    assert result.review[0].cue.token == "总务科"
    assert result.review[0].cue.start_ms == 3000
