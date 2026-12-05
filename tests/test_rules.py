"""任务 10 / 34 / 35 / 36 / 37：M6 确定性规则层正负例断言。

规则给否决权：R1 四类字段问题分列、R2 证据可定位、期限相对表述归一、
R8 标识形态标注、R9 输出无结论字段。每条规则都给正例与负例，
不依赖模型即可运行。语料口径对齐 ``spec.md`` 规则表与 core_systems_18
第五项第 3 条「值班表应当涵盖与患者诊疗相关的所有岗位和时间」。
"""

from __future__ import annotations

from datetime import date

import pytest

from minutes_supervision.models import (
    ISSUE_EVIDENCE_NOT_FOUND,
    ISSUE_EVIDENCE_RANGE_INVALID,
    ISSUE_MISSING_DUE,
    ISSUE_MISSING_OWNER,
    ISSUE_ROLE_NOT_IN_ROSTER,
    Item,
    RosterEntry,
    Segment,
)
from minutes_supervision.rules.completeness import (
    ISSUE_DEADLINE_INVALID,
    ROLE_UNIDENTIFIED,
    check_completeness,
)
from minutes_supervision.rules.deadline import (
    CONFIDENCE_ABSOLUTE,
    CONFIDENCE_AMBIGUOUS,
    CONFIDENCE_CROSS_MONTH,
    CONFIDENCE_RELATIVE,
    CONFIDENCE_UNRESOLVED,
    DEADLINE_UNRESOLVED,
    normalize_deadline,
)
from minutes_supervision.rules.evidence import (
    WARN_EVIDENCE_OFFSET,
    build_index,
    check_evidence,
    evidence_warnings,
    locate_quote,
)
from minutes_supervision.rules.outcome_guard import (
    R9_OUTCOME_FIELD_FORBIDDEN,
    R9_OUTPUT_FIELD_NOT_ALLOWED,
    OutcomeFieldError,
    assert_no_outcome_fields,
    find_violations,
)
from minutes_supervision.rules.pii import (
    KIND_BED_NO,
    KIND_ID_CARD,
    KIND_INPATIENT_NO,
    KIND_MOBILE,
    KIND_NAME,
    PII_NEEDS_MANUAL_MASK,
    annotate_pii,
    mark_export_text,
    scan_pii,
    scan_segments,
)

ROSTER = [
    RosterEntry(role="设备科", participant="邵彧", seat="主录", dept="设备科"),
    RosterEntry(role="医务科", participant="蔺玥", seat="补录", dept="医务科"),
    RosterEntry(role="护理部", dept="护理部"),
    RosterEntry(role="医疗质量管理科", dept="医疗质量管理科"),
    RosterEntry(role="院办秘书", dept="院办"),
]

MEETING_DATE = "2026-11-12"


def make_item(**overrides: object) -> Item:
    """构造字段齐备的基准事项，测试只覆盖差异字段。"""

    values: dict[str, object] = {
        "item_no": "B1-01",
        "item_text": "补齐全院急诊设备巡检记录",
        "owner_role_candidate": "设备科",
        "due_date": "2026-11-20",
        "evidence_text": "设备科这边，下周五之前把全院急诊设备的巡检记录补齐",
        "evidence_start_ms": 13800,
        "evidence_end_ms": 19600,
    }
    values.update(overrides)
    return Item(**values)  # type: ignore[arg-type]


# --- R1 字段完备：四类问题正例与负例 -------------------------------------

def test_r1_missing_owner_positive_and_negative() -> None:
    """缺岗位命中缺责任岗位；岗位齐备则不命中。"""

    missing = check_completeness(make_item(owner_role_candidate=""), ROSTER)
    assert ISSUE_MISSING_OWNER in missing.issues
    assert missing.needs_review is True

    complete = check_completeness(make_item(), ROSTER)
    assert ISSUE_MISSING_OWNER not in complete.issues


