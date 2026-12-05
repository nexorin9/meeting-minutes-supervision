"""写回客户端（M9 / 任务 45、47）。

真实出站协议：

* 写回 ``POST {SUPERVISION_BASE_URL}/api/v1/supervision/items``：JSON 体 +
  ``Authorization: Bearer $SUPERVISION_TOKEN`` + ``Idempotency-Key`` 头，
  超时取 ``SupervisionConfig.timeout``；
* 撤回 ``PATCH {SUPERVISION_BASE_URL}/api/v1/supervision/items/{item_id}``：
  体带 ``status=revoked`` 与 Bearer，状态迁移写审计行供 ledger 接手。

请求体严格按 ``spec.md`` 的十三个字段构造，``status`` 恒为 ``confirmed``，
**不含任何签字 / 代签 / 电子签名字段**——工具不代签。构造入口复用
``roles.assert_writable``，``confirmed=false`` 的事项直接拒绝。响应缺
``receipt_no`` 即判失败，绝不把无回执当成功。

``client`` 参数可注入 ``httpx.Client``，便于测试用本地协议替身验证逐字段
请求与错误路径；生产路径默认新建客户端。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from ..config import SupervisionConfig, load_supervision_config
from ..models import STATUS_CONFIRMED, Item, Meeting, Receipt
from ..roles.mapping import WritebackRejected, assert_writable
from .idempotency import LedgerStub, key_for, utc_now

# --- 显式错误码 -----------------------------------------------------------

WB_NOT_CONFIGURED = "writeback_not_configured"
WB_UNCONFIRMED = "writeback_unconfirmed"
WB_CONFLICT = "writeback_conflict"
WB_VALIDATION = "writeback_validation_error"
WB_FORBIDDEN = "writeback_forbidden"
WB_NOT_FOUND = "writeback_not_found"
WB_UNREACHABLE = "writeback_unreachable"
WB_TIMEOUT = "writeback_timeout"
WB_BAD_RESPONSE = "writeback_bad_response"
WB_MISSING_RECEIPT = "writeback_missing_receipt"
WB_BAD_STATUS = "writeback_bad_status"

#: 撤回态：models.py 的七态生命周期不含此旁支，由写回层显式定义。
STATUS_REVOKED = "revoked"

ERROR_MESSAGES = {
    WB_NOT_CONFIGURED: "未配置 SUPERVISION_BASE_URL，无法写回",
    WB_UNCONFIRMED: "未确认事项不得进入写回请求体",
    WB_CONFLICT: "督办系统返回 409 幂等冲突",
    WB_VALIDATION: "督办系统返回 422 字段校验失败",
    WB_FORBIDDEN: "督办系统返回 403 权限不足",
    WB_NOT_FOUND: "督办单据不存在（404）",
    WB_UNREACHABLE: "督办写回端点不可达（连接被拒绝）",
    WB_TIMEOUT: "督办写回端点超时",
    WB_BAD_RESPONSE: "督办写回响应不是合法 JSON",
    WB_MISSING_RECEIPT: "督办写回响应缺少 receipt_no，不得视为成功",
    WB_BAD_STATUS: "督办写回端点返回异常状态",
}

#: ``spec.md``「出站请求体」字段顺序：不可调整、不得追加签字字段。
WRITEBACK_FIELDS: tuple[str, ...] = (
    "meeting_id",
    "meeting_date",
    "dept_code",
    "item_no",
    "item_text",
    "owner_role",
    "due_date",
    "evidence_start_ms",
    "evidence_end_ms",
    "evidence_text",
    "speaker_label",
    "basis_clause_ids",
    "status",
)


class WritebackError(Exception):
    """写回失败。``code`` 是机器可读错误码，``field_errors`` 是 422 字段级原因。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        status_code: int | None = None,
        field_errors: list[str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = ERROR_MESSAGES.get(code, code)
        self.detail = detail
        self.status_code = status_code
        self.field_errors = list(field_errors or [])
        self.payload = payload
        super().__init__(f"[{code}] {self.message}" + (f"：{detail}" if detail else ""))


@dataclass(frozen=True)
class RevocationAudit:
    """撤回审计行：谁（actor）/ 何时（revoked_at）/ 原因（reason）。"""

    item_id: str
    receipt_no: str
    status: str = STATUS_REVOKED
    actor: str = ""
    reason: str = ""
    revoked_at: str = ""
    idempotency_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "receipt_no": self.receipt_no,
            "status": self.status,
            "actor": self.actor,
            "reason": self.reason,
            "revoked_at": self.revoked_at,
            "idempotency_key": self.idempotency_key,
        }


