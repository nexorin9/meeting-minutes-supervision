"""事项级审计链：确认人 / 确认时间 / 幂等键 / 回执号 / 录音 sha256（M10 / 任务 50）。

每一关键步骤落一行 :class:`ItemAudit`，可回指到具体事项与会议。录音本体
**永不入库**：台账审计表只有 ``audio_path`` 与 ``audio_sha256`` 两列，
导出物只带 sha256；模型调用通过 ``model_call_id`` 回指
:mod:`llm.audit` 的 :class:`CallLog` 元数据。

``llm.audit.CallLog`` 本身没有显式 id 字段，因此本模块用其全部审计元数据
计算稳定哈希 :func:`model_call_id_for` 作为关联键，不修改 llm 模块。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..llm.audit import CallLog, call_logs, sha256_text
from ..models import Item, Receipt
from ..writeback.idempotency import utc_now
from .db import LedgerDB

# --- 显式错误码 -----------------------------------------------------------

AUDIT_ITEM_NOT_FOUND = "audit_item_not_found"
AUDIT_AUDIO_MISSING = "audit_audio_missing"
AUDIT_MODEL_CALL_MISSING = "audit_model_call_missing"

ERROR_MESSAGES = {
    AUDIT_ITEM_NOT_FOUND: "审计目标事项不在台账中",
    AUDIT_AUDIO_MISSING: "录音文件不存在",
    AUDIT_MODEL_CALL_MISSING: "未找到对应模型调用元数据",
}


class AuditError(Exception):
    """审计写入失败。``code`` 是机器可读错误码。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {ERROR_MESSAGES.get(code, code)}" + (f"：{detail}" if detail else ""))


#: 审计表列（与 ledger/db.py 的 item_audit 定义一致，不含自增 id）。
AUDIT_COLUMNS: tuple[str, ...] = (
    "item_no",
    "meeting_id",
    "operator",
    "acted_at",
    "action",
    "idempotency_key",
    "receipt_no",
    "audio_path",
    "audio_sha256",
    "model_call_id",
    "reason",
)


@dataclass(frozen=True)
class ItemAudit:
    """一条事项级审计行；字段里没有任何音频字节或正文。"""

    item_no: str
    meeting_id: str = ""
    operator: str = ""
    acted_at: str = ""
    action: str = ""
    idempotency_key: str = ""
    receipt_no: str = ""
    audio_path: str = ""
    audio_sha256: str = ""
    model_call_id: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        """导出物白名单：只有路径与哈希，不含录音本体。"""

        return {field: value for field, value in asdict(self).items() if field in AUDIT_COLUMNS}


def model_call_id_for(log: CallLog) -> str:
    """由一次模型调用的审计元数据计算稳定关联 id。"""

    raw = "|".join(
        (
            str(log.base_url or ""),
            log.model,
            log.request_sha256,
            log.response_sha256,
            str(log.request_bytes),
            str(log.response_bytes),
            str(log.duration_ms),
            str(log.retries),
            str(log.is_degraded),
            str(log.is_repair_retry),
            log.error_code,
            log.prompt_version,
            log.prompt_hash,
        )
    )
    return sha256_text(raw)


def model_call_metadata(model_call_id: str) -> CallLog | None:
    """按 ``model_call_id`` 回指 :class:`CallLog`；找不到返回 ``None``。"""

    for log in call_logs():
        if model_call_id_for(log) == model_call_id:
            return log
    return None


def audio_sha256_of(path: str | Path) -> str:
    """分块计算录音文件 sha256；只读字节做哈希，不把字节写进任何库。"""

    audio = Path(path)
    if not audio.exists():
        raise AuditError(AUDIT_AUDIO_MISSING, str(audio))
    digest = hashlib.sha256()
    with audio.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def register_audio(
    db: LedgerDB,
    item_no: str,
    audio_path: str | Path,
    *,
    audio_sha256: str = "",
) -> str:
    """批次入库时登记录音路径与哈希；未给哈希则现场计算。"""

    path = Path(audio_path)
    digest = audio_sha256 or audio_sha256_of(path)
    db.set_audio_fingerprint(item_no, str(path), digest)
    return digest


