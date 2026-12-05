"""期限归一：会上说的相对表述 → 写回督办系统要用的绝对日期。

院务会上说「下周一之前」「本月底前」「两周内」，写回体里必须是绝对日期。
归一不了就把原话原样留着并标 ``needs_review``，**绝不填一个猜的日期**。

归一结果同时给出置信度：绝对日期高、相对表述按歧义度降级、跨月边界低。
工作日历按周一至周五计算（不含法定节假日表；院历节假日可由调用方通过
``holidays`` 关键字参数覆盖）。

``normalize_deadline(raw, meeting_date)`` 两个位置参数保持不变，新增能力
全部走仅关键字参数；``DeadlineResult.resolved`` / ``.date_text`` 兼容既有调用方。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

WEEKDAY_NAMES = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

#: 「两周内」「十个工作日内」等中文数字表述。
CN_NUMERALS = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
COUNT_PATTERN = r"(?:\d+|[一两二三四五六七八九十]+)"

ABSOLUTE_PATTERNS = (
    re.compile(r"(?P<year>\d{4})[-/年](?P<month>\d{1,2})[-/月](?P<day>\d{1,2})日?"),
    re.compile(r"(?P<month>\d{1,2})月(?P<day>\d{1,2})日"),
)

# --- 显式置信度与错误码 ---------------------------------------------------

CONFIDENCE_ABSOLUTE = 0.95       # 直接说出绝对日期
CONFIDENCE_RELATIVE = 0.75       # 单义相对表述（下周X / N 个工作日内）
CONFIDENCE_AMBIGUOUS = 0.60      # 有歧义的相对表述（本周内 / 本月底 / N 天内）
CONFIDENCE_CROSS_MONTH = 0.45    # 跨月边界，需人工确认
CONFIDENCE_UNRESOLVED = 0.0      # 归一失败，保留原话不猜

DEADLINE_OK = "deadline_ok"
DEADLINE_EMPTY = "deadline_empty"
DEADLINE_BAD_BASE = "deadline_base_invalid"
DEADLINE_UNRESOLVED = "deadline_unresolved"


@dataclass
class DeadlineResult:
    """期限归一结果。

    ``raw`` 原样保留会上表述；``needs_review`` 在归一失败时恒为 True；
    ``resolved`` 仍是既有调用方使用的只读属性。
    """

    date_text: str | None
    confidence: float = 0.0
    reason: str = ""
    raw: str = ""
    needs_review: bool = False
    code: str = ""

    def __post_init__(self) -> None:
        if not self.resolved:
            self.needs_review = True
            self.code = self.code or DEADLINE_UNRESOLVED

    @property
    def resolved(self) -> bool:
        """是否归一出绝对日期。"""

        return bool(self.date_text)


def _parse_absolute(text: str, base: date) -> DeadlineResult | None:
    """绝对日期：高置信度，不因跨月降级。"""

    for pattern in ABSOLUTE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        groups = match.groupdict()
        try:
            if "year" in groups and groups.get("year"):
                year = int(groups["year"])
            else:
                year = base.year
            parsed = date(year, int(groups["month"]), int(groups["day"]))
        except (TypeError, ValueError):
            continue
        return DeadlineResult(
            date_text=parsed.isoformat(),
            confidence=CONFIDENCE_ABSOLUTE,
            reason="绝对日期",
            raw=text,
            code=DEADLINE_OK,
        )
    return None


def _relative(
    target: date,
    base: date,
    text: str,
    *,
    confidence: float,
    reason: str,
) -> DeadlineResult:
    """构造相对表述结果；跨月边界降为低置信并写入原因。"""

    if target.month != base.month or target.year != base.year:
        confidence = min(confidence, CONFIDENCE_CROSS_MONTH)
        reason = f"{reason}；跨月边界，置信度降级"
    return DeadlineResult(
        date_text=target.isoformat(),
        confidence=confidence,
        reason=reason,
        raw=text,
        code=DEADLINE_OK,
    )


def _weekday_in_current_week(base: date, weekday: int) -> date:
    """本周指定工作日；周末表态时顺延到下周同一工作日，不早于会议日期。"""

    days_ahead = (weekday - base.weekday()) % 7
    return base + timedelta(days=days_ahead)


def _week_after(base: date, weekday: int) -> date:
    """「下周X」：下周（周一起算）里的第 weekday 天。"""

    next_monday = base + timedelta(days=7 - base.weekday())
    return next_monday + timedelta(days=weekday)


def _month_end(base: date) -> date:
    """当月最后一天。"""

    return (base.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def _parse_count(value: str) -> int | None:
    """解析阿拉伯数字或「两 / 十 / 十五」等中文数字。"""

    if value.isdigit():
        return int(value)
    if "十" in value:
        left, _, right = value.partition("十")
        tens = CN_NUMERALS.get(left, 1) if left else 1
        return tens * 10 + (CN_NUMERALS.get(right, 0) if right else 0)
    return CN_NUMERALS.get(value)


def _add_business_days(
    base: date,
    count: int,
    holidays: Iterable[date] | None = None,
) -> date:
    """从会议日期次日起累加院历工作日（周六日与院历假日不计）。"""

    closed = set(holidays or ())
    current = base
    remaining = count
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5 and current not in closed:
            remaining -= 1
    return current


def normalize_deadline(
    raw: str,
    meeting_date: str,
    *,
    holidays: Iterable[date] | None = None,
) -> DeadlineResult:
    """把期限原话归一为绝对日期。

    ``meeting_date`` 形如 ``YYYY-MM-DD``；归一基准是会议日期。
    ``holidays`` 为院历节假日（``date`` 集合），只影响「N 个工作日内」。
    归一失败返回 ``date_text=None`` / ``needs_review=True``，原话留在 ``raw``。
    """

    text = (raw or "").strip()
    if not text:
        return DeadlineResult(
            date_text=None, confidence=CONFIDENCE_UNRESOLVED,
            reason="期限为空", raw=text, code=DEADLINE_EMPTY,
        )

    try:
        base = date.fromisoformat(meeting_date)
    except (TypeError, ValueError):
        return DeadlineResult(
            date_text=None, confidence=CONFIDENCE_UNRESOLVED,
            reason="会议日期不可用，无法归一", raw=text, code=DEADLINE_BAD_BASE,
        )

    absolute = _parse_absolute(text, base)
    if absolute is not None:
        return absolute

    # 「下个月10号前」：口语用「号」而非「日」，且跨月需翻年。
    match = re.search(r"下个?月\s*(\d{1,2})\s*[号日]", text)
    if match:
        year, month = base.year, base.month + 1
        if month > 12:
            month, year = 1, year + 1
        try:
            target = date(year, month, int(match.group(1)))
        except ValueError:
            pass
        else:
            return _relative(
                target, base, text,
                confidence=CONFIDENCE_AMBIGUOUS, reason="下个月具体日",
            )

    match = re.search(r"下(?:个)?(?:周|星期)([一二三四五六日天])", text)
    if match:
        target = _week_after(base, WEEKDAY_NAMES[match.group(1)])
        return _relative(target, base, text, confidence=CONFIDENCE_RELATIVE, reason="下周指定工作日")

    # 「下周前」只说下周，未指定星期几：按下周一归一并降级为歧义表述，不猜具体某天。
    if re.search(r"下(?:个)?(?:周|星期)(?:之?前|之内|内)", text):
        target = _week_after(base, 0)
        return _relative(
            target, base, text,
            confidence=CONFIDENCE_AMBIGUOUS, reason="下周（未指定星期）",
        )

    match = re.search(r"(?:本周|这周|本星期|这星期)([一二三四五六日天]?)", text)
    if match:
        token = match.group(1)
        if token:
            target = _weekday_in_current_week(base, WEEKDAY_NAMES[token])
        else:
            target = _weekday_in_current_week(base, 4)
        return _relative(target, base, text, confidence=CONFIDENCE_AMBIGUOUS, reason="本周内")

    if re.search(r"月底|月末", text):
        return _relative(
            _month_end(base), base, text,
            confidence=CONFIDENCE_AMBIGUOUS, reason="月底前（本月底）",
        )

    match = re.search(rf"({COUNT_PATTERN})\s*个?工作日", text)
    if match:
        count = _parse_count(match.group(1))
        if count is not None:
            target = _add_business_days(base, count, holidays)
            return _relative(target, base, text, confidence=CONFIDENCE_RELATIVE, reason="N 个工作日内")

    match = re.search(rf"({COUNT_PATTERN})\s*(?:个?)?(天|日|周|星期)", text)
    if match:
        count = _parse_count(match.group(1))
        if count is None:
            count = 1
        days = count * 7 if match.group(2) in {"周", "星期"} else count
        return _relative(
            base + timedelta(days=days), base, text,
            confidence=CONFIDENCE_AMBIGUOUS, reason="N 天/周内",
        )

    if "今天" in text:
        return _relative(base, base, text, confidence=CONFIDENCE_RELATIVE, reason="今天")
    if "明天" in text:
        return _relative(base + timedelta(days=1), base, text, confidence=CONFIDENCE_RELATIVE, reason="明天")
    if "后天" in text:
        return _relative(base + timedelta(days=2), base, text, confidence=CONFIDENCE_RELATIVE, reason="后天")

    return DeadlineResult(
        date_text=None, confidence=CONFIDENCE_UNRESOLVED,
        reason="期限表述无法归一", raw=text, code=DEADLINE_UNRESOLVED,
    )