@dataclass(frozen=True)
class RevocationResult:
    """撤回结果：回执号 + 审计行 + 是否幂等命中。"""

    item_id: str
    receipt_no: str
    audit: RevocationAudit
    idempotent_hit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "receipt_no": self.receipt_no,
            "status": STATUS_REVOKED,
            "idempotent_hit": self.idempotent_hit,
            "audit": self.audit.to_dict(),
        }


def build_writeback_body(item: Item, meeting: Meeting) -> dict[str, Any]:
    """纯函数构造写回请求体，逐字段对齐 ``spec.md``。

    先过 :func:`roles.assert_writable`：``confirmed=false`` 在此被拒，不会拼装。
    请求体无签字字段、不从候选推断姓名；``basis_clause_ids`` 返回副本以免
    调用方改动内部 Item。
    """

    try:
        assert_writable(item)
    except WritebackRejected as exc:
        raise WritebackError(WB_UNCONFIRMED, exc.detail) from exc

    return {
        "meeting_id": meeting.meeting_id,
        "meeting_date": meeting.meeting_date,
        "dept_code": meeting.dept_code,
        "item_no": item.item_no,
        "item_text": item.item_text,
        "owner_role": item.owner_role,
        "due_date": item.due_date,
        "evidence_start_ms": item.evidence_start_ms,
        "evidence_end_ms": item.evidence_end_ms,
        "evidence_text": item.evidence_text,
        "speaker_label": item.speaker_label,
        "basis_clause_ids": list(item.basis_clause_ids),
        "status": STATUS_CONFIRMED,
    }


def build_headers(config: SupervisionConfig, idempotency_key: str) -> dict[str, str]:
    """请求头：Bearer 凭据 + 幂等键 + JSON 内容类型。"""
    return {
        "Authorization": f"Bearer {config.token or ''}",
        "Idempotency-Key": idempotency_key,
        "Content-Type": "application/json",
    }


def extract_field_errors(payload: dict[str, Any] | None) -> list[str]:
    """从 422 响应里抽字段级原因，兼容 ``errors`` / ``field_errors`` / ``detail``。"""

    if not isinstance(payload, dict):
        return []
    raw = payload.get("errors") or payload.get("field_errors") or payload.get("detail")
    results: list[str] = []
    if isinstance(raw, dict):
        for field, message in raw.items():
            results.append(f"{field}: {message}")
    elif isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                location = entry.get("loc")
                field = entry.get("field") or (
                    location[-1] if isinstance(location, list) and location else ""
                )
                message = entry.get("message") or entry.get("msg") or ""
                results.append(f"{field}: {message}" if field else str(message))
            else:
                results.append(str(entry))
    return results


def parse_receipt(
    payload: dict[str, Any],
    *,
    item_no: str = "",
    idempotency_key: str = "",
) -> Receipt:
    """解析回执：缺 ``receipt_no``（空值也算缺）立即失败，不把无回执当成功。"""

    if not isinstance(payload, dict):
        raise WritebackError(WB_BAD_RESPONSE, "顶层不是对象")
    receipt_no = payload.get("receipt_no")
    if not isinstance(receipt_no, str) or not receipt_no.strip():
        raise WritebackError(WB_MISSING_RECEIPT, f"item_no={item_no}")
    item_id = payload.get("item_id")
    return Receipt(
        item_no=item_no,
        receipt_no=receipt_no,
        item_id=str(item_id) if item_id else "",
        idempotency_key=idempotency_key,
        written_at=utc_now(),
    )


