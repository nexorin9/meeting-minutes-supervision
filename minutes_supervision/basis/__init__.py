"""制度条款底座：逐字条款表 + 主题标签召回 + 关联输出标注。"""

from .clauses import (
    ASSOCIATION_NOTE,
    CLAUSES,
    Clause,
    ClauseAssociation,
    ClauseSourceError,
    OutcomeTermError,
    all_clauses,
    assert_clauses_verbatim,
    assert_no_outcome,
    build_association,
    build_associations,
    clause_by_id,
    find_source_txt,
    load_source_text,
    verify_clauses_verbatim,
)
from .topics import (
    TOPIC_RULES,
    RecallResult,
    RecallScore,
    recall_associations,
    recall_clauses,
)

__all__ = [
    "ASSOCIATION_NOTE",
    "CLAUSES",
    "Clause",
    "ClauseAssociation",
    "ClauseSourceError",
    "OutcomeTermError",
    "clause_by_id",
    "all_clauses",
    "find_source_txt",
    "load_source_text",
    "verify_clauses_verbatim",
    "assert_clauses_verbatim",
    "assert_no_outcome",
    "build_association",
    "build_associations",
    "TOPIC_RULES",
    "RecallResult",
    "RecallScore",
    "recall_clauses",
    "recall_associations",
]
