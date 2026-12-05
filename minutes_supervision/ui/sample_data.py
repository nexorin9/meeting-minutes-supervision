"""骨架页用的静态假数据。

只用来把版式摆出来看：会议号、科室、条目全是占位写法，不含患者标识、
住院号一类可识别信息，也不来自任何真实会议。真实数据由批处理任务灌进来。
"""

from __future__ import annotations

from ..models import Item, Meeting, RosterEntry
from .summary import RunSummary

#: 演示会议的占位三元键。
DEMO_BATCH_ID = "2026-W45-示例批次"
DEMO_MEETING_ID = "DEMO-MTG-001"
DEMO_MEETING_DATE = "2026-11-18"
DEMO_DEPT_CODE = "DEMO-01"
DEMO_DEPT_NAME = "示例科室"


def demo_meeting() -> Meeting:
    """演示用会议事实。"""

    return Meeting(
        batch_id=DEMO_BATCH_ID,
        meeting_id=DEMO_MEETING_ID,
        meeting_date=DEMO_MEETING_DATE,
        dept_code=DEMO_DEPT_CODE,
        dept_name=DEMO_DEPT_NAME,
        topic="示例院务会",
        title="示例院务会纪要（草稿）",
        roster=[
            RosterEntry(role="设备科", participant="示例参会人甲", seat="01"),
            RosterEntry(role="医务科", participant="示例参会人乙", seat="02"),
            RosterEntry(role="护理部", participant="示例参会人丙", seat="03"),
        ],
    )


def demo_items() -> list[Item]:
    """演示用督办事项：三条完整、一条缺岗位与期限。"""

    return [
        Item(
            item_no="ITEM-001",
            item_text="设备科对 CT 机房通风系统做一次全面检查，本周内出书面结论",
            owner_role="设备科",
            due_date="2026-11-20",
            due_date_raw="本周内",
            evidence_text="设备科那边本周内把通风系统检查一遍，出个书面结论",
            evidence_start_ms=13_000,
            evidence_end_ms=18_400,
            speaker_label="SPK1",
            basis_clause_ids=["core18-15-02"],
            status="pending_confirm",
            confidence=0.86,
            topic="后勤保障",
        ),
        Item(
            item_no="ITEM-002",
            item_text="医务科把危急值报告回执流程更新到院内制度汇编里",
            owner_role="医务科",
            due_date="2026-11-30",
            due_date_raw="月底前",
            evidence_text="回执那部分，医务科月底前更新到制度汇编里",
            evidence_start_ms=30_000,
            evidence_end_ms=35_200,
            speaker_label="SPK2",
            basis_clause_ids=["core18-05-08", "core18-15-02"],
            status="pending_confirm",
            confidence=0.81,
            topic="质量管理",
        ),
        Item(
            item_no="ITEM-003",
            item_text="护理部统计上月夜班人力缺口并给出排班调整建议",
            owner_role="护理部",
            due_date="2026-11-13",
            due_date_raw="下周一之前",
            evidence_text="夜班缺口让护理部先统计一下，下周一之前给个建议",
            evidence_start_ms=8_000,
            evidence_end_ms=12_600,
            speaker_label="SPK1",
            basis_clause_ids=["core18-05-03"],
            status="pending_confirm",
            confidence=0.79,
            topic="人力资源",
        ),
        Item(
            item_no="ITEM-004",
            item_text="会后再补一份材料",
            evidence_text="这个材料会后我们再补",
            evidence_start_ms=41_000,
            evidence_end_ms=44_100,
            speaker_label="SPK3",
            status="pending_confirm",
            needs_review=True,
            issues=["缺责任岗位", "缺期限"],
            confidence=0.41,
            topic="待归类议题",
        ),
    ]


def demo_items_bulk(count: int) -> list[Item]:
    """演示用的大批量事项：用来验证超阈值时的分批导出提示。"""

    base = demo_items()
    items: list[Item] = []
    for index in range(count):
        template = base[index % len(base)]
        items.append(
            Item(
                item_no=f"ITEM-{index + 1:04d}",
                item_text=f"{template.item_text}（第 {index + 1} 条）",
                owner_role=template.owner_role,
                due_date=template.due_date,
                due_date_raw=template.due_date_raw,
                evidence_text=template.evidence_text,
                evidence_start_ms=template.evidence_start_ms,
                evidence_end_ms=template.evidence_end_ms,
                speaker_label=template.speaker_label,
                basis_clause_ids=list(template.basis_clause_ids),
                status=template.status,
                needs_review=template.needs_review,
                issues=list(template.issues),
                confidence=template.confidence,
                topic=template.topic,
            )
        )
    return items


def demo_summary(items: list[Item] | None = None) -> RunSummary:
    """演示用运行摘要：事项数与待判定数按传入的事项算，不写死。"""

    items = items if items is not None else demo_items()
    return RunSummary(
        batch_id=DEMO_BATCH_ID,
        meeting_id=DEMO_MEETING_ID,
        meeting_date=DEMO_MEETING_DATE,
        dept_name=DEMO_DEPT_NAME,
        track_count=2,
        segment_count=10,
        item_count=len(items),
        pending_count=sum(1 for item in items if item.needs_review),
        degraded_count=0,
        elapsed_ms=1_800,
    )
