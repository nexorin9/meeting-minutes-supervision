"""议题主题标签 → 制度条款的映射与召回。

映射表的每一条都标注来源条款 id 与整理口径；召回按关键词命中打分，
输出一组**候选**条款而不是单条，交给人工判断。模型不可用时也走这条关键词兜底，
保证降级路径仍然带制度提示。

排序三因素：命中条数 → 主题标签匹配度 → 条款层级（项号）。
长词优先：被更长命中词包含的短词失效，避免「病例讨论」抢走「死亡病例讨论」。
否定分句不贡献命中：院务会常说「A 跟 B 不是一条」「别把它当成 B」，B 只作反面对照，
不得因此被关联成候选条款（金标准层 1 相似主题负样本口径）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .clauses import (
    ASSOCIATION_NOTE,
    STRENGTH_MEDIUM,
    STRENGTH_STRONG,
    STRENGTH_WEAK,
    Clause,
    ClauseAssociation,
    build_associations,
    clause_by_id,
)


@dataclass(frozen=True)
class TopicRule:
    """一个主题标签：命中关键词 → 候选条款 id + 整理口径。"""

    topic: str
    clause_ids: tuple[str, ...]
    keywords: tuple[str, ...]
    note: str = ""


TOPIC_RULES: tuple[TopicRule, ...] = (
    TopicRule(
        topic="值班",
        clause_ids=("core18-05-03",),
        keywords=("值班", "排班", "值守", "值班表"),
        note="值班安排与公开要求，按第五项第 3 条整理",
    ),
    TopicRule(
        topic="交接班",
        clause_ids=("core18-05-08",),
        keywords=("交接班", "交班", "接班", "交接"),
        note="交接班记录与签认要求，按第五项第 8 条整理",
    ),
    TopicRule(
        topic="疑难病例讨论",
        clause_ids=("core18-06-03",),
        keywords=("疑难病例", "病例讨论"),
        note="讨论记录格式与归档，按第六项第 3 条整理",
    ),
    TopicRule(
        topic="抢救",
        clause_ids=("core18-07-04",),
        keywords=("抢救", "急救", "复苏", "抢救记录"),
        note="抢救记录时限与签认，按第七项第 4 条整理",
    ),
    TopicRule(
        topic="术前讨论",
        clause_ids=("core18-08-04", "core18-08-01"),
        keywords=("术前讨论", "术前", "手术指征", "讨论结论"),
        note="术前讨论适用范围与结论入病历，按第八项第 1、4 条整理",
    ),
    TopicRule(
        topic="死亡病例讨论",
        clause_ids=("core18-09-01",),
        keywords=("死亡病例", "尸检", "死亡讨论"),
        note="死亡病例讨论时限，按第九项第 1 条整理",
    ),
    TopicRule(
        topic="病历书写",
        clause_ids=("core18-15-02",),
        keywords=("病历书写", "书写", "记录规范"),
        note="病历书写六性要求，按第十五项第 2 条整理",
    ),
    TopicRule(
        topic="信息安全",
        clause_ids=("core18-18-04",),
        keywords=("信息安全", "权限", "账号", "患者信息", "隐私"),
        note="诊疗信息全流程安全要求，按第十八项第 4 条整理",
    ),
    # 任务 41 补齐的主题映射：一条规则对应夹具中一个条款口径，关键词均来自
    # 人工撰写的院务会话语；用具体短语而非泛词（如「病历」「讨论」），避免误召回。
    TopicRule(
        topic="诊疗责任",
        clause_ids=("core18-01-01",),
        keywords=("诊疗责任", "责任主体", "不同阶段"),
        note="不同阶段责任主体，按第一项第 1 条整理",
    ),
    TopicRule(
        topic="诊疗连续性",
        clause_ids=("core18-01-02",),
        keywords=("检查单", "换个科", "一路跟着走"),
        note="诊疗服务连续性，按第一项第 2 条整理",
    ),
    TopicRule(
        topic="首诊记录",
        clause_ids=("core18-01-03",),
        keywords=("首诊", "留痕"),
        note="首诊记录与可追溯，按第一项第 3 条整理",
    ),
    TopicRule(
        topic="转诊告知",
        clause_ids=("core18-01-04",),
        keywords=("专科医院", "看不了", "诊疗科目"),
        note="超出诊疗科目的转诊告知，按第一项第 4 条整理",
    ),
    TopicRule(
        topic="三级查房",
        clause_ids=("core18-02-01",),
        keywords=("三级", "主治"),
        note="三级医师查房层级，按第二项第 1 条整理",
    ),
    TopicRule(
        topic="查房周期",
        clause_ids=("core18-02-04",),
        keywords=("术后24小时", "查房周期", "每周至少查房", "每周查房"),
        note="查房周期与术者术后查房，按第二项第 4 条整理",
    ),
    TopicRule(
        topic="查房规范",
        clause_ids=("core18-02-05",),
        keywords=("隐私", "行为规范", "敲门"),
        note="查房行为规范与隐私保护，按第二项第 5 条整理",
    ),
    TopicRule(
        topic="会诊时限",
        clause_ids=("core18-03-02",),
        keywords=("会诊", "十分钟", "二十四小时内", "急会诊"),
        note="急会诊 / 普通会诊到位时限，按第三项第 2 条整理",
    ),
    TopicRule(
        topic="会诊记录",
        clause_ids=("core18-03-04",),
        keywords=("会诊单", "病程", "意见处置"),
        note="会诊单记录与意见处置，按第三项第 4 条整理",
    ),
    TopicRule(
        topic="护理级别调整",
        clause_ids=("core18-04-03",),
        keywords=("往下调", "自理能力", "动态调整"),
        note="护理级别动态调整，按第四项第 3 条整理",
    ),
    TopicRule(
        topic="护理级别标识",
        clause_ids=("core18-04-04",),
        keywords=("床头卡", "明确标识"),
        note="护理级别明确标识，按第四项第 4 条整理",
    ),
    TopicRule(
        topic="值班记录",
        clause_ids=("core18-05-07",),
        keywords=("值班时", "值班期间", "诊疗活动"),
        note="值班期间诊疗活动记入病历，按第五项第 7 条整理",
    ),
    TopicRule(
        topic="床旁交班",
        clause_ids=("core18-05-06",),
        keywords=("床旁交班", "四级手术", "急危重"),
        note="四级手术与急危重床旁交班，按第五项第 6 条整理",
    ),
    TopicRule(
        topic="抢救资源",
        clause_ids=("core18-07-02",),
        keywords=("绿色通道", "抢救设备", "转诊"),
        note="抢救资源配置与绿色通道，按第七项第 2 条整理",
    ),
    TopicRule(
        topic="疑难病例组织",
        clause_ids=("core18-06-02",),
        keywords=("组织讨论", "全科", "科主任主持"),
        note="疑难病例讨论组织范围，按第六项第 2 条整理",
    ),
    TopicRule(
        topic="死亡病例范围",
        clause_ids=("core18-09-02",),
        keywords=("全科范围", "管理部门"),
        note="死亡病例讨论范围与主持，按第九项第 2 条整理",
    ),
    TopicRule(
        topic="死亡病例记录",
        clause_ids=("core18-09-03",),
        keywords=("专册记录", "死亡病例讨论结果", "主持人审核"),
        note="死亡病例讨论专册记录，按第九项第 3 条整理",
    ),
    TopicRule(
        topic="身份查对",
        clause_ids=("core18-10-02",),
        keywords=("查对身份", "床号", "双人核对"),
        note="患者身份查对与床号禁用，按第十项第 2 条整理",
    ),
    TopicRule(
        topic="术前医嘱",
        clause_ids=("core18-08-03",),
        keywords=("手术医嘱", "知情同意书"),
        note="术前讨论完成后方可开医嘱，按第八项第 3 条整理",
    ),
    TopicRule(
        topic="手术安全核查表",
        clause_ids=("core18-11-03",),
        keywords=("手术安全核查表", "核查表"),
        note="手术安全核查表纳入病历，按第十一项第 3 条整理",
    ),
    TopicRule(
        topic="新技术准入",
        clause_ids=("core18-13-03",),
        keywords=("新技术", "伦理委员会", "审核同意"),
        note="新技术新项目审批，按第十三项第 3 条整理",
    ),
    TopicRule(
        topic="危急值",
        clause_ids=("core18-14-05",),
        keywords=("危急值", "复读", "通知相关医师"),
        note="危急值接收与复读通知，按第十四项第 5 条整理",
    ),
    TopicRule(
        topic="病历修改留痕",
        clause_ids=("core18-15-04",),
        keywords=("病历修改", "修改信息"),
        note="病历修改信息可追溯，按第十五项第 4 条整理",
    ),
    TopicRule(
        topic="抗菌药物",
        clause_ids=("core18-16-02",),
        keywords=("抗菌药物", "处方权限", "分级目录"),
        note="抗菌药物分级目录与处方权限，按第十六项第 2 条整理",
    ),
    TopicRule(
        topic="用血审核",
        clause_ids=("core18-17-02",),
        keywords=("用血审核", "配血", "取血发血"),
        note="临床用血审核环节，按第十七项第 2 条整理",
    ),
    TopicRule(
        topic="诊疗信息保护",
        clause_ids=("core18-18-05",),
        keywords=("诊疗信息", "不得擅自", "向其他机构提供"),
        note="患者诊疗信息保护，按第十八项第 5 条整理",
    ),
)

#: 否定分句线索：分句里出现这些词时，该分句的关键词只作反面对照，不计入召回。
_NEGATION_CUES = (
    "不是",
    "不等于",
    "别把它当成",
    "别绕到",
    "别套到",
    "不要跟",
    "两码事",
    "两回事",
    "另外一条",
    "别混",
)
_CLAUSE_SPLIT = re.compile(r"[，,。；;！!？?、]")


_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}


def _item_order(item_no: str) -> int:
    """中文项号转层级序号：五=5、十五=15、十八=18。未知项号排最后。"""

    if item_no in _CN_DIGITS:
        return _CN_DIGITS[item_no]
    if item_no == "十":
        return 10
    if "十" in item_no:
        high, _, low = item_no.partition("十")
        return _CN_DIGITS.get(high, 1) * 10 + (_CN_DIGITS.get(low, 0) if low else 0)
    return 99


def _effective_hits(text: str) -> tuple[dict[str, tuple[str, ...]], dict[str, bool]]:
    """分句级长词优先命中：否定分句不贡献命中词与主题标签。

    逐分句做长词优先（跨全部主题的关键词池），避免「会诊单」里的「会诊」
    又把「会诊时限」拉进来；整句被「不是/两码事/别混成一条」等线索标为反面
    对照时，该分句的命中全部丢弃，这正是相似主题负样本的正确判定口径。
    """

    pool: dict[str, tuple[str, ...]] = {
        rule.topic: tuple(dict.fromkeys((*rule.keywords, rule.topic)))
        for rule in TOPIC_RULES
    }
    all_keywords = {kw for keywords in pool.values() for kw in keywords}
    hits: dict[str, list[str]] = {topic: [] for topic in pool}
    tag_hit: dict[str, bool] = {topic: False for topic in pool}

    for clause in _CLAUSE_SPLIT.split(text):
        if not clause.strip():
            continue
        if any(cue in clause for cue in _NEGATION_CUES):
            continue
        present = {kw for kw in all_keywords if kw in clause}
        effective = {
            kw
            for kw in present
            if not any(kw != other and kw in other for other in present)
        }
        for topic, keywords in pool.items():
            hits[topic].extend(kw for kw in keywords if kw in effective)
            if rule_topic_match(topic, clause):
                tag_hit[topic] = True

    return (
        {topic: tuple(dict.fromkeys(words)) for topic, words in hits.items()},
        tag_hit,
    )


def rule_topic_match(topic: str, clause: str) -> bool:
    """主题标签是否在分句中原样出现（供 ``_effective_hits`` 复用）。"""

    return bool(topic) and topic in clause


def _strength(hit_count: int, tag_match: int) -> str:
    """关联强度：主题名命中或多次关键词命中为强，单次命中为中。"""

    if (tag_match and hit_count >= 1) or hit_count >= 2:
        return STRENGTH_STRONG
    if hit_count == 1:
        return STRENGTH_MEDIUM
    return STRENGTH_WEAK


@dataclass(frozen=True)
class RecallScore:
    """候选评分：排序三因素可逐条核对。"""

    clause_id: str
    hit_count: int
    topic_match: int
    item_order: int
    topics: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "clause_id": self.clause_id,
            "hit_count": self.hit_count,
            "topic_match": self.topic_match,
            "item_order": self.item_order,
            "topics": list(self.topics),
        }


@dataclass(frozen=True)
class _Candidate:
    clause: Clause
    hit_count: int
    tag_match: int
    item_order: int
    topics: tuple[str, ...]


@dataclass
class RecallResult:
    """召回结果：命中的主题、条款、评分与关联输出。"""

    topics: list[str] = field(default_factory=list)
    clauses: list[Clause] = field(default_factory=list)
    associations: list[ClauseAssociation] = field(default_factory=list)
    scores: list[RecallScore] = field(default_factory=list)
    #: 标注语同样不允许调用方省略或改写
    note: str = field(init=False, default=ASSOCIATION_NOTE)

    @property
    def clause_ids(self) -> list[str]:
        return [clause.clause_id for clause in self.clauses]

    def to_dict(self) -> dict[str, object]:
        return {
            "topics": list(self.topics),
            "clause_ids": self.clause_ids,
            "scores": [score.to_dict() for score in self.scores],
            "associations": [association.to_dict() for association in self.associations],
            "note": self.note,
        }


def recall_clauses(text: str) -> RecallResult:
    """按关键词与主题标签召回一组候选制度条款（模型不可用时的兜底路径）。

    命中不到的议题返回空结果（不硬凑）；标注语由 ``RecallResult`` 统一强制带上。
    """

    if not text:
        return RecallResult()

    hits, tag_hit = _effective_hits(text)
    matched_rules = [rule for rule in TOPIC_RULES if hits[rule.topic]]
    if not matched_rules:
        return RecallResult()

    topics = [rule.topic for rule in matched_rules]
    candidates: dict[str, _Candidate] = {}
    for rule in matched_rules:
        keyword_count = len(hits[rule.topic])
        tag_match = 1 if tag_hit[rule.topic] else 0
        for clause_id in rule.clause_ids:
            clause = clause_by_id(clause_id)
            if clause is None:
                continue
            prev = candidates.get(clause_id)
            if prev is None:
                candidates[clause_id] = _Candidate(
                    clause=clause,
                    hit_count=keyword_count,
                    tag_match=tag_match,
                    item_order=_item_order(clause.item_no),
                    topics=(rule.topic,),
                )
            else:
                candidates[clause_id] = _Candidate(
                    clause=prev.clause,
                    hit_count=prev.hit_count + keyword_count,
                    tag_match=max(prev.tag_match, tag_match),
                    item_order=prev.item_order,
                    topics=(*prev.topics, rule.topic),
                )

    ordered = sorted(
        candidates.values(),
        key=lambda c: (-c.hit_count, -c.tag_match, c.item_order, c.clause.clause_id),
    )
    pairs = [(c.clause, _strength(c.hit_count, c.tag_match)) for c in ordered]
    return RecallResult(
        topics=topics,
        clauses=[clause for clause, _ in pairs],
        associations=build_associations(pairs),
        scores=[
            RecallScore(
                clause_id=c.clause.clause_id,
                hit_count=c.hit_count,
                topic_match=c.tag_match,
                item_order=c.item_order,
                topics=c.topics,
            )
            for c in ordered
        ],
    )


def recall_associations(text: str) -> RecallResult:
    """召回并直接产出带统一标注语的关联输出（与 ``recall_clauses`` 同源）。"""

    return recall_clauses(text)