def test_r1_missing_due_positive_and_negative() -> None:
    """缺期限命中缺期限；期限齐备则不命中。"""

    missing = check_completeness(make_item(due_date=None), ROSTER)
    assert ISSUE_MISSING_DUE in missing.issues
    assert missing.needs_review is True

    complete = check_completeness(make_item(), ROSTER)
    assert ISSUE_MISSING_DUE not in complete.issues


def test_r1_role_not_in_roster_positive_and_negative() -> None:
    """岗位不在表内标岗位待指认；岗位名或别名命中岗位表则放行。"""

    outsider = check_completeness(make_item(owner_role_candidate="后勤保障科"), ROSTER)
    assert ISSUE_ROLE_NOT_IN_ROSTER in outsider.issues
    assert ROLE_UNIDENTIFIED in outsider.issues
    assert outsider.needs_review is True

    by_alias = check_completeness(make_item(owner_role_candidate="质管科"), ROSTER)
    assert ISSUE_ROLE_NOT_IN_ROSTER not in by_alias.issues
    assert ROLE_UNIDENTIFIED not in by_alias.issues
    assert by_alias.needs_review is False


def test_r1_illegal_deadline_positive_and_negative() -> None:
    """期限早于会议日期进人工清单；等于或晚于会议日期合法。"""

    early = check_completeness(
        make_item(due_date="2026-11-10"), ROSTER, meeting_date=MEETING_DATE
    )
    assert ISSUE_DEADLINE_INVALID in early.issues
    assert early.needs_review is True

    same_day = check_completeness(
        make_item(due_date=MEETING_DATE), ROSTER, meeting_date=MEETING_DATE
    )
    later = check_completeness(make_item(), ROSTER, meeting_date=MEETING_DATE)
    assert ISSUE_DEADLINE_INVALID not in same_day.issues
    assert ISSUE_DEADLINE_INVALID not in later.issues


def test_r1_four_categories_are_reported_separately() -> None:
    """四类问题分列输出，互不吞并；齐备事项问题清单为空。"""

    only_owner = check_completeness(make_item(owner_role_candidate=""), ROSTER, meeting_date=MEETING_DATE)
    only_due = check_completeness(make_item(due_date=None), ROSTER, meeting_date=MEETING_DATE)
    only_role = check_completeness(
        make_item(owner_role_candidate="后勤保障科"), ROSTER, meeting_date=MEETING_DATE
    )
    only_deadline = check_completeness(
        make_item(due_date="2026-11-01"), ROSTER, meeting_date=MEETING_DATE
    )

    assert ISSUE_MISSING_OWNER in only_owner.issues
    assert ISSUE_MISSING_DUE in only_due.issues
    assert {ISSUE_ROLE_NOT_IN_ROSTER, ROLE_UNIDENTIFIED} <= set(only_role.issues)
    assert ISSUE_DEADLINE_INVALID in only_deadline.issues

    # 四类互不吞并：缺岗位不误报岗位不在表内，缺期限不误报期限非法。
    assert ISSUE_ROLE_NOT_IN_ROSTER not in only_owner.issues
    assert ISSUE_DEADLINE_INVALID not in only_due.issues
    assert ISSUE_MISSING_OWNER not in only_role.issues
    assert ISSUE_MISSING_DUE not in only_deadline.issues

    clean = check_completeness(make_item(), ROSTER, meeting_date=MEETING_DATE)
    assert clean.issues == []


def test_r1_two_positional_arguments_remain_compatible() -> None:
    """历史调用形态 ``check_completeness(item, roster)`` 仍然可用。"""

    item = check_completeness(make_item(), ROSTER)
    assert item.issues == []


# --- R2 证据可定位：合法 / 越界 / 文字改写 / 空引文 ----------------------

def make_index() -> object:
    segments = [
        Segment(index=0, start_ms=0, end_ms=4600, text="各位领导好，今天开院务会。", speaker="SPK1"),
        Segment(
            index=1,
            start_ms=13800,
            end_ms=19600,
            text="设备科这边，下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。",
            speaker="SPK3",
        ),
    ]
    return build_index(segments)


