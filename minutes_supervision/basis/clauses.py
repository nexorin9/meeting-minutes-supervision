"""制度条款表：条款原文逐字落库，可回指来源文件。

来源：《医疗质量安全核心制度要点》（18 项）全文，文号 **国卫医发〔2018〕8号**，
院内资产副本 ``domain/corpus/records/core_systems_18_医疗质量安全核心制度要点18项全文.html``
（配套 txt 副本 sha256 ``06e52764a21325b0e5673f92acef6d2ea2062eed171d8653a9943d80818510a8``）。

**原文逐字，不改写、不缩写**；每条原文都必须能在语料 txt 中原样检索到，
否则 ``assert_clauses_verbatim`` 报「条款与原文不符」。条款是提示，不是判决：
关联结果一律带「经验推断·制度关联提示，需人工确认」标注，且不得出现合规 / 违规类结论词。
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

DOC_NUMBER = "国卫医发〔2018〕8号"
DOC_TITLE = "医疗质量安全核心制度要点"
SOURCE_FILE = "domain/corpus/records/core_systems_18_医疗质量安全核心制度要点18项全文.html"
SOURCE_TXT_FILE = "domain/corpus/records/core_systems_18_医疗质量安全核心制度要点18项全文.txt"
SOURCE_SHA256 = "06e52764a21325b0e5673f92acef6d2ea2062eed171d8653a9943d80818510a8"

#: 所有制度关联结果强制附带的标注语
ASSOCIATION_NOTE = "经验推断·制度关联提示，需人工确认"

# 显式错误码
ERR_CLAUSE_TEXT_MISMATCH = "E_BASIS_CLAUSE_TEXT_MISMATCH"
ERR_OUTCOME_TERM = "E_BASIS_OUTCOME_TERM"
ERR_ASSOCIATION_STRENGTH = "E_BASIS_ASSOCIATION_STRENGTH"

#: 关联强度三档
STRENGTH_STRONG = "强"
STRENGTH_MEDIUM = "中"
STRENGTH_WEAK = "弱"
VALID_STRENGTHS = (STRENGTH_STRONG, STRENGTH_MEDIUM, STRENGTH_WEAK)

#: 结论词守卫黑名单：制度关联只作提示，不作判决
OUTCOME_TERMS = (
    "合规",
    "违规",
    "已完成",
    "责任判定",
    "符合要求",
    "不符合",
    "达标",
    "未达标",
)


class ClauseSourceError(ValueError):
    """条款原文与语料不符（显式错误码 ``E_BASIS_CLAUSE_TEXT_MISMATCH``）。"""

    def __init__(self, message: str, mismatched: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.code = ERR_CLAUSE_TEXT_MISMATCH
        self.mismatched = mismatched


class OutcomeTermError(ValueError):
    """关联输出命中结论词，阻断（显式错误码 ``E_BASIS_OUTCOME_TERM``）。"""

    def __init__(self, message: str, term: str = "") -> None:
        super().__init__(message)
        self.code = ERR_OUTCOME_TERM
        self.term = term


@dataclass(frozen=True)
class Clause:
    """一条制度条款：文号 + 项号 + 条号 + 原文。"""

    clause_id: str
    doc_number: str
    item_no: str
    item_title: str
    sub_no: str
    text: str
    source_file: str = SOURCE_FILE

    @property
    def citation(self) -> str:
        """引用串：文号 + 项号 + 条号，出现在导出物里可逐条回指。"""

        return f"{self.doc_number} {self.item_no}（{self.item_title}）第 {self.sub_no} 条"

    def excerpt(self, max_chars: int = 80) -> str:
        """原文摘录：只取原文前缀，保证摘录仍是原文的逐字子串。"""

        return self.text[:max_chars]

    def to_dict(self) -> dict[str, str]:
        return {
            "clause_id": self.clause_id,
            "doc_number": self.doc_number,
            "item_no": self.item_no,
            "item_title": self.item_title,
            "sub_no": self.sub_no,
            "text": self.text,
            "citation": self.citation,
            "source_file": self.source_file,
            "note": ASSOCIATION_NOTE,
        }


_CLAUSES: tuple[Clause, ...] = (
    Clause(
        clause_id="core18-05-03",
        doc_number=DOC_NUMBER,
        item_no="五",
        item_title="值班和交接班制度",
        sub_no="3",
        text="值班表应当在全院公开，值班表应当涵盖与患者诊疗相关的所有岗位和时间。",
    ),
    Clause(
        clause_id="core18-05-06",
        doc_number=DOC_NUMBER,
        item_no="五",
        item_title="值班和交接班制度",
        sub_no="6",
        text="四级手术患者手术当日和急危重患者必须床旁交班。",
    ),
    Clause(
        clause_id="core18-05-08",
        doc_number=DOC_NUMBER,
        item_no="五",
        item_title="值班和交接班制度",
        sub_no="8",
        text="交接班内容应当专册记录，并由交班人员和接班人员共同签字确认。",
    ),
    Clause(
        clause_id="core18-06-02",
        doc_number=DOC_NUMBER,
        item_no="六",
        item_title="疑难病例讨论制度",
        sub_no="2",
        text="疑难病例均应由科室或医疗管理部门组织开展讨论。讨论原则上应由科主任主持，全科人员参加。必要时邀请相关科室人员或机构外人员参加。",
    ),
    Clause(
        clause_id="core18-06-03",
        doc_number=DOC_NUMBER,
        item_no="六",
        item_title="疑难病例讨论制度",
        sub_no="3",
        text="医疗机构应统一疑难病例讨论记录的格式和模板。讨论内容应专册记录，主持人需审核并签字。讨论的结论应当记入病历。",
    ),
    Clause(
        clause_id="core18-07-04",
        doc_number=DOC_NUMBER,
        item_no="七",
        item_title="急危重患者抢救制度",
        sub_no="4",
        text="抢救完成后6小时内应当将抢救记录记入病历，记录时间应具体到分钟，主持抢救的人员应当审核并签字。",
    ),
    Clause(
        clause_id="core18-08-01",
        doc_number=DOC_NUMBER,
        item_no="八",
        item_title="术前讨论制度",
        sub_no="1",
        text="除以紧急抢救生命为目的的急诊手术外，所有住院患者手术必须实施术前讨论，术者必须参加。",
    ),
    Clause(
        clause_id="core18-08-03",
        doc_number=DOC_NUMBER,
        item_no="八",
        item_title="术前讨论制度",
        sub_no="3",
        text="术前讨论完成后，方可开具手术医嘱，签署手术知情同意书。",
    ),
    Clause(
        clause_id="core18-08-04",
        doc_number=DOC_NUMBER,
        item_no="八",
        item_title="术前讨论制度",
        sub_no="4",
        text="术前讨论的结论应当记入病历。",
    ),
    Clause(
        clause_id="core18-09-01",
        doc_number=DOC_NUMBER,
        item_no="九",
        item_title="死亡病例讨论制度",
        sub_no="1",
        text="死亡病例讨论原则上应当在患者死亡1周内完成。尸检病例在尸检报告出具后1周内必须再次讨论。",
    ),
    Clause(
        clause_id="core18-15-02",
        doc_number=DOC_NUMBER,
        item_no="十五",
        item_title="病历管理制度",
        sub_no="2",
        text="医疗机构病历书写应当做到客观、真实、准确、及时、完整、规范，并明确病历书写的格式、内容和时限。",
    ),
    Clause(
        clause_id="core18-18-04",
        doc_number=DOC_NUMBER,
        item_no="十八",
        item_title="信息安全管理制度",
        sub_no="4",
        text="医疗机构应当确保实现本机构患者诊疗信息管理全流程的安全性、真实性、连续性、完整性、稳定性、时效性、溯源性。",
    ),
    # 以下 23 条为任务 41 按金标准夹具补齐的条款：原文逐字取自同一文号语料，
    # 条款 id / 项号 / 条号与语料一致；每条仍走 assert_clauses_verbatim 自校验。
    Clause(
        clause_id="core18-01-01",
        doc_number=DOC_NUMBER,
        item_no="一",
        item_title="首诊负责制度",
        sub_no="1",
        text="明确患者在诊疗过程中不同阶段的责任主体。",
    ),
    Clause(
        clause_id="core18-01-02",
        doc_number=DOC_NUMBER,
        item_no="一",
        item_title="首诊负责制度",
        sub_no="2",
        text="保障患者诊疗过程中诊疗服务的连续性。",
    ),
    Clause(
        clause_id="core18-01-03",
        doc_number=DOC_NUMBER,
        item_no="一",
        item_title="首诊负责制度",
        sub_no="3",
        text="首诊医师应当作好医疗记录，保障医疗行为可追溯。",
    ),
    Clause(
        clause_id="core18-01-04",
        doc_number=DOC_NUMBER,
        item_no="一",
        item_title="首诊负责制度",
        sub_no="4",
        text="非本医疗机构诊疗科目范围内疾病，应告知患者或其法定代理人，并建议患者前往相应医疗机构就诊。",
    ),
    Clause(
        clause_id="core18-02-01",
        doc_number=DOC_NUMBER,
        item_no="二",
        item_title="三级查房制度",
        sub_no="1",
        text="医疗机构实行科主任领导下的三个不同级别的医师查房制度。三个不同级别的医师可以包括但不限于主任医师或副主任医师-主治医师-住院医师。",
    ),
    Clause(
        clause_id="core18-02-04",
        doc_number=DOC_NUMBER,
        item_no="二",
        item_title="三级查房制度",
        sub_no="4",
        text="医疗机构应当严格明确查房周期。工作日每天至少查房2次，非工作日每天至少查房1次，三级医师中最高级别的医师每周至少查房2次，中间级别的医师每周至少查房3次。术者必须亲自在术前和术后24小时内查房。",
    ),
    Clause(
        clause_id="core18-02-05",
        doc_number=DOC_NUMBER,
        item_no="二",
        item_title="三级查房制度",
        sub_no="5",
        text="医疗机构应当明确医师查房行为规范，尊重患者、注意仪表、保护隐私、加强沟通、规范流程。",
    ),
    Clause(
        clause_id="core18-03-02",
        doc_number=DOC_NUMBER,
        item_no="三",
        item_title="会诊制度",
        sub_no="2",
        text="按病情紧急程度，会诊分为急会诊和普通会诊。机构内急会诊应当在会诊请求发出后10分钟内到位，普通会诊应当在会诊发出后24小时内完成。",
    ),
    Clause(
        clause_id="core18-03-04",
        doc_number=DOC_NUMBER,
        item_no="三",
        item_title="会诊制度",
        sub_no="4",
        text="原则上，会诊请求人员应当陪同完成会诊，会诊情况应当在会诊单中记录。会诊意见的处置情况应当在病程中记录。",
    ),
    Clause(
        clause_id="core18-04-03",
        doc_number=DOC_NUMBER,
        item_no="四",
        item_title="分级护理制度",
        sub_no="3",
        text="医护人员应当根据患者病情和（或）自理能力变化动态调整护理级别。",
    ),
    Clause(
        clause_id="core18-04-04",
        doc_number=DOC_NUMBER,
        item_no="四",
        item_title="分级护理制度",
        sub_no="4",
        text="患者护理级别应当明确标识。",
    ),
    Clause(
        clause_id="core18-05-07",
        doc_number=DOC_NUMBER,
        item_no="五",
        item_title="值班和交接班制度",
        sub_no="7",
        text="值班期间所有的诊疗活动必须及时记入病历。",
    ),
    Clause(
        clause_id="core18-07-02",
        doc_number=DOC_NUMBER,
        item_no="七",
        item_title="急危重患者抢救制度",
        sub_no="2",
        text="医疗机构应当建立抢救资源配置与紧急调配的机制，确保各单元抢救设备和药品可用。建立绿色通道机制，确保急危重患者优先救治。医疗机构应当为非本机构诊疗范围内的急危重患者的转诊提供必要的帮助。",
    ),
    Clause(
        clause_id="core18-09-02",
        doc_number=DOC_NUMBER,
        item_no="九",
        item_title="死亡病例讨论制度",
        sub_no="2",
        text="死亡病例讨论应当在全科范围内进行，由科主任主持，必要时邀请医疗管理部门和相关科室参加。",
    ),
    Clause(
        clause_id="core18-09-03",
        doc_number=DOC_NUMBER,
        item_no="九",
        item_title="死亡病例讨论制度",
        sub_no="3",
        text="死亡病例讨论情况应当按照本机构统一制定的模板进行专册记录，由主持人审核并签字。死亡病例讨论结果应当记入病历。",
    ),
    Clause(
        clause_id="core18-10-02",
        doc_number=DOC_NUMBER,
        item_no="十",
        item_title="查对制度",
        sub_no="2",
        text="每项医疗行为都必须查对患者身份。应当至少使用两种身份查对方式，严禁将床号作为身份查对的标识。为无名患者进行诊疗活动时，须双人核对。用电子设备辨别患者身份时，仍需口语化查对。",
    ),
    Clause(
        clause_id="core18-11-03",
        doc_number=DOC_NUMBER,
        item_no="十一",
        item_title="手术安全核查制度",
        sub_no="3",
        text="手术安全核查表应当纳入病历。",
    ),
    Clause(
        clause_id="core18-13-03",
        doc_number=DOC_NUMBER,
        item_no="十三",
        item_title="新技术和新项目准入制度",
        sub_no="3",
        text="医疗机构应当建立新技术和新项目审批流程，所有新技术和新项目必须经过本机构相关技术管理委员会和医学伦理委员会审核同意后，方可开展临床应用。",
    ),
    Clause(
        clause_id="core18-14-05",
        doc_number=DOC_NUMBER,
        item_no="十四",
        item_title="危急值报告制度",
        sub_no="5",
        text="临床科室任何接收到危急值信息的人员应当准确记录、复读、确认危急值结果，并立即通知相关医师。",
    ),
    Clause(
        clause_id="core18-15-04",
        doc_number=DOC_NUMBER,
        item_no="十五",
        item_title="病历管理制度",
        sub_no="4",
        text="医疗机构应当保障病历资料安全，病历内容记录与修改信息可追溯。",
    ),
    Clause(
        clause_id="core18-16-02",
        doc_number=DOC_NUMBER,
        item_no="十六",
        item_title="抗菌药物分级管理制度",
        sub_no="2",
        text="医疗机构应当严格按照有关规定建立本机构抗菌药物分级管理目录和医师抗菌药物处方权限，并定期调整。",
    ),
    Clause(
        clause_id="core18-17-02",
        doc_number=DOC_NUMBER,
        item_no="十七",
        item_title="临床用血审核制度",
        sub_no="2",
        text="临床用血审核包括但不限于用血申请、输血治疗知情同意、适应证判断、配血、取血发血、临床输血、输血中观察和输血后管理等环节，并全程记录，保障信息可追溯，健全临床合理用血评估与结果应用制度、输血不良反应监测和处置流程。",
    ),
    Clause(
        clause_id="core18-18-05",
        doc_number=DOC_NUMBER,
        item_no="十八",
        item_title="信息安全管理制度",
        sub_no="5",
        text="医疗机构应当建立患者诊疗信息保护制度，使用患者诊疗信息应当遵循合法、依规、正当、必要的原则，不得出售或擅自向他人或其他机构提供患者诊疗信息。",
    ),
)

CLAUSES: tuple[Clause, ...] = _CLAUSES
_BY_ID = {clause.citation: clause for clause in CLAUSES}
_BY_ID.update({clause.clause_id: clause for clause in CLAUSES})


def all_clauses() -> list[Clause]:
    """返回全部条款（保持对外签名）。"""

    return list(CLAUSES)


def clause_by_id(clause_id: str) -> Clause | None:
    """按 ``core18-08-04`` 或引用串取条款（保持对外签名）。"""

    return _BY_ID.get(clause_id)


# ---------------------------------------------------------------------------
# 语料溯源：源文件定位与逐字自校验
# ---------------------------------------------------------------------------

_SOURCE_TXT_REL = Path("domain") / "corpus" / "records" / Path(SOURCE_TXT_FILE).name


def find_source_txt(start: Path | None = None) -> Path | None:
    """定位语料 txt：先看 ``MMS_CORPUS_TXT``，再从项目根向上找 ``domain/`` 资产。

    源文件在 domain/ 而非项目根，故逐层向上查找；不可达时返回 ``None``，
    由调用方（测试）决定 ``pytest.skip``，不影响产品运行时。
    """

    env_path = os.environ.get("MMS_CORPUS_TXT")
    if env_path:
        candidate = Path(env_path).expanduser()
        if candidate.is_file():
            return candidate
    here = (start or Path(__file__).resolve()).resolve()
    for parent in [here, *here.parents][:8]:
        candidate = parent / _SOURCE_TXT_REL
        if candidate.is_file():
            return candidate
    return None


def load_source_text() -> str | None:
    """读入语料 txt 原文；源文件不可达时返回 ``None``。"""

    path = find_source_txt()
    if path is None:
        return None
    return path.read_text(encoding="utf-8")


def verify_clauses_verbatim(source_text: str) -> tuple[str, ...]:
    """返回在 ``source_text`` 中逐字检索不到的条款 id 元组（不抛错）。"""

    return tuple(
        clause.clause_id for clause in CLAUSES if clause.text not in source_text
    )


def assert_clauses_verbatim(source_text: str) -> None:
    """条款表自校验：任一原文原样检索不到即报「条款与原文不符」。"""

    mismatched = verify_clauses_verbatim(source_text)
    if mismatched:
        raise ClauseSourceError(
            "条款与原文不符：" + "、".join(mismatched) + f"（{ERR_CLAUSE_TEXT_MISMATCH}）",
            mismatched,
        )


# ---------------------------------------------------------------------------
# 结论词守卫：接 rules/outcome_guard.py，缺失时本地实现等价守卫
# ---------------------------------------------------------------------------


def _flatten_text(value: object) -> str:
    """把任意输出结构摊平成可检索文本。"""

    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(f"{key} {val}" for key, val in value.items())
    if isinstance(value, (list, tuple, set, frozenset)):
        return " ".join(_flatten_text(item) for item in value)
    if hasattr(value, "__dict__"):
        return _flatten_text(vars(value))
    return str(value)


def _local_assert_no_outcome(value: object) -> None:
    """本地等价守卫：命中结论词立即阻断。"""

    text = _flatten_text(value)
    for term in OUTCOME_TERMS:
        if term in text:
            raise OutcomeTermError(
                f"结论词守卫阻断输出：命中「{term}」（{ERR_OUTCOME_TERM}）", term
            )


_rules_assert_no_outcome = None
_rules_assert_no_outcome_fields = None

try:
    from ..rules.outcome_guard import (  # type: ignore[import-not-found]
        assert_no_outcome as _rules_assert_no_outcome,
    )
except (ImportError, AttributeError):
    pass

if _rules_assert_no_outcome is None:
    try:
        from ..rules.outcome_guard import (  # type: ignore[import-not-found]
            assert_no_outcome_fields as _rules_assert_no_outcome_fields,
        )
    except (ImportError, AttributeError):
        pass

#: 守卫实现来源：规则层提供值级出口时优先复用；仅有字段名守卫时二者并用
if _rules_assert_no_outcome is not None:
    OUTCOME_GUARD_SOURCE = "rules.outcome_guard.assert_no_outcome"
elif _rules_assert_no_outcome_fields is not None:
    OUTCOME_GUARD_SOURCE = (
        "rules.outcome_guard.assert_no_outcome_fields（字段名守卫，strict=False）"
        " + basis.clauses 本地等值级守卫"
    )
else:
    OUTCOME_GUARD_SOURCE = (
        "basis.clauses 本地等价守卫（rules/outcome_guard.py 未提供结论词出口）"
    )


def assert_no_outcome(value: object) -> None:
    """结论词守卫：本地值级校验必跑，规则层守卫存在时一并复用。

    参数可为字符串、字典或 dataclass；摊平后逐词检索 ``OUTCOME_TERMS``。
    命中抛 ``OutcomeTermError``（显式错误码 ``E_BASIS_OUTCOME_TERM``）。
    规则层的字段名守卫按 ``strict=False`` 调用：制度关联输出字段不在
    Item 白名单内，但判定类字段名仍会被其阻断。
    """

    _local_assert_no_outcome(value)
    if _rules_assert_no_outcome is not None:
        try:
            _rules_assert_no_outcome(value)  # type: ignore[arg-type]
        except TypeError:
            # 规则层守卫若按字符串签名设计，退回摊平文本再校验一次
            _rules_assert_no_outcome(_flatten_text(value))  # type: ignore[arg-type]
    elif _rules_assert_no_outcome_fields is not None:
        payload = value if isinstance(value, Mapping) else {"value": _flatten_text(value)}
        _rules_assert_no_outcome_fields(payload, strict=False)


# ---------------------------------------------------------------------------
# 关联输出：统一出口强制带标注语
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ClauseAssociation:
    """条款关联输出：id / 文号 / 项号 / 条号 / 原文摘录 / 关联强度 / 标注语。

    ``note`` 用 ``init=False`` 固定为 ``ASSOCIATION_NOTE``：调用方既不能省略，
    也不能改写成别的标注语；构造时即过结论词守卫。
    """

    clause_id: str
    doc_number: str
    item_no: str
    sub_no: str
    text_excerpt: str
    strength: str
    item_title: str = ""
    note: str = field(init=False, default=ASSOCIATION_NOTE)

    def __post_init__(self) -> None:
        if self.strength not in VALID_STRENGTHS:
            raise ValueError(
                f"未知关联强度 {self.strength!r}（{ERR_ASSOCIATION_STRENGTH}）"
            )
        assert_no_outcome(self)

    def to_dict(self) -> dict[str, str]:
        return {
            "clause_id": self.clause_id,
            "doc_number": self.doc_number,
            "item_no": self.item_no,
            "item_title": self.item_title,
            "sub_no": self.sub_no,
            "text_excerpt": self.text_excerpt,
            "strength": self.strength,
            "note": self.note,
        }


def build_association(
    clause: Clause, strength: str, excerpt: str | None = None
) -> ClauseAssociation:
    """关联结果的统一出口：标注语不可省略，原文摘录必须逐字可回指。"""

    text_excerpt = clause.excerpt() if excerpt is None else excerpt
    if text_excerpt not in clause.text:
        raise ClauseSourceError(
            "条款与原文不符：摘录不是原文逐字子串"
            f"（clause_id={clause.clause_id}，{ERR_CLAUSE_TEXT_MISMATCH}）"
        )
    return ClauseAssociation(
        clause_id=clause.clause_id,
        doc_number=clause.doc_number,
        item_no=clause.item_no,
        item_title=clause.item_title,
        sub_no=clause.sub_no,
        text_excerpt=text_excerpt,
        strength=strength,
    )


def build_associations(
    pairs: Iterable[tuple[Clause, str]],
) -> list[ClauseAssociation]:
    """批量生成关联输出，逐条走同一出口。"""

    return [build_association(clause, strength) for clause, strength in pairs]
