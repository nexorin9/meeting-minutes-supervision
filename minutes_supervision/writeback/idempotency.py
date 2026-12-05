"""写回幂等键与本地台账 stub（M9 / 任务 13）。

幂等键固定为 ``sha256(batch_id|meeting_id|item_text|owner_role|due_date)``：
字段顺序固定、分隔符固定、UTF-8 编码固定，因此同一事项重跑不变、任一字段
变化即异键。输出是 64 位小写十六进制串，可直接作为台账唯一约束的键值。

:class:`LedgerStub` 是**本轮本地 stub**：用互斥锁把「查重 + 写入」做成原子操作，
语义等同台账上的 ``UNIQUE(idempotency_key)``。重投命中既有键时返回既有回执号、
不新建记录；任务 48 的 SQLite ledger 接手后，同一语义由数据库唯一索引保证。
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..models import STATUS_RECEIPTED, Item, Meeting

#: 幂等键字段顺序（spec.md「幂等与并发重试」）：顺序不可调整。
IDEMPOTENCY_FIELDS: tuple[str, ...] = (
    "batch_id",
    "meeting_id",
    "item_text",
    "owner_role",
    "due_date",
)
SEPARATOR = "|"


def utc_now() -> str:
    """审计 / 回执时间戳：UTC ISO-8601，秒级精度。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value: Any) -> str:
    """字段归一：``None`` 视作空串，其余按 str 处理；不改变字段区分性。"""
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def make_key(
    *,
    batch_id: str,
    meeting_id: str,
    item_text: str,
    owner_role: str | None,
    due_date: str | None,
) -> str:
    """按固定顺序拼接待签串并返回 sha256 十六进制摘要。

    签名为纯函数：不做 trim、不做大小写折叠，避免把两个不同事项折叠成同键。
    """

    parts = (
        _text(batch_id),
        _text(meeting_id),
        _text(item_text),
        _text(owner_role),
        _text(due_date),
    )
    raw = SEPARATOR.join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def key_for(item: Item, meeting: Meeting) -> str:
    """从内部模型直接生成幂等键（写回客户端与重放入口的统一入口）。"""
    return make_key(
        batch_id=meeting.batch_id,
        meeting_id=meeting.meeting_id,
        item_text=item.item_text,
        owner_role=item.owner_role,
        due_date=item.due_date,
    )


@dataclass(frozen=True)
class LedgerRecord:
    """台账一行：幂等键唯一，绑定回执号与单据号。"""

    idempotency_key: str
    receipt_no: str
    item_no: str = ""
    item_id: str = ""
    written_at: str = ""
    status: str = STATUS_RECEIPTED

    def to_dict(self) -> dict[str, Any]:
        return {
            "idempotency_key": self.idempotency_key,
            "receipt_no": self.receipt_no,
            "item_no": self.item_no,
            "item_id": self.item_id,
            "written_at": self.written_at,
            "status": self.status,
        }


class LedgerStub:
    """本地幂等台账 stub，任务 48 的 SQLite ledger 接手。

    ``put_if_absent`` 是唯一的写入口：在锁内完成查重与插入，天然满足
    「幂等键作为台账唯一约束」。并发重投只有一个线程会拿到 ``created=True``，
    其余线程拿到同一条既有记录（含既有回执号）。
    """

    def __init__(self) -> None:
        self._records: dict[str, LedgerRecord] = {}
        self._lock = threading.Lock()
        #: 审计行缓冲：撤回状态迁移写这里，供任务 48 / 50 的审计链接手。
        self.audit_lines: list[dict[str, Any]] = []

    def get(self, key: str) -> LedgerRecord | None:
        """按幂等键查既有记录；不存在返回 ``None``。"""
        with self._lock:
            return self._records.get(key)

    def put_if_absent(
        self,
        key: str,
        receipt_no: str,
        *,
        item_no: str = "",
        item_id: str = "",
        written_at: str = "",
    ) -> tuple[LedgerRecord, bool]:
        """原子写入一行；返回 ``(记录, 是否新建)``。

        命中既有键时直接返回既有记录（``created=False``），调用方据此返回
        既有回执号，不新建单据、不改写既有状态。
        """

        with self._lock:
            existing = self._records.get(key)
            if existing is not None:
                return existing, False
            record = LedgerRecord(
                idempotency_key=key,
                receipt_no=receipt_no,
                item_no=item_no,
                item_id=item_id,
                written_at=written_at or utc_now(),
            )
            self._records[key] = record
            return record, True

    def records(self) -> dict[str, LedgerRecord]:
        """返回台账快照（副本，避免调用方绕过锁直接改内部字典）。"""
        with self._lock:
            return dict(self._records)

    def append_audit(self, line: dict[str, Any]) -> None:
        """追加一条审计行（谁 / 何时 / 原因等字段由调用方给全）。"""
        with self._lock:
            self.audit_lines.append(line)

    def audits(self) -> list[dict[str, Any]]:
        """返回审计行快照。"""
        with self._lock:
            return [dict(line) for line in self.audit_lines]


__all__ = [
    "IDEMPOTENCY_FIELDS",
    "LedgerRecord",
    "LedgerStub",
    "key_for",
    "make_key",
    "utc_now",
]