def test_r2_legal_interval_and_quote_location() -> None:
    """合法区间 + 原话可定位：给字符区间，不产问题码。"""

    index = make_index()  # type: ignore[arg-type]
    quote = "设备科这边，下周五之前把全院急诊设备的巡检记录补齐"
    located = locate_quote(index, quote)  # type: ignore[arg-type]
    assert located is not None
    char_start, char_end, segment = located
    assert index.text[char_start:char_end] == quote  # type: ignore[attr-defined]
    assert segment.start_ms == 13800 and segment.end_ms == 19600

    item = make_item(evidence_start_ms=None, evidence_end_ms=None, speaker_label=None)
    checked = check_evidence(item, index, duration_ms=36000)  # type: ignore[arg-type]
    assert checked.issues == []
    assert checked.evidence_start_ms == 13800 and checked.evidence_end_ms == 19600
    assert checked.speaker_label == "SPK3"


def test_r2_out_of_range_intervals() -> None:
    """起点为负 / 终点不越界失败 / 终点不大于起点 / 顺序逆行均判区间非法。"""

    index = make_index()  # type: ignore[arg-type]
    negative = check_evidence(make_item(evidence_start_ms=-1), index, duration_ms=36000)  # type: ignore[arg-type]
    assert ISSUE_EVIDENCE_RANGE_INVALID in negative.issues
    assert negative.needs_review is True

    too_long = check_evidence(make_item(evidence_end_ms=40000), index, duration_ms=36000)  # type: ignore[arg-type]
    assert ISSUE_EVIDENCE_RANGE_INVALID in too_long.issues

    empty_span = check_evidence(
        make_item(evidence_start_ms=14000, evidence_end_ms=14000), index, duration_ms=36000  # type: ignore[arg-type]
    )
    assert ISSUE_EVIDENCE_RANGE_INVALID in empty_span.issues

    backward = check_evidence(
        make_item(evidence_start_ms=10000, evidence_end_ms=12000),
        index,
        duration_ms=36000,
        previous_start_ms=15000,
    )  # type: ignore[arg-type]
    assert ISSUE_EVIDENCE_RANGE_INVALID in backward.issues


def test_r2_rewritten_quote_is_not_locatable() -> None:
    """文字改写后检索不到原话：标证据不可定位并转人工。"""

    index = make_index()  # type: ignore[arg-type]
    item = make_item(evidence_text="设备科把巡检记录补齐了")
    checked = check_evidence(item, index, duration_ms=36000)  # type: ignore[arg-type]
    assert ISSUE_EVIDENCE_NOT_FOUND in checked.issues
    assert checked.needs_review is True


def test_r2_empty_quote_is_not_locatable() -> None:
    """空引文等同证据不可定位，不回填任何秒点。"""

    index = make_index()  # type: ignore[arg-type]
    item = make_item(evidence_text="", evidence_start_ms=None, evidence_end_ms=None)
    checked = check_evidence(item, index, duration_ms=36000)  # type: ignore[arg-type]
    assert ISSUE_EVIDENCE_NOT_FOUND in checked.issues
    assert checked.evidence_start_ms is None


def test_r2_offset_warn_is_recorded_without_blocking() -> None:
    """字符区间偏差超阈值记 warn 到运行摘要，但不判证据不可定位。"""

    index = make_index()  # type: ignore[arg-type]
    item = make_item(evidence_start_ms=None, evidence_end_ms=None)
    checked = check_evidence(
        item, index, duration_ms=36000, expected_char_range=(0, 12)  # type: ignore[arg-type]
    )
    assert WARN_EVIDENCE_OFFSET in checked.issues
    assert index.warnings  # type: ignore[attr-defined]
    assert evidence_warnings([checked])
    assert ISSUE_EVIDENCE_NOT_FOUND not in checked.issues
    assert checked.needs_review is False


# --- 期限归一：五类相对表述 + 绝对日期 + 无法归一 ------------------------

