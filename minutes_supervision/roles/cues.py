"""录音内称呼线索辅助归位（spec.md 规则表 R5）。

录音里没有姓名册，只能靠称呼线索把匿名编号与岗位挂上钩。本模块抽三类线索：

* 职务称呼：``张主任`` —— 只取「主任」这一职务词，不保存姓氏；
* 科室指代：``科里那边`` —— 用同一说话人最近提到的机构指代词消解；
* 机构指代：``设备科那块`` —— 取「设备科」这一机构词。

判定边界：**线索与参会岗位表同时成立才产候选**。线索命中不了岗位表时只进
待核清单，不产候选；同一编号出现互相矛盾的线索时并列候选并标歧义，不择一。
所有候选的 ``confirmed`` 恒为 False，线索出处只记秒点与类型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..models import RosterEntry, Segment
from .mapping import (
    ROLE_AMBIGUOUS,
    ROLE_BOUND,
    ROLE_UNRESOLVED,
    RoleCandidate,
    RoleMatch,
    base_speaker,
    participant_refs,
)

# --- 显式错误码 / 线索类型 -----------------------------------------------

CUE_TITLE = "title"    # 职务称呼：张主任
CUE_DEPT = "dept"      # 科室指代：科里那边
CUE_ORG = "org"        # 机构指代：设备科那块

CUE_MATCHED = "cue_matched"        # 线索与岗位表同时成立
CUE_UNMATCHED = "cue_unmatched"    # 线索单独命中 → 待核清单

SOURCE_CUE_PREFIX = "cue:"
UNKNOWN_SPEAKER = "未标注"

#: 科室指代的简写词，需用同段最近的机构指代消解
_DEPT_SHORTHAND = frozenset({"科里", "科室", "处里", "组里", "科内", "院里", "部门里"})
#: 科室指代的有效上下文窗口（ms）：超过窗口不再借上文机构
_CONTEXT_WINDOW_MS = 60_000

_TITLE_RE = re.compile(
    r"(?P<prefix>[\u4e00-\u9fff]{1,2})"
    r"(?P<token>(?:副|正)?(?:主任|科长|处长|院长|书记|护士长|局长|部长|校长|队长|院长助理|医师|医生))"
)
_DEPT_RE = re.compile(
    r"(?P<token>科里|科室|处里|组里|科内|院里|部门里)(?:那边|那块|这边|这块)?"
)
_ORG_RE = re.compile(
    r"(?P<token>[\u4e00-\u9fff]{2,10}(?:科|处|室|办|中心|部|组))(?:那块|那边|这块|这边|的)?"
)

_KIND_ORDER = {CUE_TITLE: 0, CUE_DEPT: 1, CUE_ORG: 2}


@dataclass(frozen=True)
class Cue:
    """一条称呼线索：类型 + 岗位相关词 + 出处秒点（不含姓名）。"""

    kind: str
    token: str
    start_ms: int
    segment_index: int
    speaker: str = ""

    def to_dict(self) -> dict[str, object]:
        """导出为普通字典；token 只含职务 / 机构词，不含姓氏。"""

        return {
            "kind": self.kind,
            "token": self.token,
            "start_ms": self.start_ms,
            "segment_index": self.segment_index,
            "speaker": self.speaker,
        }


@dataclass(frozen=True)
class CueReview:
    """只进待核清单的线索：岗位表没有对应岗位，不产候选。"""

    cue: Cue
    code: str = CUE_UNMATCHED
    note: str = "线索单独命中，待院办核对"

    def to_dict(self) -> dict[str, object]:
        """导出供待核表渲染；note 不含姓名推断信息。"""

        return {"cue": self.cue.to_dict(), "code": self.code, "note": self.note}


@dataclass
class CueMappingResult:
    """线索归位结果：合并后的候选 + 未命中岗位表的待核清单。"""

    matches: list[RoleMatch] = field(default_factory=list)
    review: list[CueReview] = field(default_factory=list)


def extract_cues(segments: list[Segment]) -> list[Cue]:
    """按时间顺序抽取三类称呼线索。

    科室指代用同一说话人最近（默认 60 s 内）提到的机构指代消解；
    职务称呼只留职务词，不保存「张」「李」等姓氏。
    """

    cues: list[Cue] = []
    recent_org: dict[str, tuple[int, str]] = {}
    fallback_org: tuple[int, str] | None = None

    ordered_segments = sorted(segments, key=lambda seg: (seg.start_ms, seg.index))
    for segment in ordered_segments:
        speaker = (segment.speaker or "").strip()
        found: list[tuple[int, str, str]] = []
        for kind, pattern in (
            (CUE_TITLE, _TITLE_RE),
            (CUE_DEPT, _DEPT_RE),
            (CUE_ORG, _ORG_RE),
        ):
            for match in pattern.finditer(segment.text or ""):
                found.append((match.start(), kind, match.group("token").strip()))
        found.sort(key=lambda item: (item[0], _KIND_ORDER[item[1]]))

        for _position, kind, token in found:
            if kind == CUE_DEPT and token in _DEPT_SHORTHAND:
                remembered = recent_org.get(speaker)
                if remembered and segment.start_ms - remembered[0] <= _CONTEXT_WINDOW_MS:
                    token = remembered[1]
                elif fallback_org and segment.start_ms - fallback_org[0] <= _CONTEXT_WINDOW_MS:
                    token = fallback_org[1]
            cues.append(
                Cue(
                    kind=kind,
                    token=token,
                    start_ms=segment.start_ms,
                    segment_index=segment.index,
                    speaker=speaker,
                )
            )
            if kind == CUE_ORG:
                recent_org[speaker] = (segment.start_ms, token)
                fallback_org = (segment.start_ms, token)
    return cues


def _roster_hits(cue: Cue, roster: list[RosterEntry]) -> list[int]:
    """线索命中的岗位表行号；职务称呼比职务词，其它比科室 / 机构词。"""

    token = cue.token.strip()
    if not token:
        return []
    hits: list[int] = []
    for index, entry in enumerate(roster):
        role = (entry.role or "").strip()
        dept = (entry.dept or "").strip()
        if cue.kind == CUE_TITLE:
            matched = bool(token) and token in role
        else:
            matched = token in role or bool(dept and (token in dept or dept in token))
        if matched:
            hits.append(index)
    return hits


def map_cues(segments: list[Segment], roster: list[RosterEntry]) -> CueMappingResult:
    """线索命中岗位表才产候选，未命中只进待核清单。

    候选带 ``cue_ms`` / ``cue_kind`` / ``source=cue:<type>``，供院办在确认
    环节按秒点回听；同一编号的多个矛盾线索并列保留并标歧义。
    """

    refs = participant_refs(roster)
    by_speaker: dict[str, RoleMatch] = {}
    review: list[CueReview] = []

    for cue in extract_cues(segments):
        hits = _roster_hits(cue, roster)
        if not hits:
            review.append(CueReview(cue=cue))
            continue
        speaker = base_speaker(cue.speaker) or UNKNOWN_SPEAKER
        match = by_speaker.setdefault(
            speaker,
            RoleMatch(speaker=speaker, code=CUE_MATCHED),
        )
        for index in hits:
            candidate = RoleCandidate(
                role=roster[index].role.strip(),
                participant_ref=refs[index],
                source=f"{SOURCE_CUE_PREFIX}{cue.kind}",
                cue_ms=cue.start_ms,
                cue_kind=cue.kind,
            )
            if candidate not in match.candidates:
                match.candidates.append(candidate)

    matches = list(by_speaker.values())
    for match in matches:
        distinct = {(c.role, c.participant_ref) for c in match.candidates}
        match.ambiguous = len(distinct) > 1
        match.code = ROLE_AMBIGUOUS if match.ambiguous else ROLE_BOUND
    matches.sort(key=lambda match: match.speaker)

    return CueMappingResult(matches=matches, review=review)


def merge_role_matches(
    base: list[RoleMatch],
    cue_matches: list[RoleMatch],
) -> list[RoleMatch]:
    """轨位候选 + 线索候选合并：矛盾时并列保留、标歧义，不择一。"""

    merged: dict[str, RoleMatch] = {}
    for match in [*base, *cue_matches]:
        if not match.speaker:
            # 「未发声」行不属于任何说话人，原样保留
            continue
        target = merged.setdefault(
            match.speaker,
            RoleMatch(speaker=match.speaker, track=match.track),
        )
        for candidate in match.candidates:
            if candidate not in target.candidates:
                target.candidates.append(candidate)
        for role in match.silent_roles:
            if role not in target.silent_roles:
                target.silent_roles.append(role)
        target.ambiguous = target.ambiguous or match.ambiguous

    result = list(merged.values())
    result.extend(match for match in base if not match.speaker)
    for match in result:
        distinct = {(c.role, c.participant_ref) for c in match.candidates}
        if len(distinct) > 1:
            match.ambiguous = True
        if match.candidates:
            match.code = ROLE_AMBIGUOUS if match.ambiguous else ROLE_BOUND
    result.sort(key=lambda match: (match.speaker == "", match.speaker))
    return result


def resolve_roles(
    segments: list[Segment],
    roster: list[RosterEntry],
    offsets: dict[str, float] | None = None,
) -> CueMappingResult:
    """完整归位：设备位绑定 + 称呼线索交叉，返回候选与待核清单。"""

    from .mapping import map_speakers  # 局部导入避免包初始化环

    base = map_speakers(segments, roster, offsets or {})
    cue_result = map_cues(segments, roster)
    return CueMappingResult(
        matches=merge_role_matches(base, cue_result.matches),
        review=cue_result.review,
    )
