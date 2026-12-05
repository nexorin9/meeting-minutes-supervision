"""人工确认闸门（M11 / 任务 51-53）。

模型输出永远是候选。本包是工具与「AI 自动派活」的分界：所有状态推进
必须经显式确认动作，确认人与确认时间落审计链。

* :func:`confirm_one` 是五动作的纯函数，便于无 stdin 测试；
* :func:`apply_confirmation` 把确认结果回写台账（确认 / 驳回 / 修改 /
  跳过），是确认动作与台账之间的唯一桥接；
* 子模块 :mod:`tty` 逐条确认、:mod:`batch` 批量确认。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..ledger.audit import ItemAudit, append_audit, record_confirm, record_reject
from ..ledger.db import LedgerDB
from ..ledger.states import STATUS_CONFIRMED, STATUS_PENDING_CONFIRM
from ..models import Item
from ..writeback.idempotency import utc_now

# --- 显式错误码 -----------------------------------------------------------

CONFIRM_ACTION_INVALID = "confirm_action_invalid"
CONFIRM_CHANGE_MISSING_VALUE = "confirm_change_missing_value"
CONFIRM_ITEM_NOT_FOUND = "confirm_item_not_found"

ERROR_MESSAGES = {
    CONFIRM_ACTION_INVALID: "非法确认动作",
    CONFIRM_CHANGE_MISSING_VALUE: "修改动作缺少新值",
    CONFIRM_ITEM_NOT_FOUND: "确认目标事项不存在",
}

#: 五种合法动作。
ACTIONS: tuple[str, ...] = (
    "confirm",
    "reject",
    "change_due",
    "change_owner",
    "skip",
)


class ConfirmError(Exception):
    """确认闸门拒绝。``code`` 是机器可读错误码。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {ERROR_MESSAGES.get(code, code)}" + (f"：{detail}" if detail else ""))


def confirm_one(item: Item, action: str, operator: str, **changes: Any) -> Item:
    """纯函数：按动作返回**新的** Item，不修改入参、不读 stdin、不写库。

    ``operator`` 在此仅作签名契约（审计链由 :func:`apply_confirmation` 落），
    便于测试直接断言每个动作对事项字段的影响。
    """

    del operator  # 纯函数不产生副作用；确认人写在审计链
    if action not in ACTIONS:
        raise ConfirmError(CONFIRM_ACTION_INVALID, f"action={action}")
    if action == "confirm":
        return replace(item, confirmed=True, status=STATUS_CONFIRMED)
    if action == "reject":
        return replace(item, confirmed=False, status=STATUS_PENDING_CONFIRM)
    if action == "change_due":
        value = changes.get("due_date")
        if not isinstance(value, str) or not value.strip():
            raise ConfirmError(CONFIRM_CHANGE_MISSING_VALUE, "due_date")
        return replace(item, due_date=value.strip())
    if action == "change_owner":
        value = changes.get("owner_role")
        if not isinstance(value, str) or not value.strip():
            raise ConfirmError(CONFIRM_CHANGE_MISSING_VALUE, "owner_role")
        return replace(item, owner_role=value.strip(), owner_role_candidate=value.strip())
    return replace(item)  # skip：原样返回副本


def apply_confirmation(
    db: LedgerDB,
    item: Item,
    action: str,
    operator: str,
    *,
    meeting_id: str = "",
    reason: str = "",
    changes: dict[str, Any] | None = None,
    acted_at: str = "",
    model_call_id: str = "",
    audio_path: str = "",
    audio_sha256: str = "",
) -> Item:
    """把确认动作回写台账：内容字段 + 状态 + 审计链一次完成。

    确认 → ``confirmed``；驳回 → 回退 ``pending_confirm`` 并记原因；
    改期限 / 改派 / 跳过只改内容并留审计，不推进状态。
    """

    if action not in ACTIONS:
        raise ConfirmError(CONFIRM_ACTION_INVALID, f"action={action}")
    if db.get_item(item.item_no) is None:
        raise ConfirmError(CONFIRM_ITEM_NOT_FOUND, f"item_no={item.item_no}")

    updated = confirm_one(item, action, operator, **(changes or {}))
    # 驳回原因记在审计链，不写进事项内容字段。
    db.upsert_item(updated, meeting_id=meeting_id)
    timestamp = acted_at or utc_now()

    if action == "confirm":
        db.advance_state(item.item_no, "confirm", operator=operator, reason=reason)
        db.set_confirmed(item.item_no, True)
        record_confirm(
            db,
            updated,
            meeting_id=meeting_id,
            operator=operator,
            acted_at=timestamp,
            model_call_id=model_call_id,
            audio_path=audio_path,
            audio_sha256=audio_sha256,
        )
    elif action == "reject":
        db.advance_state(item.item_no, "reject", operator=operator, reason=reason)
        db.set_confirmed(item.item_no, False, reject_reason=reason)
        record_reject(
            db,
            updated,
            meeting_id=meeting_id,
            operator=operator,
            reason=reason,
            acted_at=timestamp,
            model_call_id=model_call_id,
        )
    else:
        append_audit(
            db,
            ItemAudit(
                item_no=item.item_no,
                meeting_id=meeting_id,
                operator=operator,
                acted_at=timestamp,
                action=action,
                reason=reason,
                model_call_id=model_call_id,
            ),
        )
    return updated


__all__ = [
    "ACTIONS",
    "CONFIRM_ACTION_INVALID",
    "CONFIRM_CHANGE_MISSING_VALUE",
    "CONFIRM_ITEM_NOT_FOUND",
    "ConfirmError",
    "apply_confirmation",
    "confirm_one",
]
