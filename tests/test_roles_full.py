"""岗位映射层验收测试（任务 28）。

六类边界一次打齐：单轨一号 / 多轨一号 / 一人多岗 / 无人应答 /
称呼线索歧义 / 线索与岗位表冲突。另立不可破的守卫：

* 任一映射项 ``confirmed`` 恒为 False（只读属性，不可赋值）；
* 写回请求体构造函数拒绝 ``confirmed=false`` 的项（错误码显式）；
* 候选只含岗位名与参会人编号，不出现真实姓名推断信息。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from minutes_supervision.models import Item, RosterEntry, Segment
from minutes_supervision.roles import (
    ROLE_AMBIGUOUS,
    ROLE_BOUND,
    ROLE_NOT_CONFIRMED,
    ROLE_SILENT,
    WritebackRejected,
    assert_writable,
    build_writeback_body,
    resolve_roles,
)

OFFSETS = {"主录": 0.0, "补录": 2.5, "旁听席 补录": 2.5}

ROSTER_TWO = [
    RosterEntry(role="设备科主任", participant="傅昶", seat="主录", dept="设备科"),
    RosterEntry(role="医务科", participant="陆则民", seat="补录", dept="医务科"),
]


def _seg(index: int, start_ms: int, text: str, speaker: str, track: str = "主录") -> Segment:
    """构造一条转写分段。"""

    return Segment(
        index=index,
        start_ms=start_ms,
        end_ms=start_ms + 1000,
        text=text,
        speaker=speaker,
        track=track,
    )


def _speaker_match(matches, speaker: str):
    """按匿名编号取映射项；未发声项的说话人编号为空串。"""

    found = [match for match in matches if match.speaker == speaker]
    assert len(found) == 1
    return found[0]


def test_single_track_single_speaker():
    """单轨一号：直接绑定唯一候选，confirmed 恒 false。"""

    roster = [ROSTER_TWO[0]]
    result = resolve_roles([_seg(0, 0, "请核对纪要", "SPK1")], roster, OFFSETS)

    match = _speaker_match(result.matches, "SPK1")
    assert match.code == ROLE_BOUND and not match.ambiguous
    assert [c.role for c in match.candidates] == ["设备科主任"]
    assert match.confirmed is False


def test_same_index_across_tracks():
    """多轨一号：同一编号跨两轨仍是一个说话人、一个候选。"""

    roster = [ROSTER_TWO[0]]
    segments = [
        _seg(0, 0, "请核对纪要", "SPK1", "主录"),
        _seg(1, 2500, "补一句", "SPK1", "旁听席 补录"),
    ]
    result = resolve_roles(segments, roster, OFFSETS)

    match = _speaker_match(result.matches, "SPK1")
    assert not match.ambiguous
    assert [c.role for c in match.candidates] == ["设备科主任"]


def test_one_participant_multiple_roles():
    """一人多岗：并列候选并标歧义，不自动取第一个。"""

    roster = [
        RosterEntry(role="院办秘书", participant="沈亦然", seat="主录", dept="院办"),
        RosterEntry(role="医务科", participant="沈亦然", seat="主录", dept="医务科"),
    ]
    result = resolve_roles([_seg(0, 0, "请核对纪要", "SPK1")], roster, OFFSETS)

    match = _speaker_match(result.matches, "SPK1")
    assert match.ambiguous is True and match.code == ROLE_AMBIGUOUS
    assert [c.role for c in match.candidates] == ["院办秘书", "医务科"]
    assert {c.participant_ref for c in match.candidates} == {"P01"}


def test_roster_entry_without_speaker():
    """无人应答：岗位表里有但录音无对应说话人，记未发声、不强行绑定。"""

    result = resolve_roles([_seg(0, 0, "请核对纪要", "SPK1", "主录")], ROSTER_TWO, OFFSETS)

    silent = _speaker_match(result.matches, "")
    assert silent.code == ROLE_SILENT and silent.candidates == []
    assert silent.silent_roles == ["医务科"]


def test_cue_ambiguity():
    """称呼线索歧义：同一编号被称主任又被指医务科，并列候选不择一。"""

    segments = [
        _seg(0, 0, "张主任先说", "SPK1"),
        _seg(1, 1000, "医务科那块补充", "SPK1"),
    ]
    result = resolve_roles(segments, ROSTER_TWO, OFFSETS)

    match = _speaker_match(result.matches, "SPK1")
    assert match.ambiguous is True and match.code == ROLE_AMBIGUOUS
    assert {c.role for c in match.candidates} == {"设备科主任", "医务科"}
    assert {c.cue_ms for c in match.candidates if c.cue_ms is not None} == {0, 1000}


def test_cue_conflicts_with_roster_table():
    """线索与岗位表冲突：轨道绑定的岗位与线索指向的岗位并列；
    岗位表里根本不存在的线索只进待核清单，不产候选。"""

    segments = [
        _seg(0, 0, "请核对纪要", "SPK1"),
        _seg(1, 1000, "医务科那块补充", "SPK1"),
        _seg(2, 2000, "总务科那块补一句", "SPK1"),
    ]
    result = resolve_roles(segments, ROSTER_TWO, OFFSETS)

    match = _speaker_match(result.matches, "SPK1")
    assert match.ambiguous is True and match.code == ROLE_AMBIGUOUS
    assert {c.role for c in match.candidates} == {"设备科主任", "医务科"}
    assert len(result.review) == 1
    assert result.review[0].cue.token == "总务科"
    assert all(c.role != "总务科" for c in match.candidates)


def test_every_mapping_item_is_confirmed_false_and_immutable():
    """任一映射项 confirmed 恒 false，且不可被赋值改成 true。"""

    segments = [
        _seg(0, 0, "张主任先说", "SPK1"),
        _seg(1, 1000, "医务科那块补充", "SPK1"),
    ]
    result = resolve_roles(segments, ROSTER_TWO, OFFSETS)

    assert result.matches
    assert all(match.confirmed is False for match in result.matches)
    assert all(match.to_dict()["confirmed"] is False for match in result.matches)
    with pytest.raises(AttributeError):
        result.matches[0].confirmed = True


def test_writeback_entry_rejects_unconfirmed_item():
    """写回请求体构造入口拒绝 confirmed=false，错误码 role_not_confirmed。"""

    item = Item(
        item_no="ITEM-1",
        item_text="补齐设备巡检表",
        owner_role="设备科主任",
        confirmed=False,
    )
    with pytest.raises(WritebackRejected) as exc:
        build_writeback_body(item)
    assert exc.value.code == ROLE_NOT_CONFIRMED

    item.confirmed = True
    assert_writable(item)
    assert "owner_role" in build_writeback_body(item)


def test_candidates_only_have_role_and_anonymous_participant_ref():
    """候选只用岗位名与参会人编号，不出现真实姓名推断信息。"""

    segments = [
        _seg(0, 0, "张主任先说", "SPK1"),
        _seg(1, 1000, "医务科那块补充", "SPK1"),
    ]
    result = resolve_roles(segments, ROSTER_TWO, OFFSETS)

    blob = repr([match.to_dict() for match in result.matches])
    blob += repr([review.to_dict() for review in result.review])
    for entry in ROSTER_TWO:
        assert entry.participant not in blob

    for match in result.matches:
        for candidate in match.candidates:
            assert set(candidate.to_dict()) == {
                "role", "participant_ref", "source", "cue_ms", "cue_kind",
            }
            assert candidate.role and candidate.participant_ref.startswith("P")


def test_mistakes_tsv_has_header_and_examples():
    """误判清单一行表头 + 若干示例行，供任务 37 规则改进回合消费。"""

    path = Path(__file__).with_name("roles-mistakes.tsv")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t")[0] == "case_id"
    assert len(lines) >= 4
    assert all(len(line.split("\t")) == len(lines[0].split("\t")) for line in lines)
