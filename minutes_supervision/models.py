"""内部数据模型：Meeting / Segment / Item / Receipt。

四者构成「会议 → 匿名说话人 → 岗位候选 → 带秒点证据的事项 → 回执」的身份链，
每个模型都能 JSON 序列化，落盘后即导出物的一部分。

状态语义（详见 spec.md「业务状态生命周期」）：
``pending_confirm`` → ``confirmed`` → ``written_back`` → ``receipted``；
旁支态 ``degraded``（模型不可达）、``failed``（端点不可达）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Any

# --- 业务状态常量 -------------------------------------------------------

STATUS_PENDING_CONFIRM = "pending_confirm"
STATUS_CONFIRMED = "confirmed"
STATUS_WRITTEN_BACK = "written_back"
STATUS_RECEIPTED = "receipted"
STATUS_DEGRADED = "degraded"
STATUS_FAILED = "failed"

ALL_STATUSES = (
    STATUS_PENDING_CONFIRM,
    STATUS_CONFIRMED,
    STATUS_WRITTEN_BACK,
    STATUS_RECEIPTED,
    STATUS_DEGRADED,
    STATUS_FAILED,
)

# --- 问题分类（R1 / R2 等规则产出的可核对问题码） -----------------------

ISSUE_MISSING_OWNER = "缺责任岗位"
ISSUE_MISSING_DUE = "缺期限"
ISSUE_EVIDENCE_NOT_FOUND = "证据不可定位"
ISSUE_EVIDENCE_RANGE_INVALID = "证据秒点区间非法"
ISSUE_ROLE_NOT_IN_ROSTER = "岗位不在参会岗位表内"
ISSUE_DEADLINE_UNRESOLVED = "期限表述无法归一"
ISSUE_NEEDS_REVIEW = "模型标记需人工复核"


@dataclass
class Track:
    """一条音轨：路径 + 所属记录 + 声明偏移 + 探测到的时长。"""

    record_id: str
    path: str
    filename: str
    offset_sec: float = 0.0
    duration_sec: float | None = None
    sample_rate: int | None = None
    channels: int | None = None
    sha256: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RosterEntry:
    """参会岗位表一行：岗位 → 参会人 → 设备位 → 科室。

    ``participant`` 是院办交付的名册原文，产品只在人工确认后才允许写姓名。
    """

    role: str
    participant: str = ""
    seat: str = ""
    dept: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Segment:
    """转写分段：句级时间戳 + 匿名说话人编号。"""

    index: int
    start_ms: int
    end_ms: int
    text: str
    speaker: str | None = None
    track: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Item:
    """一条督办事项（候选）。模型输出一律是候选，未经人工确认不写回。"""

    item_no: str
    item_text: str
    owner_role: str | None = None
    owner_role_candidate: str = ""
    due_date: str | None = None
    due_date_raw: str = ""
    evidence_text: str = ""
    evidence_start_ms: int | None = None
    evidence_end_ms: int | None = None
    speaker_label: str | None = None
    basis_clause_ids: list[str] = field(default_factory=list)
    basis_note: str = ""
    status: str = STATUS_PENDING_CONFIRM
    confirmed: bool = False
    needs_review: bool = False
    issues: list[str] = field(default_factory=list)
    confidence: float = 0.0
    topic: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


@dataclass
class Receipt:
    """写回回执：院内督办系统返回的回执号与单据号。"""

    item_no: str
    receipt_no: str
    item_id: str = ""
    idempotency_key: str = ""
    written_at: str = ""
    status: str = STATUS_RECEIPTED

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Meeting:
    """一场会议的权威事实：会议三元键 + 音轨 + 参会岗位表。"""

    batch_id: str
    meeting_id: str
    meeting_date: str
    dept_code: str
    dept_name: str = ""
    topic: str = ""
    title: str = ""
    tracks: list[Track] = field(default_factory=list)
    roster: list[RosterEntry] = field(default_factory=list)
    meta_missing: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "meeting_id": self.meeting_id,
            "meeting_date": self.meeting_date,
            "dept_code": self.dept_code,
            "dept_name": self.dept_name,
            "topic": self.topic,
            "title": self.title,
            "tracks": [t.to_dict() for t in self.tracks],
            "roster": [r.to_dict() for r in self.roster],
            "meta_missing": self.meta_missing,
            "warnings": list(self.warnings),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


@dataclass
class BatchResult:
    """一批次的处理结果：分段 + 事项 + 回执 + 告警。"""

    batch_id: str
    meeting: Meeting | None = None
    segments: list[Segment] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    receipts: list[Receipt] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)
    degraded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "meeting": self.meeting.to_dict() if self.meeting else None,
            "segments": [s.to_dict() for s in self.segments],
            "items": [i.to_dict() for i in self.items],
            "receipts": [r.to_dict() for r in self.receipts],
            "warnings": list(self.warnings),
            "error_codes": list(self.error_codes),
            "degraded": self.degraded,
        }