def _json_or_none(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _raise_for_status(response: httpx.Response, payload: dict[str, Any] | None) -> None:
    """HTTP 状态 → 显式错误码；401/403 同归权限不足，404 单独给撤回路径。"""

    status = response.status_code
    if status < 400:
        return
    detail = f"HTTP {status}"
    if status in (401, 403):
        raise WritebackError(WB_FORBIDDEN, detail, status_code=status, payload=payload)
    if status == 404:
        raise WritebackError(WB_NOT_FOUND, detail, status_code=status, payload=payload)
    if status == 409:
        raise WritebackError(WB_CONFLICT, detail, status_code=status, payload=payload)
    if status == 422:
        raise WritebackError(
            WB_VALIDATION,
            detail,
            status_code=status,
            field_errors=extract_field_errors(payload),
            payload=payload,
        )
    raise WritebackError(WB_BAD_STATUS, detail, status_code=status, payload=payload)


def writeback_one(
    item: Item,
    meeting: Meeting,
    *,
    client: httpx.Client | None = None,
    config: SupervisionConfig | None = None,
    idempotency_key: str | None = None,
    ledger: LedgerStub | None = None,
) -> Receipt:
    """写回一条事项并返回回执。

    命中本地台账既有幂等键时直接返回既有回执号，不新建单据、不回滚状态。
    ``client`` 可注入以走协议替身；``idempotency_key`` 供重放沿用原键。
    """

    cfg = config or load_supervision_config()
    if not cfg.configured:
        raise WritebackError(WB_NOT_CONFIGURED)

    key = idempotency_key or key_for(item, meeting)
    body = build_writeback_body(item, meeting)
    if ledger is not None:
        existing = ledger.get(key)
        if existing is not None:
            return Receipt(
                item_no=item.item_no,
                receipt_no=existing.receipt_no,
                item_id=existing.item_id,
                idempotency_key=key,
                written_at=existing.written_at,
                status=existing.status,
            )

    headers = build_headers(cfg, key)
    owns_client = client is None
    http = client or httpx.Client(timeout=cfg.timeout)
    try:
        try:
            response = http.post(
                cfg.items_endpoint,
                json=body,
                headers=headers,
                timeout=cfg.timeout,
            )
        except httpx.TimeoutException as exc:
            raise WritebackError(WB_TIMEOUT, str(exc)) from exc
        except httpx.HTTPError as exc:
            raise WritebackError(WB_UNREACHABLE, str(exc)) from exc

        payload = _json_or_none(response)
        _raise_for_status(response, payload)
        if payload is None:
            raise WritebackError(WB_BAD_RESPONSE)
        receipt = parse_receipt(payload, item_no=item.item_no, idempotency_key=key)

        if ledger is not None:
            record, created = ledger.put_if_absent(
                key,
                receipt.receipt_no,
                item_no=item.item_no,
                item_id=receipt.item_id,
                written_at=receipt.written_at,
            )
            if not created:
                # 并发下别处已先落账：以既有回执为准，不新建第二张单
                return Receipt(
                    item_no=item.item_no,
                    receipt_no=record.receipt_no,
                    item_id=record.item_id,
                    idempotency_key=key,
                    written_at=record.written_at,
                    status=record.status,
                )
        return receipt
    finally:
        if owns_client:
            http.close()


def _revocation_key(item_id: str, idempotency_key: str) -> str:
    """撤回操作的台账键与写回键隔离，避免把撤回误判为写回命中。"""
    return f"revoke:{idempotency_key or item_id}"


def revoke_item(
    item_id: str,
    *,
    client: httpx.Client | None = None,
    config: SupervisionConfig | None = None,
    idempotency_key: str = "",
    actor: str = "",
    reason: str = "",
    ledger: LedgerStub | None = None,
) -> RevocationResult:
    """撤回一条督办单：``PATCH .../items/{item_id}``，体带 ``status=revoked``。

    幂等命中（本地已有撤回记录或服务端 409）时返回既有回执号并标记
    ``idempotent_hit=True``，不重复 PATCH、不触发状态回滚、不新建第二张单。
    成功与命中都写审计行（谁 / 何时 / 原因），供任务 48 / 50 的 ledger 接手。
    """

    cfg = config or load_supervision_config()
    if not cfg.configured:
        raise WritebackError(WB_NOT_CONFIGURED)
    if not item_id:
        raise WritebackError(WB_NOT_FOUND, "item_id 为空")

    key = _revocation_key(item_id, idempotency_key)
    if ledger is not None:
        existing = ledger.get(key)
        if existing is not None:
            audit = RevocationAudit(
                item_id=item_id,
                receipt_no=existing.receipt_no,
                actor=actor,
                reason=reason,
                revoked_at=existing.written_at,
                idempotency_key=idempotency_key,
            )
            return RevocationResult(
                item_id=item_id,
                receipt_no=existing.receipt_no,
                audit=audit,
                idempotent_hit=True,
            )

    body = {"status": STATUS_REVOKED}
    headers = build_headers(cfg, idempotency_key) if idempotency_key else {
        "Authorization": f"Bearer {cfg.token or ''}",
        "Content-Type": "application/json",
    }
    endpoint = f"{cfg.items_endpoint.rstrip('/')}/{item_id}"
    owns_client = client is None
    http = client or httpx.Client(timeout=cfg.timeout)
    try:
        try:
            response = http.patch(
                endpoint,
                json=body,
                headers=headers,
                timeout=cfg.timeout,
            )
        except httpx.TimeoutException as exc:
            raise WritebackError(WB_TIMEOUT, str(exc)) from exc
        except httpx.HTTPError as exc:
            raise WritebackError(WB_UNREACHABLE, str(exc)) from exc

        payload = _json_or_none(response)
        if response.status_code == 409:
            # 服务端已记过这次撤回：取既有回执，绝不回滚或新建
            prior = ledger.get(key) if ledger is not None else None
            prior_no = (
                prior.receipt_no
                if prior is not None
                else str((payload or {}).get("receipt_no") or "")
            )
            if prior_no:
                audit = RevocationAudit(
                    item_id=item_id,
                    receipt_no=prior_no,
                    actor=actor,
                    reason=reason,
                    revoked_at=prior.written_at if prior is not None else utc_now(),
                    idempotency_key=idempotency_key,
                )
                return RevocationResult(
                    item_id=item_id,
                    receipt_no=prior_no,
                    audit=audit,
                    idempotent_hit=True,
                )
            raise WritebackError(WB_CONFLICT, "409 且无可核对的既有回执号", payload=payload)
        _raise_for_status(response, payload)
        if payload is None:
            raise WritebackError(WB_BAD_RESPONSE)
        receipt = parse_receipt(payload, item_no=item_id, idempotency_key=idempotency_key)
        if ledger is not None:
            ledger.put_if_absent(
                key,
                receipt.receipt_no,
                item_no=item_id,
                item_id=item_id,
                written_at=receipt.written_at,
            )

        audit = RevocationAudit(
            item_id=item_id,
            receipt_no=receipt.receipt_no,
            actor=actor,
            reason=reason,
            revoked_at=receipt.written_at,
            idempotency_key=idempotency_key,
        )
        if ledger is not None:
            ledger.append_audit(audit.to_dict())
        return RevocationResult(item_id=item_id, receipt_no=receipt.receipt_no, audit=audit)
    finally:
        if owns_client:
            http.close()


__all__ = [
    "ERROR_MESSAGES",
    "STATUS_REVOKED",
    "WB_BAD_RESPONSE",
    "WB_BAD_STATUS",
    "WB_CONFLICT",
    "WB_FORBIDDEN",
    "WB_MISSING_RECEIPT",
    "WB_NOT_CONFIGURED",
    "WB_NOT_FOUND",
    "WB_TIMEOUT",
    "WB_UNCONFIRMED",
    "WB_UNREACHABLE",
    "WB_VALIDATION",
    "WRITEBACK_FIELDS",
    "RevocationAudit",
    "RevocationResult",
    "WritebackError",
    "build_headers",
    "build_writeback_body",
    "extract_field_errors",
    "parse_receipt",
    "revoke_item",
    "writeback_one",
]
