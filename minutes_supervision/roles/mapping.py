"""参会岗位表 → 说话人候选岗位绑定（spec.md 规则表 R5）。

源 ASR 只给录音内匿名编号 ``SPK{n}``，不是已注册人声识别。本模块把编号升为
**岗位候选**，但只给候选、绝不写姓名：

* 设备偏移表（轨名 → 偏移秒）与参会岗位表的「设备位」按轨位对齐；
* 一轨一号 → 直接绑定唯一候选；一轨多号 / 一人多岗 → 并列候选并标歧义，
  不自动取第一个；
* 岗位表里有该参会人但录音中无对应说话人 → 记「未发声」，不强行绑定；
* 参会人编号按岗位表首次出现次序脱敏生成 ``P01`` / ``P02``，
  候选字段里没有姓名；``RoleMatch.confirmed`` 是只读常量 ``False``。

错误码 / 状态一律显式定义，写进映射项的 ``code`` 或守卫异常。
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Mapping

from ..models import Item, RosterEntry, Segment

# --- 显式错误码 / 状态 ---------------------------------------------------

ROLE_BOUND = "role_bound"              # 一轨一号，唯一候选
ROLE_AMBIGUOUS = "role_ambiguous"      # 并列候选，标歧义不择一
ROLE_SILENT = "role_silent"            # 岗位表有人、录音里未发声
ROLE_UNRESOLVED = "role_unresolved"    # 录音里有人、岗位表未对齐
ROLE_NOT_CONFIRMED = "role_not_confirmed"  # 写回守卫：confirmed=false

SOURCE_ROSTER = "roster"

PARTICIPANT_PREFIX = "P"
UNKNOWN_TRACK = "unknown"

_WS_RE = re.compile(r"[\s\-_/\\（）()]+")


class WritebackRejected(Exception):
    """写回请求体构造被守卫拒绝：未确认项不得进入写回体。"""

    def __init__(self, detail: str, code: str = ROLE_NOT_CONFIRMED) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {detail}")


@dataclass(frozen=True)
class RoleCandidate:
    """单个岗位候选：只含岗位名 + 参会人编号，绝不含真实姓名。"""

    role: str
    participant_ref: str
    source: str = SOURCE_ROSTER
    cue_ms: int | None = None
    cue_kind: str = ""

    def to_dict(self) -> dict[str, object]:
        """字段白名单导出：姓名不在其中，避免推断信息混入导出物。"""

        return {
            "role": self.role,
            "participant_ref": self.participant_ref,
            "source": self.source,
            "cue_ms": self.cue_ms,
            "cue_kind": self.cue_kind,
        }


@dataclass
class RoleMatch:
    """一个匿名说话人编号 → 若干岗位候选。

    ``confirmed`` 用只读属性实现，恒为 ``False``：映射层无权替院办确认
    （R5 与「工具不代签」边界的代码化守卫）。
    """

    speaker: str
    track: str = ""
    candidates: list[RoleCandidate] = field(default_factory=list)
    ambiguous: bool = False
    code: str = ROLE_UNRESOLVED
    silent_roles: list[str] = field(default_factory=list)

    @property
    def confirmed(self) -> bool:
        """恒为 False：任何映射项都未经人工确认。"""

        return False

    def to_dict(self) -> dict[str, object]:
        """导出为普通字典；显式写出 confirmed=false，便于写回侧断言。"""

        payload = asdict(self)
        payload["confirmed"] = False
        return payload


def _norm(text: str) -> str:
    """轨名 / 设备位归一：去空白与常见分隔符，避免「主录-1」漏配。"""

    return _WS_RE.sub("", (text or "").strip())


def track_token(track: str) -> str:
    """空轨名占位，避免出现空字符串键。"""

    return (track or "").strip() or UNKNOWN_TRACK


def base_speaker(label: str) -> str:
    """跨轨同编号在归位阶段按同一人聚合：``SPK2@cam1`` → ``SPK2``。"""

    return (label or "").strip().split("@", 1)[0]


def participant_refs(roster: list[RosterEntry]) -> list[str]:
    """参会人编号：按岗位表首次出现次序生成 ``P01`` / ``P02``……

    相同参会人（岗位表原文相同）共用编号，一人多岗因此可被识别为同一人；
    原文不进入返回值，映射层不保存姓名。
    """

    seen: dict[str, str] = {}
    refs: list[str] = []
    for index, entry in enumerate(roster):
        key = (entry.participant or "").strip() or f"__row_{index}"
        if key not in seen:
            seen[key] = f"{PARTICIPANT_PREFIX}{len(seen) + 1:02d}"
        refs.append(seen[key])
    return refs


def align_tracks(
    offsets: Mapping[str, float],
    roster: list[RosterEntry],
    segments: list[Segment] | None = None,
) -> dict[int, list[str]]:
    """参会岗位表行号 → 命中的轨名列表（设备位与轨位对齐）。

    设备位与轨名相等或互为子串即视为同一轨位；两边都取归一文本比较。
    未命中任何轨的行不写入结果，由 :func:`map_speakers` 记「未发声」。
    """

    names = {track_token(name) for name in offsets}
    for segment in segments or []:
        if segment.track:
            names.add(track_token(segment.track))
    tracks = sorted(names)

    aligned: dict[int, list[str]] = {}
    for index, entry in enumerate(roster):
        seat = _norm(entry.seat)
        if not seat:
            continue
        matched = [name for name in tracks if seat in _norm(name) or _norm(name) in seat]
        if matched:
            aligned[index] = matched
    return aligned


def map_speakers(
    segments: list[Segment],
    roster: list[RosterEntry],
    offsets: Mapping[str, float] | None = None,
) -> list[RoleMatch]:
    """把匿名说话人编号绑定为岗位候选（只产候选，confirmed 恒 False）。

    返回项分三类：有候选的说话人（``role_bound`` / ``role_ambiguous``）、
    岗位表里未发声的行（``role_silent``，``candidates=[]``）、
    录音里有但岗位表未对齐的编号（``role_unresolved``）。
    """

    refs = participant_refs(roster)
    aligned = align_tracks(offsets or {}, roster, segments)

    speakers_by_track: dict[str, list[str]] = defaultdict(list)
    track_by_speaker: dict[str, str] = {}
    for segment in segments:
        label = base_speaker(segment.speaker or "")
        if not label:
            continue
        track = track_token(segment.track)
        track_by_speaker.setdefault(label, track)
        if label not in speakers_by_track[track]:
            speakers_by_track[track].append(label)

    by_speaker: dict[str, RoleMatch] = {}
    silent_roles: list[str] = []

    for index, entry in enumerate(roster):
        tracks = aligned.get(index, [])
        labels: list[str] = []
        for name in tracks:
            for label in speakers_by_track.get(name, []):
                if label not in labels:
                    labels.append(label)
        if not labels:
            # 岗位表里有、录音里没有：记「未发声」，不强行绑定
            silent_roles.append(entry.role.strip())
            continue

        candidate = RoleCandidate(
            role=entry.role.strip(),
            participant_ref=refs[index],
            source=SOURCE_ROSTER,
        )
        for label in labels:
            match = by_speaker.setdefault(
                label,
                RoleMatch(speaker=label, track=track_by_speaker.get(label, "")),
            )
            if candidate not in match.candidates:
                match.candidates.append(candidate)
            # 一个设备位上有多个编号：谁是谁判不了，并列保留
            if len(labels) > 1:
                match.ambiguous = True

    # 录音里出现但没有任何岗位表行对齐的编号：留痕，不猜岗位
    for track, labels in speakers_by_track.items():
        for label in labels:
            by_speaker.setdefault(
                label,
                RoleMatch(
                    speaker=label,
                    track=track_by_speaker.get(label, track),
                    code=ROLE_UNRESOLVED,
                ),
            )

    matches: list[RoleMatch] = []
    for match in by_speaker.values():
        if match.candidates:
            distinct = {(c.role, c.participant_ref) for c in match.candidates}
            if match.ambiguous or len(distinct) > 1:
                match.ambiguous = True
                match.code = ROLE_AMBIGUOUS
            else:
                match.code = ROLE_BOUND
        matches.append(match)

    if silent_roles:
        matches.append(
            RoleMatch(
                speaker="",
                track="",
                candidates=[],
                code=ROLE_SILENT,
                silent_roles=silent_roles,
            )
        )

    matches.sort(key=lambda match: (match.speaker == "", match.speaker))
    return matches


def assert_writable(item: Item) -> Item:
    """写回请求体构造入口守卫：``confirmed=false`` 的项直接拒绝。

    直接引用 :class:`~minutes_supervision.models.Item` 的 ``confirmed`` 字段，
    把 R5 / R4「未确认事项永不进入写回请求体」落成一个可执行边界。
    任务 45 / 53 的 writeback 模块接手时应复用本函数，不要另开旁路。
    """

    if not item.confirmed:
        raise WritebackRejected(
            f"{item.item_no or '无编号'}：confirmed=false，未确认事项不得进入写回请求体",
            code=ROLE_NOT_CONFIRMED,
        )
    return item


def build_writeback_body(item: Item) -> dict[str, object]:
    """写回请求体构造入口（占位实现，由任务 45 / 53 的 writeback 接手）。

    先过 :func:`assert_writable`，未确认项在此处被拒，不会有字段拼装发生；
    请求体不含签字字段，也不从候选推断姓名。
    """

    assert_writable(item)
    return {
        "item_no": item.item_no,
        "item_text": item.item_text,
        "owner_role": item.owner_role,
        "due_date": item.due_date,
        "evidence_start_ms": item.evidence_start_ms,
        "evidence_end_ms": item.evidence_end_ms,
        "evidence_text": item.evidence_text,
    }
