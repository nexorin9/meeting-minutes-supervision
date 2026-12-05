"""写回逐条错误码语义 + 单条失败不中断 + 重放（M9 / 任务 46）。

错误分类显式落码：

* ``409`` → 取既有回执号视为幂等命中，不算失败、不新建单据；
* ``422`` → 记字段级原因进待修清单（``failed-items.tsv``）；
* ``403`` → 记权限问题并终止该批；
* 连接拒绝 / 超时 → 记端点不可达，继续写其余条。

一批中某条失败不中断整批，失败清单可单独重放；重放沿用原幂等键，
服务端 409 时直接返回既有回执号，绝不产生第二张单。批状态不会因单条
失败被标成全部成功。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..config import SupervisionConfig, load_supervision_config
from ..models import Item, Meeting, Receipt
from .client import (
    WB_CONFLICT,
    WB_FORBIDDEN,
    WB_TIMEOUT,
    WB_UNREACHABLE,
    WB_VALIDATION,
    WritebackError,
    writeback_one,
)
from .idempotency import LedgerStub, key_for

FAILED_ITEMS_FILE = "failed-items.tsv"

#: 失败处置类别（显式码，写进 TSV 供人工核对）。
KIND_IDEMPOTENT_HIT = "idempotent_hit"
KIND_NEEDS_FIX = "needs_fix"
KIND_PERMISSION = "permission"
KIND_UNREACHABLE = "unreachable"
KIND_OTHER = "other"

FAILED_COLUMNS: tuple[str, ...] = (
    "item_no",
    "item_text",
    "idempotency_key",
    "code",
    "kind",
    "detail",
    "field_errors",
)


def classify_error(exc: WritebackError) -> str:
    """错误码 → 处置类别；409 只有在能取到既有回执时才算幂等命中。"""

    if exc.code == WB_VALIDATION:
        return KIND_NEEDS_FIX
    if exc.code == WB_FORBIDDEN:
        return KIND_PERMISSION
    if exc.code in (WB_UNREACHABLE, WB_TIMEOUT):
        return KIND_UNREACHABLE
    if exc.code == WB_CONFLICT:
        return KIND_IDEMPOTENT_HIT
    return KIND_OTHER


def existing_receipt_for(
    exc: WritebackError,
    key: str,
    ledger: LedgerStub | None,
) -> str:
    """409 时取既有回执号：优先服务端响应，其次本地台账；取不到返回空串。"""

    payload = exc.payload or {}
    if isinstance(payload, dict):
        from_payload = str(payload.get("receipt_no") or "")
        if from_payload:
            return from_payload
    if ledger is not None:
        record = ledger.get(key)
        if record is not None:
            return record.receipt_no
    return ""


@dataclass(frozen=True)
class FailedItem:
    """失败清单一行：可核对的码、类别、字段级原因与原幂等键。"""

    item_no: str
    item_text: str
    idempotency_key: str
    code: str
    kind: str
    detail: str = ""
    field_errors: tuple[str, ...] = ()

    def to_row(self) -> list[str]:
        return [
            _cell(self.item_no),
            _cell(self.item_text),
            self.idempotency_key,
            self.code,
            self.kind,
            _cell(self.detail),
            _cell("; ".join(self.field_errors)),
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_no": self.item_no,
            "item_text": self.item_text,
            "idempotency_key": self.idempotency_key,
            "code": self.code,
            "kind": self.kind,
            "detail": self.detail,
            "field_errors": list(self.field_errors),
        }


@dataclass
class BatchOutcome:
    """整批结果：成功 / 幂等命中 / 失败分别计数，批状态独立判定。"""

    total: int = 0
    receipts: list[Receipt] = field(default_factory=list)
    idempotent_hits: list[str] = field(default_factory=list)
    failures: list[FailedItem] = field(default_factory=list)
    terminated: bool = False
    failed_path: str = ""

    @property
    def succeeded(self) -> int:
        return len(self.receipts) + len(self.idempotent_hits)

    @property
    def failed(self) -> int:
        return len(self.failures)

    @property
    def all_success(self) -> bool:
        """只有零失败且未提前终止才叫全部成功。"""
        return self.failed == 0 and not self.terminated

    @property
    def status(self) -> str:
        if self.all_success:
            return "all_success"
        if self.terminated:
            return "terminated"
        return "partial"

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "status": self.status,
            "terminated": self.terminated,
            "receipts": [receipt.to_dict() for receipt in self.receipts],
            "idempotent_hits": list(self.idempotent_hits),
            "failures": [failure.to_dict() for failure in self.failures],
            "failed_path": self.failed_path,
        }


def _cell(value: Any) -> str:
    """TSV 单元格：抹平制表符与换行，避免破坏列边界。"""
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def write_failed_items(path: str | Path, failures: list[FailedItem]) -> Path:
    """落失败清单（UTF-8 TSV，固定表头；无失败时只留表头）。"""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = ["\t".join(FAILED_COLUMNS)]
    lines.extend("\t".join(failure.to_row()) for failure in failures)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


def read_failed_items(path: str | Path) -> list[FailedItem]:
    """读回失败清单；文件不存在返回空列表。"""

    target = Path(path)
    if not target.exists():
        return []
    rows: list[FailedItem] = []
    lines = target.read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:  # 第一行是表头
        if not line.strip():
            continue
        cells = line.split("\t")
        cells += [""] * (len(FAILED_COLUMNS) - len(cells))
        rows.append(
            FailedItem(
                item_no=cells[0],
                item_text=cells[1],
                idempotency_key=cells[2],
                code=cells[3],
                kind=cells[4],
                detail=cells[5],
                field_errors=tuple(part for part in cells[6].split("; ") if part),
            )
        )
    return rows


def _failed_from_exc(
    item: Item,
    key: str,
    exc: WritebackError,
    kind: str,
) -> FailedItem:
    return FailedItem(
        item_no=item.item_no,
        item_text=item.item_text,
        idempotency_key=key,
        code=exc.code,
        kind=kind,
        detail=exc.detail or exc.message,
        field_errors=tuple(exc.field_errors),
    )


def replay_batch(
    items: list[Item],
    meeting: Meeting,
    *,
    client: httpx.Client | None = None,
    config: SupervisionConfig | None = None,
    ledger: LedgerStub | None = None,
    failed_path: str | Path = FAILED_ITEMS_FILE,
    key_overrides: dict[str, str] | None = None,
) -> BatchOutcome:
    """逐条写回：单条失败继续下一条，403 终止该批，失败清单落盘。

    ``key_overrides`` 供重放沿用原幂等键（``item_no → key``），避免重投生成新键。
    """

    cfg = config or load_supervision_config()
    outcome = BatchOutcome(total=len(items), failed_path=str(failed_path))
    overrides = key_overrides or {}

    for item in items:
        key = overrides.get(item.item_no) or key_for(item, meeting)
        try:
            receipt = writeback_one(
                item,
                meeting,
                client=client,
                config=cfg,
                idempotency_key=key,
                ledger=ledger,
            )
        except WritebackError as exc:
            kind = classify_error(exc)
            if kind == KIND_IDEMPOTENT_HIT:
                receipt_no = existing_receipt_for(exc, key, ledger)
                if receipt_no:
                    # 409 + 既有回执：幂等命中，不算失败、不新建单据
                    outcome.idempotent_hits.append(item.item_no)
                    continue
            outcome.failures.append(_failed_from_exc(item, key, exc, kind))
            if kind == KIND_PERMISSION:
                outcome.terminated = True
                break
            continue
        outcome.receipts.append(receipt)

    write_failed_items(failed_path, outcome.failures)
    return outcome


def replay_failed(
    items: list[Item],
    meeting: Meeting,
    *,
    client: httpx.Client | None = None,
    config: SupervisionConfig | None = None,
    ledger: LedgerStub | None = None,
    failed_path: str | Path = FAILED_ITEMS_FILE,
) -> BatchOutcome:
    """只重投失败清单里的条目，沿用清单中的幂等键，不产生第二张单。"""

    failures = read_failed_items(failed_path)
    if not failures:
        return BatchOutcome(total=0, failed_path=str(failed_path))
    key_by_no = {failure.item_no: failure.idempotency_key for failure in failures}
    keys = {failure.idempotency_key for failure in failures}
    selected = [
        item
        for item in items
        if item.item_no in key_by_no or key_for(item, meeting) in keys
    ]
    return replay_batch(
        selected,
        meeting,
        client=client,
        config=config,
        ledger=ledger,
        failed_path=failed_path,
        key_overrides={item.item_no: key_by_no[item.item_no] for item in selected if item.item_no in key_by_no},
    )


__all__ = [
    "FAILED_COLUMNS",
    "FAILED_ITEMS_FILE",
    "KIND_IDEMPOTENT_HIT",
    "KIND_NEEDS_FIX",
    "KIND_OTHER",
    "KIND_PERMISSION",
    "KIND_UNREACHABLE",
    "BatchOutcome",
    "FailedItem",
    "classify_error",
    "existing_receipt_for",
    "read_failed_items",
    "replay_batch",
    "replay_failed",
    "write_failed_items",
]