def append_audit(db: LedgerDB, audit: ItemAudit) -> ItemAudit:
    """落一条审计行并返回原对象（便于调用方串联）。"""

    values = tuple(getattr(audit, field) for field in AUDIT_COLUMNS)
    placeholders = ", ".join("?" for _ in AUDIT_COLUMNS)
    db.connection.execute(
        f"INSERT INTO item_audit ({', '.join(AUDIT_COLUMNS)}) VALUES ({placeholders})",
        values,
    )
    db.connection.commit()
    return audit


def _audit_from_item(item: Item, *, meeting_id: str = "", **kwargs: Any) -> ItemAudit:
    return ItemAudit(item_no=item.item_no, meeting_id=meeting_id, **kwargs)


def record_confirm(
    db: LedgerDB,
    item: Item,
    *,
    meeting_id: str = "",
    operator: str = "",
    acted_at: str = "",
    model_call_id: str = "",
    audio_path: str = "",
    audio_sha256: str = "",
) -> ItemAudit:
    """确认留痕：确认人 + 确认时间 + 动作类型 + 可选模型调用 id / 录音指纹。"""

    return append_audit(
        db,
        _audit_from_item(
            item,
            meeting_id=meeting_id,
            operator=operator,
            acted_at=acted_at or utc_now(),
            action="confirm",
            model_call_id=model_call_id,
            audio_path=audio_path,
            audio_sha256=audio_sha256,
        ),
    )


def record_reject(
    db: LedgerDB,
    item: Item,
    *,
    meeting_id: str = "",
    operator: str = "",
    reason: str = "",
    acted_at: str = "",
    model_call_id: str = "",
) -> ItemAudit:
    """驳回留痕：谁 / 何时 / 原因。"""

    return append_audit(
        db,
        _audit_from_item(
            item,
            meeting_id=meeting_id,
            operator=operator,
            acted_at=acted_at or utc_now(),
            action="reject",
            model_call_id=model_call_id,
            reason=reason,
        ),
    )


def record_writeback(
    db: LedgerDB,
    item: Item,
    receipt: Receipt,
    *,
    idempotency_key: str = "",
    operator: str = "",
    acted_at: str = "",
) -> ItemAudit:
    """写回留痕：幂等键 + 回执号（回执号为空不应由调用方传入）。"""

    return append_audit(
        db,
        _audit_from_item(
            item,
            operator=operator,
            acted_at=acted_at or receipt.written_at or utc_now(),
            action="writeback",
            idempotency_key=idempotency_key or receipt.idempotency_key,
            receipt_no=receipt.receipt_no,
        ),
    )


def _row_to_audit(row: Mapping[str, Any]) -> ItemAudit:
    return ItemAudit(**{field: row[field] for field in AUDIT_COLUMNS})


def audits_for_item(db: LedgerDB, item_no: str) -> list[ItemAudit]:
    """按事项号取审计链（时间顺序）。"""

    rows = db.connection.execute(
        f"SELECT {', '.join(AUDIT_COLUMNS)} FROM item_audit WHERE item_no = ? ORDER BY id ASC",
        (item_no,),
    ).fetchall()
    return [_row_to_audit(row) for row in rows]


def audits_for_model_call(db: LedgerDB, model_call_id: str) -> list[ItemAudit]:
    """按模型调用 id 取反向关联的事项审计行。"""

    rows = db.connection.execute(
        f"SELECT {', '.join(AUDIT_COLUMNS)} FROM item_audit WHERE model_call_id = ? ORDER BY id ASC",
        (model_call_id,),
    ).fetchall()
    return [_row_to_audit(row) for row in rows]


__all__ = [
    "AUDIT_AUDIO_MISSING",
    "AUDIT_COLUMNS",
    "AUDIT_ITEM_NOT_FOUND",
    "AUDIT_MODEL_CALL_MISSING",
    "AuditError",
    "ItemAudit",
    "append_audit",
    "audio_sha256_of",
    "audits_for_item",
    "audits_for_model_call",
    "model_call_id_for",
    "model_call_metadata",
    "record_confirm",
    "record_reject",
    "record_writeback",
    "register_audio",
]