def test_deadline_this_week_is_resolved_with_ambiguous_confidence() -> None:
    """本周内 → 本周周五（2026-11-13），歧义表述置信度降级。"""

    result = normalize_deadline("本周内完成", MEETING_DATE)
    assert result.resolved is True and result.date_text == "2026-11-13"
    assert result.confidence == pytest.approx(CONFIDENCE_AMBIGUOUS)
    assert result.needs_review is False


def test_deadline_next_week_named_day_is_resolved() -> None:
    """下周一之前 → 2026-11-16，相对表述置信度低于绝对日期。"""

    result = normalize_deadline("下周一之前", MEETING_DATE)
    assert result.resolved is True and result.date_text == "2026-11-16"
    assert result.confidence == pytest.approx(CONFIDENCE_RELATIVE)
    assert result.confidence < CONFIDENCE_ABSOLUTE


def test_deadline_month_end_variants_are_resolved() -> None:
    """本月底 / 月底前 → 同一不变的绝对日期 2026-11-30。"""

    for raw in ("本月底", "月底前", "这个月底之前"):
        result = normalize_deadline(raw, MEETING_DATE)
        assert result.resolved is True and result.date_text == "2026-11-30"
        assert result.confidence <= CONFIDENCE_AMBIGUOUS


def test_deadline_business_days_use_calendar() -> None:
    """N 个工作日内按周末跳过；院历假日可由调用方覆盖。"""

    result = normalize_deadline("3个工作日内", MEETING_DATE)
    assert result.resolved is True and result.date_text == "2026-11-17"
    with_holiday = normalize_deadline(
        "3个工作日内", MEETING_DATE, holidays={date(2026, 11, 17)}
    )
    assert with_holiday.resolved is True and with_holiday.date_text == "2026-11-18"


def test_deadline_relative_days_and_weeks_are_resolved() -> None:
    """N 天内 / 两周内 → 按自然日累加。"""

    days = normalize_deadline("5天内", MEETING_DATE)
    weeks = normalize_deadline("两周内", MEETING_DATE)
    assert days.resolved is True and days.date_text == "2026-11-17"
    assert weeks.resolved is True and weeks.date_text == "2026-11-26"


def test_deadline_absolute_date_is_high_confidence() -> None:
    """绝对日期高置信，且不受跨月降级影响。"""

    result = normalize_deadline("2026年11月20日之前", MEETING_DATE)
    assert result.resolved is True and result.date_text == "2026-11-20"
    assert result.confidence == pytest.approx(CONFIDENCE_ABSOLUTE)


def test_deadline_cross_month_is_low_confidence() -> None:
    """周末会议说下周三跨到次月：低置信度，需人工确认。"""

    result = normalize_deadline("下周三之前", "2026-11-28")
    assert result.resolved is True and result.date_text == "2026-12-02"
    assert result.confidence <= CONFIDENCE_CROSS_MONTH
    assert "跨月" in result.reason


def test_deadline_unresolved_keeps_raw_and_marks_needs_review() -> None:
    """归一失败：原话原样保留、needs_review=True，绝不给猜测日期。"""

    result = normalize_deadline("看情况吧", MEETING_DATE)
    assert result.resolved is False and result.date_text is None
    assert result.needs_review is True and result.confidence == CONFIDENCE_UNRESOLVED
    assert result.raw == "看情况吧" and result.code == DEADLINE_UNRESOLVED
    assert normalize_deadline("", MEETING_DATE).needs_review is True


# --- R8 标识形态：四类命中 + 误报控制 -----------------------------------

def test_r8_inpatient_and_bed_number_hits() -> None:
    """住院号 / 床号命中且标注需人工脱敏，带命中秒点。"""

    text = "患者住院号：12345678，床号：12，明天复查。"
    hits = scan_pii(text, start_ms=1000, end_ms=5000)
    kinds = {hit.kind for hit in hits}
    assert KIND_INPATIENT_NO in kinds and KIND_BED_NO in kinds
    assert all(hit.label.startswith(PII_NEEDS_MANUAL_MASK) for hit in hits)
    assert all(1000 <= hit.start_ms <= hit.end_ms <= 5000 for hit in hits)


