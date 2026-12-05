"""岗位表 → 说话人候选绑定边界测试（任务 8）。

四类用例各一条核心断言：单轨一号 / 多轨一号 / 一人多岗 / 无人应答。
只验候选与歧义标记，不验姓名——姓名在映射层根本不出现。
"""

from __future__ import annotations

from minutes_supervision.models import RosterEntry, Segment
from minutes_supervision.roles import (
    ROLE_AMBIGUOUS,
    ROLE_BOUND,
    ROLE_SILENT,
    map_speakers,
)


def _seg(index: int, text: str, speaker: str, track: str, start_ms: int = 0) -> Segment:
    """构造一条带匿名编号与轨名的转写分段。"""

    return Segment(
        index=index,
        start_ms=start_ms,
        end_ms=start_ms + 1000,
        text=text,
        speaker=speaker,
        track=track,
    )


def test_single_track_single_speaker_binds_directly():
    """单轨一号：唯一候选直接绑定，不标歧义。"""

    roster = [RosterEntry(role="院办秘书", participant="沈亦然", seat="主录", dept="院办")]
    matches = map_speakers([_seg(0, "请核对纪要", "SPK1", "主录")], roster, {"主录": 0.0})

    assert len(matches) == 1
    match = matches[0]
    assert match.code == ROLE_BOUND and not match.ambiguous
    assert [(c.role, c.participant_ref) for c in match.candidates] == [("院办秘书", "P01")]
    assert match.confirmed is False


def test_same_index_on_multiple_tracks_is_one_speaker():
    """多轨一号：同一匿名编号跨轨出现按同一人聚合，不产生重复候选。"""

    roster = [RosterEntry(role="院办秘书", participant="沈亦然", seat="主录", dept="院办")]
    segments = [
        _seg(0, "请核对纪要", "SPK1", "第一会议室 主录", 0),
        _seg(1, "补一句", "SPK1", "旁听席 补录", 2500),
    ]
    matches = map_speakers(
        segments,
        roster,
        {"第一会议室 主录": 0.0, "旁听席 补录": 2.5},
    )

    by_speaker = [match for match in matches if match.speaker == "SPK1"]
    assert len(by_speaker) == 1
    assert not by_speaker[0].ambiguous
    assert [c.role for c in by_speaker[0].candidates] == ["院办秘书"]


def test_one_participant_with_multiple_roles_lists_all_candidates():
    """一人多岗：同一参会人占两个岗位时并列候选并标歧义，不取第一个。"""

    roster = [
        RosterEntry(role="院办秘书", participant="沈亦然", seat="主录", dept="院办"),
        RosterEntry(role="医务科", participant="沈亦然", seat="主录", dept="医务科"),
    ]
    matches = map_speakers([_seg(0, "请核对纪要", "SPK1", "主录")], roster, {"主录": 0.0})

    match = matches[0]
    assert match.ambiguous is True and match.code == ROLE_AMBIGUOUS
    assert [c.role for c in match.candidates] == ["院办秘书", "医务科"]
    assert {c.participant_ref for c in match.candidates} == {"P01"}


def test_roster_entry_without_speaker_is_silent_not_bound():
    """无人应答：岗位表里有该参会人但录音无对应说话人，记未发声、不强行绑定。"""

    roster = [RosterEntry(role="院办秘书", participant="沈亦然", seat="主录", dept="院办")]
    matches = map_speakers([], roster, {"主录": 0.0})

    assert len(matches) == 1
    match = matches[0]
    assert match.code == ROLE_SILENT and match.candidates == []
    assert match.silent_roles == ["院办秘书"]
