"""确定性规则层：模型给候选，规则给否决权。

R1 字段完备（责任岗位 + 期限缺一即转人工）
R2 证据可定位（秒点区间合法 + 原话能在转写中原样定位）
期限归一（相对表述 → 绝对日期 + 置信度）
R8 标识形态扫描（命中标注需人工脱敏）
R9 无结论字段守卫（输出结构白名单）
"""

from .completeness import ROLE_UNIDENTIFIED, ISSUE_DEADLINE_INVALID, check_completeness
from .evidence import TranscriptIndex, build_index, locate_quote, check_evidence
from .deadline import DeadlineResult, normalize_deadline
from .pii import PiiHit, PII_NEEDS_MANUAL_MASK, scan_pii, scan_segments, mark_export_text
from .outcome_guard import OutcomeFieldError, assert_no_outcome_fields

__all__ = [
    "check_completeness",
    "ROLE_UNIDENTIFIED",
    "ISSUE_DEADLINE_INVALID",
    "TranscriptIndex",
    "build_index",
    "locate_quote",
    "check_evidence",
    "DeadlineResult",
    "normalize_deadline",
    "PiiHit",
    "PII_NEEDS_MANUAL_MASK",
    "scan_pii",
    "scan_segments",
    "mark_export_text",
    "OutcomeFieldError",
    "assert_no_outcome_fields",
]
