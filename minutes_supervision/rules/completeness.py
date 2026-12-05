"""R1 字段完备：责任岗位与期限缺一即转人工，不进写回。

依据见 ``spec.md`` 规则表 R1（标注为经验推断，依据 core_systems_18
第五项第 3 条「值班表应当涵盖与患者诊疗相关的所有岗位和时间」）。
本层不依赖模型即可跑，模型不可达时它仍是唯一可交付的判定之一。

四类问题分列输出（互不吞并）：

* ``ISSUE_MISSING_OWNER``      —— 缺责任岗位；
* ``ISSUE_MISSING_DUE``        —— 缺期限；
* ``ISSUE_ROLE_NOT_IN_ROSTER`` + :data:`ROLE_UNIDENTIFIED` —— 岗位不在参会岗位表内（岗位待指认）；
* ``ISSUE_DEADLINE_INVALID``   —— 期限早于会议日期，判非法期限进人工清单。

``check_completeness(item, roster)`` 的两个位置参数保持不变（``extract/items.py``
依赖该调用形态）；会议日期通过仅关键字参数 ``meeting_date`` 传入，用于期限下界校验。
"""

from __future__ import annotations

import re
from datetime import date

from ..models import (
    ISSUE_MISSING_DUE,
    ISSUE_MISSING_OWNER,
    ISSUE_ROLE_NOT_IN_ROSTER,
    Item,
    RosterEntry,
)

#: 岗位未命中岗位表时的标注语（与问题码并列写出，便于院办逐类补齐）。
ROLE_UNIDENTIFIED = "岗位待指认"

#: 期限早于会议日期的显式错误码：进人工清单，绝不静默丢弃。
ISSUE_DEADLINE_INVALID = "非法期限（早于会议日期）"

#: 岗位别名表：规范名 → 院内常见叫法。只作命中比对，不替院办确认候选人。
ROLE_ALIASES: dict[str, tuple[str, ...]] = {
    "院办秘书": ("院办", "办公室秘书", "院办公室"),
    "医疗质量管理科": ("质管科", "质量管理科", "医疗质量管理部"),
    "医务科": ("医务处", "医务部"),
    "设备科": ("设备处", "医学装备科"),
    "护理部": ("护理处",),
    "急诊科": ("急诊",),
    "信息科": ("信息中心", "计算机中心"),
    "药学部": ("药剂科", "药学部"),
}

_SEPARATORS = re.compile(r"[\s\-_/\\（）()·、,，:：]+")


def _norm_role(text: str) -> str:
    """岗位名归一：去空白与常见分隔符，避免「设备（科）」漏配。"""

    return _SEPARATORS.sub("", (text or "").strip())


def _role_terms(roster: list[RosterEntry]) -> set[str]:
    """参会岗位表 + 岗位别名表的归一词表（只为名册中存在的规范名登记别名）。"""

    terms: set[str] = set()
    for entry in roster:
        canonical = (entry.role or "").strip()
        if not canonical:
            continue
        terms.add(_norm_role(canonical))
        for alias in ROLE_ALIASES.get(canonical, ()):
            terms.add(_norm_role(alias))
    return terms


def _add_issue(item: Item, code: str) -> None:
    """幂等写入问题码：同一条规则被重复调用时不产生重复清单项。"""

    if code not in item.issues:
        item.issues.append(code)


def _deadline_before_meeting(due_date: str, meeting_date: str) -> bool:
    """期限严格早于会议日期即为非法；日期不可解析时不猜判。"""

    try:
        due = date.fromisoformat(due_date)
        base = date.fromisoformat(meeting_date)
    except (TypeError, ValueError):
        return False
    return due < base


def check_completeness(
    item: Item,
    roster: list[RosterEntry] | None = None,
    *,
    meeting_date: str | None = None,
) -> Item:
    """就地补齐问题码：四类字段问题分列，命中任一即 ``needs_review=True``。

    ``roster`` 为空时不判「岗位不在表内」（空名册由入站层单独降级），
    避免把名册缺失误报成岗位缺失。``meeting_date`` 缺省时跳过期限下界校验，
    两个位置参数的对外签名与既有调用方完全一致。
    """

    candidate = (item.owner_role_candidate or "").strip()
    if not candidate:
        _add_issue(item, ISSUE_MISSING_OWNER)

    due = (item.due_date or "").strip()
    if not due:
        _add_issue(item, ISSUE_MISSING_DUE)
    elif meeting_date and _deadline_before_meeting(due, meeting_date):
        _add_issue(item, ISSUE_DEADLINE_INVALID)

    if roster:
        terms = _role_terms(roster)
        if candidate and terms and _norm_role(candidate) not in terms:
            _add_issue(item, ISSUE_ROLE_NOT_IN_ROSTER)
            _add_issue(item, ROLE_UNIDENTIFIED)

    blocking = (
        ISSUE_MISSING_OWNER,
        ISSUE_MISSING_DUE,
        ISSUE_ROLE_NOT_IN_ROSTER,
        ISSUE_DEADLINE_INVALID,
    )
    if any(code in item.issues for code in blocking):
        item.needs_review = True
    return item
