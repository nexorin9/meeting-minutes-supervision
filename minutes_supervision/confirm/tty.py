"""TTY 逐条确认（M11 / 任务 51）。

逐条渲染事项六要素（事项 / 责任岗位 / 期限 / 证据秒点 / 原话 / 依据条款号），
支持确认、驳回、改期限、改派岗位、跳过五动作。确认人取 ``CONFIRM_OPERATOR``
环境变量或终端提问；确认时间、动作类型落审计链。

中断安全：Ctrl-C 时 :class:`ConfirmSession` 立即停止，但**已确认条目逐条
落库保留**。纯函数路径不读 stdin；只有显式调用 :func:`run_tty_confirm`
且未注入 ``action_provider`` 时才走终端输入。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..ledger.db import LedgerDB
from ..models import Item
from . import ConfirmError, apply_confirmation

ActionProvider = Callable[[Item], tuple[str, dict[str, Any]]]
InputFn = Callable[[str], str]

#: 终端简写 → 内部动作。
ACTION_ALIASES: dict[str, str] = {
    "y": "confirm", "yes": "confirm", "确认": "confirm",
    "n": "reject", "no": "reject", "驳回": "reject",
    "d": "change_due", "改期限": "change_due", "期限": "change_due",
    "o": "change_owner", "改派": "change_owner", "岗位": "change_owner",
    "s": "skip", "跳过": "skip",
}

CHANGE_ACTIONS = frozenset({"change_due", "change_owner"})


def get_operator(explicit: str = "", *, input_fn: InputFn | None = None) -> str:
    """确认人：优先显式值，其次 ``CONFIRM_OPERATOR``，最后终端提问。"""

    value = (explicit or os.environ.get("CONFIRM_OPERATOR", "")).strip()
    if value:
        return value
    prompt = input_fn or input
    return str(prompt("确认人：")).strip()


def render_item(item: Item) -> str:
    """渲染一条事项的六要素；证据秒点以秒展示，可回听核对。"""

    start = f"{item.evidence_start_ms / 1000:.3f}s" if item.evidence_start_ms is not None else "—"
    end = f"{item.evidence_end_ms / 1000:.3f}s" if item.evidence_end_ms is not None else "—"
    clauses = ", ".join(item.basis_clause_ids) if item.basis_clause_ids else "—"
    lines = [
        f"事项：{item.item_no} {item.item_text}",
        f"责任岗位：{item.owner_role or item.owner_role_candidate or '未指派'}",
        f"期限：{item.due_date or item.due_date_raw or '未定'}",
        f"证据秒点：{start} - {end}",
        f"原话：{item.evidence_text or '—'}",
        f"依据条款号：{clauses}",
    ]
    return "\n".join(lines)


def parse_action(raw: str) -> tuple[str, dict[str, Any]]:
    """把终端一行输入解析为 ``(动作, 变更)``；非法动作抛 :class:`ConfirmError`。"""

    parts = str(raw).strip().split()
    if not parts:
        raise ConfirmError("confirm_action_invalid", "空输入")
    token = parts[0].lower()
    action = ACTION_ALIASES.get(token, token)
    if action not in ("confirm", "reject", "change_due", "change_owner", "skip"):
        raise ConfirmError("confirm_action_invalid", token)
    if action in CHANGE_ACTIONS:
        if len(parts) < 2:
            raise ConfirmError("confirm_change_missing_value", action)
        value = parts[1]
        return action, {"due_date" if action == "change_due" else "owner_role": value}
    return action, {}


@dataclass
class ConfirmSession:
    """一次确认会话：逐条落库，中断时已完成条目保留。"""

    applied: list[Item] = field(default_factory=list)
    skipped: list[Item] = field(default_factory=list)
    interrupted: bool = False

    def run(
        self,
        items: list[Item],
        *,
        db: LedgerDB,
        operator: str,
        action_provider: ActionProvider,
        meeting_id: str = "",
        on_apply: Callable[[Item, str], None] | None = None,
    ) -> ConfirmSession:
        """逐条取动作并落库；``KeyboardInterrupt`` 时保留已确认条目后停止。"""

        for item in items:
            try:
                action, changes = action_provider(item)
            except KeyboardInterrupt:
                self.interrupted = True
                break
            reason = str(changes.get("reason", ""))
            updated = apply_confirmation(
                db,
                item,
                action,
                operator,
                meeting_id=meeting_id,
                reason=reason,
                changes=changes,
            )
            if action == "skip":
                self.skipped.append(updated)
            else:
                self.applied.append(updated)
            if on_apply is not None:
                on_apply(updated, action)
        return self


def run_tty_confirm(
    items: list[Item],
    *,
    db: LedgerDB,
    operator: str | None = None,
    meeting_id: str = "",
    action_provider: ActionProvider | None = None,
    input_fn: InputFn | None = None,
) -> ConfirmSession:
    """终端入口。注入 ``action_provider`` 时完全不读 stdin（测试用）。"""

    resolved_operator = get_operator(operator or "", input_fn=input_fn)
    if action_provider is None:
        prompt = input_fn or input

        def terminal_provider(item: Item) -> tuple[str, dict[str, Any]]:
            return parse_action(prompt(render_item(item) + "\n动作："))

        action_provider = terminal_provider
    return ConfirmSession().run(
        items,
        db=db,
        operator=resolved_operator,
        action_provider=action_provider,
        meeting_id=meeting_id,
    )


__all__ = [
    "ACTION_ALIASES",
    "ActionProvider",
    "ConfirmSession",
    "get_operator",
    "parse_action",
    "render_item",
    "run_tty_confirm",
]
