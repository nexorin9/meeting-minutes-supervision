"""任务 13：幂等键稳定性 / 区分性 / 并发唯一约束三条断言。

幂等键是业务闭环第一道闸门：同一事项重跑必须命中同一条督办单，任一字段
变化必须是另一条；台账 stub 的 ``UNIQUE`` 语义在并发重投下只落一条。
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import replace

import pytest

from minutes_supervision.models import Item, Meeting
from minutes_supervision.writeback.idempotency import (
    IDEMPOTENCY_FIELDS,
    LedgerStub,
    key_for,
    make_key,
)


def _meeting() -> Meeting:
    return Meeting(
        batch_id="B-2026-12-01",
        meeting_id="YB-2026-018",
        meeting_date="2026-12-01",
        dept_code="YB",
    )


def _item() -> Item:
    return Item(
        item_no="ITEM-1",
        item_text="下周一前补齐设备巡检表",
        owner_role="设备科主任",
        due_date="2026-12-07",
        speaker_label="SPK3",
        status="confirmed",
        confirmed=True,
    )


def test_same_item_produces_stable_key() -> None:
    """同一事项两次生成同键：64 位十六进制、跨实例稳定。"""

    meeting, item = _meeting(), _item()
    first = key_for(item, meeting)
    second = key_for(replace(item), replace(meeting))
    assert first == second
    assert len(first) == 64 and int(first, 16) >= 0
    # 字段顺序固定：换序后签名不同
    reordered = "|".join(
        [meeting.meeting_id, meeting.batch_id, item.item_text, item.owner_role, item.due_date]
    )
    assert first != hashlib.sha256(reordered.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("field", IDEMPOTENCY_FIELDS)
def test_any_field_change_produces_different_key(field: str) -> None:
    """字段任一变化生成异键：五个字段逐个改动都不得折叠。"""

    meeting, item = _meeting(), _item()
    original = key_for(item, meeting)
    if field in ("item_text", "owner_role", "due_date"):
        changed = key_for(replace(item, **{field: f"改-{getattr(item, field)}"}), meeting)
    elif field == "batch_id":
        changed = key_for(item, replace(meeting, batch_id="B-OTHER"))
    else:
        changed = key_for(item, replace(meeting, meeting_id="YB-OTHER"))
    assert changed != original


def test_concurrent_same_key_only_lands_one_record() -> None:
    """并发重投（threading 模拟两进程）同键只落一条、回执号相同。"""

    key = key_for(_item(), _meeting())
    ledger = LedgerStub()
    threads = 8
    barrier = threading.Barrier(threads)
    outcomes: list[tuple[str, bool]] = []

    def deliver(index: int) -> None:
        barrier.wait()  # 同时起跑，放大竞态窗口
        record, created = ledger.put_if_absent(
            key, f"RC-{index}", item_no=f"ITEM-{index}", item_id=f"ID-{index}"
        )
        outcomes.append((record.receipt_no, created))

    workers = [threading.Thread(target=deliver, args=(index,)) for index in range(threads)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)

    assert len(ledger.records()) == 1
    assert sum(1 for _receipt, created in outcomes if created) == 1
    assert {receipt for receipt, _created in outcomes} == {ledger.get(key).receipt_no}

    # 重投命中既有记录：返回既有回执号，不新建
    again, created = ledger.put_if_absent(key, "RC-NEW")
    assert created is False
    assert again.receipt_no == ledger.get(key).receipt_no


def test_make_key_is_utf8_fixed_order() -> None:
    """固定字段顺序 + UTF-8：中文原样参与摘要，顺序不同即异键。"""

    params = {
        "batch_id": "批次",
        "meeting_id": "会议",
        "item_text": "事项文本",
        "owner_role": "岗位",
        "due_date": "2026-12-07",
    }
    key = make_key(**params)
    expected = hashlib.sha256("批次|会议|事项文本|岗位|2026-12-07".encode("utf-8")).hexdigest()
    assert key == expected
    assert key == make_key(**params)
    assert key != make_key(**{**params, "item_text": "事项文本（改）"})
