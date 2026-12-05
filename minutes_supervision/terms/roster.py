"""名册与别名索引装载 + 冲突别名歧义标记。

把 ingest 阶段装载的岗位表 / 别名表编成检索索引：规范名 → 别名集合 →
实体 id。索引的两条保守原则：

* **同一别名指向两个不同实体即歧义**：只进待核表，不自动落到任一实体，
  宁可让院办补名册也不猜错人；
* **空名册整体降级**：专名模块全部进待核表，并在索引 warnings 中标出，
  由运行摘要上报。

近似命中本身不在此处「放行」到实体之外的人头：经过阈值筛出的近似候选
同样检查实体唯一性，且 Resolution 带分值供人工核对。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ..models import RosterEntry
from .matcher import DEFAULT_THRESHOLD, KIND_FUZZY, match_term, normalize_term

# --- 解析态与错误码 ------------------------------------------------------

RESOLVED = "resolved"
AMBIGUOUS = "ambiguous"
MISS = "miss"
EMPTY_ROSTER = "empty_roster"
ALL_RESOLUTIONS = (RESOLVED, AMBIGUOUS, MISS, EMPTY_ROSTER)

ERR_ALIAS_FORMAT = "alias_format_invalid"


class RosterIndexError(ValueError):
    """别名索引入参非法。``code`` 是可核对的机器可读错误码。"""

    def __init__(self, detail: str, code: str = ERR_ALIAS_FORMAT) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {detail}")


@dataclass(frozen=True)
class Entity:
    """名册中的一个实体（一行岗位表记录）。"""

    entity_id: str
    canonical: str
    participant: str = ""
    dept: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "entity_id": self.entity_id,
            "canonical": self.canonical,
            "participant": self.participant,
            "dept": self.dept,
        }


@dataclass
class RosterIndex:
    """检索索引：归一化词 → 实体 id 集合。

    ``lookup`` 的值长度 > 1 即为歧义条目（同一别名/同名指向多个实体）。
    ``empty=True`` 时专名模块整体降级为「全部进待核表」。
    """

    entities: dict[str, Entity] = field(default_factory=dict)
    lookup: dict[str, tuple[str, ...]] = field(default_factory=dict)
    canonical_terms: tuple[str, ...] = ()
    threshold: float = DEFAULT_THRESHOLD
    empty: bool = False
    warnings: list[str] = field(default_factory=list)

    def search_terms(self) -> tuple[str, ...]:
        """供近似匹配使用的归一化检索词表。"""
        return tuple(self.lookup)

    def is_ambiguous(self, term: str) -> bool:
        """该词（原词或别名）是否指向多个实体。"""
        return len(self.lookup.get(normalize_term(term), ())) > 1

    def to_dict(self) -> dict[str, object]:
        return {
            "entities": [entity.to_dict() for entity in self.entities.values()],
            "lookup": {term: list(ids) for term, ids in self.lookup.items()},
            "threshold": self.threshold,
            "empty": self.empty,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class Resolution:
    """一次专名解析结果。

    ``kind`` 取 ``resolved`` / ``ambiguous`` / ``miss`` / ``empty_roster``；
    ``candidates`` 是建议候选（歧义时列多个），``score`` 为相似度，
    ``reason`` 是给人工看的原因。
    """

    kind: str
    entity_id: str | None
    canonical: str
    candidates: tuple[str, ...] = ()
    score: float = 0.0
    reason: str = ""

    @property
    def needs_review(self) -> bool:
        """是否进待核表：歧义、未命中、空名册降级都要人来看。"""
        return self.kind in (AMBIGUOUS, MISS, EMPTY_ROSTER)

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "entity_id": self.entity_id,
            "canonical": self.canonical,
            "candidates": list(self.candidates),
            "score": self.score,
            "reason": self.reason,
        }


def _candidate_label(entity: Entity) -> str:
    """歧义候选的可读标签：同名不同人时用参会人区分，便于院办补录。"""

    return f"{entity.canonical}·{entity.participant}" if entity.participant else entity.canonical


def _register(buckets: dict[str, set[str]], term: str, entity_id: str) -> None:
    """把一个检索词登记到实体名下（归一化后为空则跳过）。"""

    key = normalize_term(term)
    if key:
        buckets[key].add(entity_id)


def _register_alias(buckets: dict[str, set[str]], canonical: str, alias: str) -> None:
    """把别名指向规范名对应的实体集合；规范名不在名册中则不登记。"""

    key = normalize_term(alias)
    if not key:
        return
    owners = buckets.get(normalize_term(canonical), set())
    if owners:
        buckets[key].update(owners)


def build_index(
    roster: list[RosterEntry], aliases: dict[str, object] | None = None
) -> RosterIndex:
    """把岗位表与别名表编成检索索引。

    ``aliases`` 支持两种形态：``{"别名": "规范名"}`` 与
    ``{"规范名": ["别名1", "别名2"]}``。实体 id 按名册行序生成，保证同名
    不同人对应不同 id，便于歧义检测。

    :raises RosterIndexError: 别名表项的值既非字符串也非字符串集合（错误码
        ``alias_format_invalid``）。
    """

    index = RosterIndex()
    if not roster:
        index.empty = True
        index.warnings.append("空名册：专名模块整体降级为全部进待核表")
        return index

    buckets: dict[str, set[str]] = defaultdict(set)
    for sequence, entry in enumerate(roster, start=1):
        entity_id = f"R{sequence:04d}"
        index.entities[entity_id] = Entity(
            entity_id=entity_id,
            canonical=entry.role,
            participant=entry.participant,
            dept=entry.dept,
        )
        _register(buckets, entry.role, entity_id)
        if entry.participant:
            _register(buckets, entry.participant, entity_id)

    for key, value in (aliases or {}).items():
        if isinstance(value, str):
            _register_alias(buckets, canonical=value, alias=key)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for alias in value:
                if isinstance(alias, str):
                    _register_alias(buckets, canonical=key, alias=alias)
                else:
                    raise RosterIndexError(
                        f"别名表项 {key!r} 含非字符串别名：{alias!r}"
                    )
        else:
            raise RosterIndexError(
                f"别名表项 {key!r} 的值类型不支持：{type(value).__name__}"
            )

    index.lookup = {term: tuple(sorted(ids)) for term, ids in buckets.items()}
    index.canonical_terms = tuple(
        sorted({normalize_term(entity.canonical) for entity in index.entities.values()})
    )
    for term, ids in index.lookup.items():
        if len(ids) > 1:
            index.warnings.append(
                f"专名 {term!r} 指向 {len(ids)} 个实体，标歧义进待核表，不自动归一"
            )
    return index


def resolve(word: str, index: RosterIndex, *, threshold: float | None = None) -> Resolution:
    """把一个专名解析到名册实体。

    精确词表命中且实体唯一才 ``resolved``；歧义、未命中、空名册降级进
    待核表。近似命中经阈值筛选后仍需实体唯一才 ``resolved``，分值随结果
    返回供人工核对。

    :raises MatchError: ``threshold`` 不在 ``(0, 1]`` 内。
    """

    if index.empty:
        return Resolution(
            EMPTY_ROSTER, None, "", (), 0.0, "空名册：专名模块降级，全部进待核表"
        )

    key = normalize_term(word)
    ids = index.lookup.get(key, ())
    if len(ids) == 1:
        entity = index.entities[ids[0]]
        return Resolution(RESOLVED, entity.entity_id, entity.canonical, (), 1.0, "")
    if len(ids) > 1:
        candidates = tuple(_candidate_label(index.entities[entity_id]) for entity_id in ids)
        return Resolution(
            AMBIGUOUS, None, candidates[0] if candidates else key, candidates, 1.0,
            "同一别名/同名指向多个实体，不自动归一",
        )

    used_threshold = index.threshold if threshold is None else threshold
    match = match_term(word, index.search_terms(), threshold=used_threshold)
    if match.kind == KIND_FUZZY and match.matched:
        fuzzy_ids = index.lookup.get(normalize_term(match.matched), ())
        if len(fuzzy_ids) == 1:
            entity = index.entities[fuzzy_ids[0]]
            return Resolution(
                RESOLVED, entity.entity_id, entity.canonical, (entity.canonical,),
                match.score, "近似命中，分值供人工核对",
            )
        if len(fuzzy_ids) > 1:
            candidates = tuple(_candidate_label(index.entities[entity_id]) for entity_id in fuzzy_ids)
            return Resolution(
                AMBIGUOUS, None, key, candidates, match.score,
                "近似命中且指向多个实体，进待核表",
            )
    return Resolution(MISS, None, key, (), match.score, "未命中名册")
