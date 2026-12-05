"""说话人 → 岗位映射层（M4，spec.md 规则表 R5）。

只把录音内匿名编号 ``SPK{n}`` 升为岗位候选，**绝不写姓名**；任何映射项的
``confirmed`` 恒为 False，未确认候选不得进入写回请求体。

* :mod:`mapping` —— 设备偏移与参会岗位表按轨位对齐，一轨一号直绑、一人多岗
  并列标歧义、岗位表里未发声的行不强行绑定；
* :mod:`cues` —— 录音内职务称呼 / 科室指代 / 机构指代辅助归位，线索单独命中
  只进待核清单，线索与岗位表同时成立才产候选。
"""

from __future__ import annotations

from .cues import (
    CUE_DEPT,
    CUE_MATCHED,
    CUE_ORG,
    CUE_TITLE,
    CUE_UNMATCHED,
    SOURCE_CUE_PREFIX,
    Cue,
    CueMappingResult,
    CueReview,
    extract_cues,
    map_cues,
    merge_role_matches,
    resolve_roles,
)
from .mapping import (
    ROLE_AMBIGUOUS,
    ROLE_BOUND,
    ROLE_NOT_CONFIRMED,
    ROLE_SILENT,
    ROLE_UNRESOLVED,
    SOURCE_ROSTER,
    RoleCandidate,
    RoleMatch,
    WritebackRejected,
    align_tracks,
    assert_writable,
    base_speaker,
    build_writeback_body,
    map_speakers,
    participant_refs,
)

__all__ = [
    "ROLE_BOUND",
    "ROLE_AMBIGUOUS",
    "ROLE_SILENT",
    "ROLE_UNRESOLVED",
    "ROLE_NOT_CONFIRMED",
    "SOURCE_ROSTER",
    "RoleCandidate",
    "RoleMatch",
    "WritebackRejected",
    "align_tracks",
    "assert_writable",
    "base_speaker",
    "build_writeback_body",
    "map_speakers",
    "participant_refs",
    "CUE_TITLE",
    "CUE_DEPT",
    "CUE_ORG",
    "CUE_MATCHED",
    "CUE_UNMATCHED",
    "SOURCE_CUE_PREFIX",
    "Cue",
    "CueReview",
    "CueMappingResult",
    "extract_cues",
    "map_cues",
    "merge_role_matches",
    "resolve_roles",
]
