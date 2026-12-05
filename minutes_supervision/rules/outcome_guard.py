"""R9 无结论字段守卫：输出结构白名单 + 判定类字段阻断。

产品**不判定**事项是否成立 / 合规 / 完成；输出结构中不得出现
「合规 / 违规 / 已完成 / 责任判定」类结论字段，检出即报错并阻断导出。

守卫只看**字段名**，不看字段值——制度条款原文里出现「结论」二字属于提示，
不构成结论字段。既有模型的可序列化字段构成白名单，未知字段按严格模式
一并阻断，避免新加的旁路字段绕过本守卫。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

#: 显式错误码。
R9_OUTCOME_FIELD_FORBIDDEN = "R9_outcome_field_forbidden"
R9_OUTPUT_FIELD_NOT_ALLOWED = "R9_output_field_not_allowed"

#: 判定类字段模式（中文与英文别名一并覆盖）。
FORBIDDEN_FIELD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"合规|违规|非法|合法|达标|已完成|未完成|已办结|责任判定|判定|结论|是否成立|是否完成"),
    re.compile(r"complian|violation|illegal|completed|verdict|judg(e)?ment|decision|is_compliant|is_done|liability", re.I),
)

#: 既有输出结构白名单：`Item` / `Meeting` / `Segment` / `Receipt` / `BatchResult`
#: / 导出分节 / 降级标记的可序列化字段全集。
ALLOWED_FIELDS: frozenset[str] = frozenset({
    # Item
    "item_no", "item_text", "owner_role", "owner_role_candidate",
    "due_date", "due_date_raw", "evidence_text", "evidence_start_ms",
    "evidence_end_ms", "speaker_label", "basis_clause_ids", "basis_note",
    "status", "confirmed", "needs_review", "issues", "confidence", "topic",
    # Meeting / Track / RosterEntry
    "batch_id", "meeting_id", "meeting_date", "dept_code", "dept_name",
    "title", "tracks", "roster", "meta_missing", "warnings", "record_id",
    "path", "filename", "offset_sec", "duration_sec", "sample_rate",
    "channels", "sha256", "note", "role", "participant", "seat", "dept",
    # Segment / Receipt / BatchResult
    "index", "start_ms", "end_ms", "text", "speaker", "track",
    "receipt_no", "item_id", "idempotency_key", "written_at",
    "segments", "items", "receipts", "error_codes", "degraded",
    # 导出分节 / 降级标记
    "entries", "raised_by", "evidence_label", "basis", "files", "names",
    "directory", "mode", "reason_code", "reason_detail", "item_reasons",
})


class OutcomeFieldError(ValueError):
    """输出结构含判定类字段或未知字段，导出被阻断。"""

    def __init__(self, detail: str, code: str = R9_OUTCOME_FIELD_FORBIDDEN) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {detail}")


@dataclass(frozen=True)
class GuardViolation:
    """一条字段违规：路径 + 字段名 + 错误码，供人工逐项修。"""

    path: str
    field: str
    code: str
    detail: str


def _is_forbidden(field: str) -> bool:
    return any(pattern.search(field) for pattern in FORBIDDEN_FIELD_PATTERNS)


def find_violations(
    payload: Any,
    *,
    allowed_fields: frozenset[str] | set[str] = ALLOWED_FIELDS,
    strict: bool = True,
    _path: str = "$",
) -> list[GuardViolation]:
    """递归检查输出结构，返回全部违规项（不抛异常）。"""

    violations: list[GuardViolation] = []
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            field = str(key)
            path = f"{_path}.{field}"
            if _is_forbidden(field):
                violations.append(
                    GuardViolation(path, field, R9_OUTCOME_FIELD_FORBIDDEN, "判定类结论字段不得出现在导出物")
                )
            elif strict and field not in allowed_fields:
                violations.append(
                    GuardViolation(path, field, R9_OUTPUT_FIELD_NOT_ALLOWED, "字段不在输出白名单内")
                )
            violations.extend(
                find_violations(value, allowed_fields=allowed_fields, strict=strict, _path=path)
            )
        return violations
    if isinstance(payload, (list, tuple)):
        for position, value in enumerate(payload):
            violations.extend(
                find_violations(
                    value, allowed_fields=allowed_fields, strict=strict,
                    _path=f"{_path}[{position}]",
                )
            )
    return violations


def assert_no_outcome_fields(
    payload: Any,
    *,
    allowed_fields: frozenset[str] | set[str] = ALLOWED_FIELDS,
    strict: bool = True,
) -> Any:
    """导出前守卫：发现判定类字段或未知字段即抛 :class:`OutcomeFieldError`。"""

    violations = find_violations(payload, allowed_fields=allowed_fields, strict=strict)
    if violations:
        detail = "；".join(
            f"{violation.path}（{violation.code}：{violation.detail}）"
            for violation in violations
        )
        code = (
            R9_OUTCOME_FIELD_FORBIDDEN
            if any(item.code == R9_OUTCOME_FIELD_FORBIDDEN for item in violations)
            else R9_OUTPUT_FIELD_NOT_ALLOWED
        )
        raise OutcomeFieldError(detail, code=code)
    return payload


def guard_output(payload: Any, *, strict: bool = True) -> Any:
    """``assert_no_outcome_fields`` 的短别名，供导出层调用。"""

    return assert_no_outcome_fields(payload, strict=strict)
