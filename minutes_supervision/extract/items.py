"""事项抽取：谁 / 做什么 / 何时前。

院务会口语大量省略主语（「那个下周一之前给我」「设备科那块再核一遍」），
规则与词典切不出三元组，这是模型相对确定性方案不可替代的地方。
但模型输出**一律是候选**：未经人工确认不写回，产品不代签、不判定事项是否成立。
低置信或关键字段缺失一律拒判，标 needs_review 且不进写回候选。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..basis.topics import recall_clauses
from ..config import LlmConfig
from ..llm.gateway import LlmError, complete_json
from ..llm.repair import repair_and_parse
from ..llm.schema import (
    ITEMS_SCHEMA,
    ParsedItem,
    SchemaError,
    parse_structured,
)
from ..models import (
    ISSUE_DEADLINE_UNRESOLVED,
    ISSUE_EVIDENCE_NOT_FOUND,
    ISSUE_NEEDS_REVIEW,
    Item,
    Meeting,
    Segment,
    STATUS_PENDING_CONFIRM,
)
from ..rules.completeness import check_completeness
from ..rules.deadline import normalize_deadline
from ..rules.evidence import build_index, check_evidence
from .prompt import (  # noqa: F401 — 导入即把提示词版本登记到审计侧
    PROMPT_HASH,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    prompt_hash,
)

#: 低于此阈值即拒判，转人工复核，不进写回候选。
CONFIDENCE_THRESHOLD = 0.6

#: 结构化输出契约：引用统一契约并保留既有 ``topic`` 可选字段，保持对外兼容。
EXTRACT_SCHEMA: dict[str, Any] = copy.deepcopy(ITEMS_SCHEMA)
EXTRACT_SCHEMA["properties"]["items"]["items"]["properties"]["topic"] = {"type": "string"}

__all__ = [
    "CONFIDENCE_THRESHOLD",
    "DETERMINISTIC_ROLES",
    "EXTRACT_SCHEMA",
    "PROMPT_HASH",
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "RawCandidate",
    "build_items",
    "deterministic_candidates",
    "extract_candidates",
    "prompt_hash",
]

#: 确定性兜底判定用的岗位词表：只认院务会上明确说出的岗位名。
#: 人称称谓（张主任）、泛称（各科室）、部门内地点（护士站）都不算责任岗位。
DETERMINISTIC_ROLES: tuple[str, ...] = (
    "医疗质量管理科",
    "院办公室",
    "办公室秘书",
    "医学装备科",
    "信息中心",
    "计算机中心",
    "设备科",
    "医务科",
    "护理部",
    "信息科",
    "急诊科",
    "药学部",
    "药剂科",
    "院办",
    "检验科",
    "总务处",
    "输血科",
    "门诊办",
    "质控科",
    "院感科",
    "财务科",
    "保卫科",
    "护理处",
    "医务处",
    "医务部",
    "设备处",
)

#: 期限原话正则：长词优先，只抽会上原话，不换算成绝对日期。
_DEADLINE_RAW_PATTERN = re.compile(
    r"(下个?月\s*\d{1,2}\s*[号日]\s*(?:之前|前)?)"
    r"|(下(?:个)?(?:周|星期)[一二三四五六日天]\s*(?:之前|前)?)"
    r"|((?:本|这)?\s*月底\s*(?:之前|前)?)"
    r"|((?:本|这)\s*(?:周|星期)[一二三四五六日天]\s*(?:之前|前)?)"
    r"|((?:本|这)\s*(?:周|星期)(?:之内|内|之前|前))"
    r"|(下(?:个)?(?:周|星期)(?:之前|前))"
    r"|((?:\d+|[一两二三四五六七八九十]+)\s*个?\s*(?:工作日|星期|周|天|日)\s*(?:之内|内|之前|前)?)"
    r"|((?:今|明|后)天(?:上午|下午|下班前|之前|前)?)"
)

#: 「似事项但无责任人与时限」的表态线索：命中即转人工指派，不进写回候选。
#: 第二项为 True 时还须同时出现事项域名词，避免把「回头再说」的生活闲聊误拒判。
_REVIEW_CUES: tuple[tuple[str, bool], ...] = (
    ("一定要改", False),
    ("得抓紧", False),
    ("我会关注", False),
    ("回头再说", True),
    ("抓起来", False),
    ("下一步要把", False),
    ("必须加强", False),
    ("上点心", False),
    ("记着呢", False),
    ("管一管", False),
)
_DOMAIN_CUES: tuple[str, ...] = (
    "记录", "设备", "签字", "病历", "危急值", "抗菌药物", "信息安全",
    "核查表", "流程", "质量", "管理", "制度", "术前讨论", "抢救",
    "交接班", "手术",
)


@dataclass
class RawCandidate:
    """模型返回的原始候选（尚未过规则）。

    ``writeback_candidate=False`` 表示低置信 / 关键字段缺失，只转人工复核，
    即使后续规则层补出字段也不得进入写回候选。
    """

    item_text: str
    owner_role_candidate: str
    due_date_raw: str
    evidence_quote: str
    confidence: float
    needs_review: bool
    topic: str = ""
    evidence_char_range: tuple[int, int] | None = None
    review_reasons: list[str] = field(default_factory=list)
    writeback_candidate: bool = True

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "RawCandidate":
        """从原始 dict 构造（兼容既有调用方）。"""

        return cls(
            item_text=str(payload.get("item_text") or "").strip(),
            owner_role_candidate=str(payload.get("owner_role_candidate") or "").strip(),
            due_date_raw=str(payload.get("due_date_raw") or "").strip(),
            evidence_quote=str(payload.get("evidence_quote") or "").strip(),
            confidence=_as_float(payload.get("confidence")),
            needs_review=bool(payload.get("needs_review")),
            topic=str(payload.get("topic") or "").strip(),
        )

    @classmethod
    def from_parsed(cls, parsed: ParsedItem) -> "RawCandidate":
        """从通过契约校验的条目构造，并执行低置信拒判。"""

        reasons: list[str] = []
        if parsed.confidence < CONFIDENCE_THRESHOLD:
            reasons.append(f"置信度 {parsed.confidence:.2f} 低于阈值 {CONFIDENCE_THRESHOLD:.2f}")
        for name in ("item_text", "owner_role_candidate", "due_date_raw", "evidence_quote"):
            if not getattr(parsed, name).strip():
                reasons.append(f"缺少关键字段 {name}")
        needs_review = parsed.needs_review or bool(reasons)
        return cls(
            item_text=parsed.item_text.strip(),
            owner_role_candidate=parsed.owner_role_candidate.strip(),
            due_date_raw=parsed.due_date_raw.strip(),
            evidence_quote=parsed.evidence_quote.strip(),
            confidence=parsed.confidence,
            needs_review=needs_review,
            topic=parsed.topic.strip(),
            evidence_char_range=parsed.evidence_char_range,
            review_reasons=reasons,
            writeback_candidate=not reasons,
        )


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _detect_owner(text: str) -> str:
    """取最先出现的明确岗位名；同位置取更长的岗位名（不含人称称谓与泛称）。"""

    found = [
        (text.find(role), -len(role), role)
        for role in DETERMINISTIC_ROLES
        if role in text
    ]
    return min(found)[2] if found else ""


def _detect_due_raw(text: str) -> str:
    """取期限原话；不换算绝对日期，归一交给 :func:`normalize_deadline`。"""

    match = _DEADLINE_RAW_PATTERN.search(text)
    return match.group(0) if match else ""


def _needs_assignment(text: str) -> bool:
    """似事项表态但无岗位 / 时限：按判不了清单转人工指派。"""

    for cue, needs_domain in _REVIEW_CUES:
        if cue not in text:
            continue
        if needs_domain and not any(word in text for word in _DOMAIN_CUES):
            continue
        return True
    return False


def deterministic_candidates(text: str) -> list[RawCandidate]:
    """不连模型的确定性兜底判定：岗位 + 期限 + 证据三要素齐备才出候选。

    判定链与模型候选共用 :func:`build_items` 的 R1/R2 规则：三要素齐备且证据
    可定位的产出高置信候选；「无责任人 / 无时限」的表态句产出低置信候选并强制
    ``needs_review``（转人工指派）；闲聊 / 背景通报 / 纯制度宣贯不产出候选。
    本函数只读入参文本，不读夹具、不连模型端点。
    """

    text = (text or "").strip()
    if not text:
        return []
    owner = _detect_owner(text)
    due = _detect_due_raw(text)
    evidence_range = (0, len(text))
    if owner and due:
        return [
            RawCandidate(
                item_text=text,
                owner_role_candidate=owner,
                due_date_raw=due,
                evidence_quote=text,
                confidence=0.92,
                needs_review=False,
                evidence_char_range=evidence_range,
                writeback_candidate=True,
            )
        ]
    if _needs_assignment(text):
        return [
            RawCandidate(
                item_text=text,
                owner_role_candidate=owner,
                due_date_raw=due,
                evidence_quote=text,
                confidence=0.35,
                needs_review=True,
                evidence_char_range=evidence_range,
                writeback_candidate=False,
            )
        ]
    return []


def extract_candidates(
    config: LlmConfig,
    transcript_text: str,
    *,
    client: httpx.Client | None = None,
) -> list[RawCandidate]:
    """调用模型抽取候选事项。端点不可达时抛 :class:`LlmError` 由上层降级。

    结构化校验失败只做一次修复重试；修复仍失败抛带降级标记的 ``LlmError``，
    不返回半成品候选。
    """

    payload = complete_json(
        config,
        SYSTEM_PROMPT,
        transcript_text,
        EXTRACT_SCHEMA,
        client=client,
    )
    try:
        parsed = parse_structured(payload, transcript_text)
    except SchemaError as exc:
        parsed = repair_and_parse(
            config,
            SYSTEM_PROMPT,
            transcript_text,
            EXTRACT_SCHEMA,
            transcript_text,
            error=exc,
            client=client,
        )
    return [RawCandidate.from_parsed(entry) for entry in parsed.items]


def build_items(
    candidates: list[RawCandidate],
    segments: list[Segment],
    meeting: Meeting,
    duration_ms: int | None = None,
) -> list[Item]:
    """把模型候选过一遍确定性规则，产出可核对的内部事项。

    顺序：期限归一 → 证据定位 → 字段完备 → 制度条款召回。拒判候选一律保持
    ``pending_confirm`` / ``confirmed=False``，不产生任何已确认的判定。
    """

    index = build_index(segments)
    items: list[Item] = []
    #: 上一条已定位事项的起点，用于 R2「顺序单调」校验。
    previous_start_ms: int | None = None

    for number, candidate in enumerate(candidates, start=1):
        item = Item(
            item_no=f"{meeting.batch_id}-{number:02d}",
            item_text=candidate.item_text,
            owner_role=candidate.owner_role_candidate or None,
            owner_role_candidate=candidate.owner_role_candidate,
            due_date_raw=candidate.due_date_raw,
            evidence_text=candidate.evidence_quote,
            confidence=candidate.confidence,
            needs_review=candidate.needs_review,
            topic=candidate.topic,
            status=STATUS_PENDING_CONFIRM,
            confirmed=False,
        )

        deadline = normalize_deadline(candidate.due_date_raw, meeting.meeting_date)
        if deadline.resolved:
            item.due_date = deadline.date_text
        else:
            item.issues.append(ISSUE_DEADLINE_UNRESOLVED)

        check_evidence(
            item,
            index,
            duration_ms=duration_ms,
            expected_char_range=candidate.evidence_char_range,
            previous_start_ms=previous_start_ms,
        )
        if ISSUE_EVIDENCE_NOT_FOUND not in item.issues and item.evidence_start_ms is not None:
            previous_start_ms = item.evidence_start_ms
        check_completeness(item, roster=meeting.roster, meeting_date=meeting.meeting_date)

        if candidate.needs_review and ISSUE_NEEDS_REVIEW not in item.issues:
            item.issues.append(ISSUE_NEEDS_REVIEW)
        if not candidate.writeback_candidate and ISSUE_NEEDS_REVIEW not in item.issues:
            item.issues.append(ISSUE_NEEDS_REVIEW)
        for reason in candidate.review_reasons:
            if reason not in item.issues:
                item.issues.append(reason)

        recall = recall_clauses(f"{item.item_text} {item.topic}")
        item.basis_clause_ids = recall.clause_ids
        item.basis_note = recall.note

        items.append(item)

    return items
