"""专名归一与待核：三态匹配 → 名册索引 → 待核表。

对应 spec.md 规则表 R6：专名须命中院内名册；未命中 / 同音近似进待核表。
三模块各守一层职责：matcher 只判字符串三态，roster 只管实体唯一性与歧义，
pending 只把要人补录的原词原样交给院办。
"""

from __future__ import annotations

from .matcher import (
    ALL_KINDS,
    DEFAULT_THRESHOLD,
    KIND_EXACT,
    KIND_FUZZY,
    KIND_MISS,
    MatchError,
    MatchResult,
    match_term,
    normalize_term,
)
from .pending import (
    PENDING_COLUMNS,
    STATUS_AMBIGUOUS,
    STATUS_EMPTY,
    STATUS_MISS,
    PendingEntry,
    PendingError,
    PendingTable,
    record_match,
    record_resolution,
    summary_counts,
)
from .roster import (
    ALL_RESOLUTIONS,
    AMBIGUOUS,
    EMPTY_ROSTER,
    MISS,
    RESOLVED,
    Entity,
    Resolution,
    RosterIndex,
    RosterIndexError,
    build_index,
    resolve,
)

__all__ = [
    "ALL_KINDS",
    "DEFAULT_THRESHOLD",
    "KIND_EXACT",
    "KIND_FUZZY",
    "KIND_MISS",
    "MatchError",
    "MatchResult",
    "match_term",
    "normalize_term",
    "ALL_RESOLUTIONS",
    "AMBIGUOUS",
    "EMPTY_ROSTER",
    "MISS",
    "RESOLVED",
    "Entity",
    "Resolution",
    "RosterIndex",
    "RosterIndexError",
    "build_index",
    "resolve",
    "PENDING_COLUMNS",
    "STATUS_AMBIGUOUS",
    "STATUS_EMPTY",
    "STATUS_MISS",
    "PendingEntry",
    "PendingError",
    "PendingTable",
    "record_match",
    "record_resolution",
    "summary_counts",
]