def test_r8_id_card_and_mobile_hits() -> None:
    """身份证（校验位通过）/ 手机号命中，原文不静默删除。"""

    text = "身份证号 11010519491231002X，联系电话 13800138000。"
    hits = scan_pii(text, start_ms=2000, end_ms=6000)
    kinds = {hit.kind for hit in hits}
    assert KIND_ID_CARD in kinds and KIND_MOBILE in kinds
    marked, found = mark_export_text(text, start_ms=2000, end_ms=6000)
    assert PII_NEEDS_MANUAL_MASK in marked
    assert "11010519491231002X" in marked and "13800138000" in marked
    assert len(found) == len(hits)


def test_r8_name_field_hit() -> None:
    """姓名字段形态命中；一般叙述中的「患者安全」不误判。"""

    hits = scan_pii("患者姓名：张三，住院号：12345678", start_ms=0, end_ms=4000)
    assert any(hit.kind == KIND_NAME and hit.text == "张三" for hit in hits)
    assert annotate_pii("患者姓名：张三", hits=[]) == "患者姓名：张三"
    assert scan_pii("患者安全是底线，请各科室落实。") == []


def test_r8_no_false_positive_on_equipment_or_dept_codes() -> None:
    """设备编号 / 科室编号不是标识形态。"""

    assert scan_pii("设备编号：SB-2026-018，设备位：主录-1") == []
    assert scan_pii("科室编号：YW-0031，院办秘书参会") == []


def test_r8_no_false_positive_on_amount_or_date() -> None:
    """金额与日期不是标识形态，11 位数字金额不冒充手机号。"""

    assert scan_pii("金额：13800138000元，会议日期：2026-11-12") == []
    assert scan_pii("预算 20261112 元，住院号栏未填") == []


def test_r8_scan_segments_keeps_each_segment_seconds() -> None:
    """跨分段扫描不拼接标识，秒点落在所属分段内。"""

    segments = [
        Segment(index=0, start_ms=1000, end_ms=3000, text="先说制度。", speaker="SPK1"),
        Segment(index=1, start_ms=4000, end_ms=8000, text="住院号：12345678，请核对。", speaker="SPK2"),
    ]
    hits = scan_segments(segments)
    assert len(hits) == 1
    assert hits[0].kind == KIND_INPATIENT_NO
    assert 4000 <= hits[0].start_ms <= hits[0].end_ms <= 8000


# --- R9 无结论字段守卫 ----------------------------------------------------

def test_r9_existing_item_payload_passes_and_mentions_in_values_do_not() -> None:
    """既有字段白名单通过；字段值里出现「结论」提示语不构成结论字段。"""

    item = make_item(basis_note="制度条款为提示，不是结论")
    payload = item.to_dict()
    assert find_violations(payload) == []
    assert assert_no_outcome_fields(payload) is payload


def test_r9_forbidden_outcome_fields_block_export() -> None:
    """合规 / 责任判定 / completed 类字段一律阻断，给出显式错误码。"""

    for field in ("合规", "是否违规", "已完成", "责任判定", "是否成立", "completed", "is_compliant"):
        with pytest.raises(OutcomeFieldError) as excinfo:
            assert_no_outcome_fields({"items": [{"item_no": "B1-01", field: True}]})
        assert excinfo.value.code == R9_OUTCOME_FIELD_FORBIDDEN


def test_r9_unknown_field_is_rejected_in_strict_mode() -> None:
    """白名单外的字段在严格模式阻断，宽松模式仅放过未知字段不放过判定字段。"""

    with pytest.raises(OutcomeFieldError) as excinfo:
        assert_no_outcome_fields({"item_no": "B1-01", "new_field": "x"})
    assert excinfo.value.code == R9_OUTPUT_FIELD_NOT_ALLOWED

    assert_no_outcome_fields({"item_no": "B1-01", "new_field": "x"}, strict=False)
    with pytest.raises(OutcomeFieldError):
        assert_no_outcome_fields({"item_no": "B1-01", "合规": True}, strict=False)
