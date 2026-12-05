"""业务状态机：7 态主链 + 2 旁支态的迁移表与守卫（M10 / 任务 48）。

主链 ``draft → transcribed → extracted → pending_confirm → confirmed →
written_back → receipted``，旁支 ``degraded``（模型不可达）与 ``failed``
（督办端点不可达）。``models.py`` 只定义了后 6 态常量，前置 3 态在本模块
补齐，不修改 ``models.py``。

设计约束（对应任务 53 的安全断言）：

* 迁移表是**唯一事实来源**：每一条合法迁移都绑定一个显式动作，不存在
  「无动作即可迁移」的旁路；
* 只有 ``confirm`` 动作能从 ``pending_confirm`` 推进到 ``confirmed``；
* 只有 ``writeback_success`` / ``receipt`` 动作能把 ``confirmed`` 推进到
  ``written_back`` / ``receipted``；
* 非法跃迁（如 ``draft → receipted``）抛 :class:`StateTransitionError`，
  异常带显式错误码，供 CLI 与测试核对。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..models import (
    STATUS_CONFIRMED,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_PENDING_CONFIRM,
    STATUS_RECEIPTED,
    STATUS_WRITTEN_BACK,
)

# --- 前置三态：models.py 未定义，在本模块补齐 ----------------------------

STATUS_DRAFT = "draft"
STATUS_TRANSCRIBED = "transcribed"
STATUS_EXTRACTED = "extracted"

#: 台账全部 9 态（7 主态 + 2 旁支态）。
LEDGER_STATUSES: tuple[str, ...] = (
    STATUS_DRAFT,
    STATUS_TRANSCRIBED,
    STATUS_EXTRACTED,
    STATUS_PENDING_CONFIRM,
    STATUS_CONFIRMED,
    STATUS_WRITTEN_BACK,
    STATUS_RECEIPTED,
    STATUS_DEGRADED,
    STATUS_FAILED,
)

#: 主链（用于会前简报判定「未销号」）。
MAIN_STATUSES: tuple[str, ...] = (
    STATUS_DRAFT,
    STATUS_TRANSCRIBED,
    STATUS_EXTRACTED,
    STATUS_PENDING_CONFIRM,
    STATUS_CONFIRMED,
    STATUS_WRITTEN_BACK,
    STATUS_RECEIPTED,
)

#: 终态：回执落定后不再回退。
TERMINAL_STATUSES: frozenset[str] = frozenset({STATUS_RECEIPTED})

# --- 显式错误码 -----------------------------------------------------------

STATE_ILLEGAL_TRANSITION = "state_illegal_transition"
STATE_UNKNOWN_STATUS = "state_unknown_status"
STATE_UNKNOWN_ACTION = "state_unknown_action"
STATE_ACTION_NOT_ALLOWED = "state_action_not_allowed"
STATE_ITEM_NOT_FOUND = "state_item_not_found"

ERROR_MESSAGES = {
    STATE_ILLEGAL_TRANSITION: "非法状态跃迁",
    STATE_UNKNOWN_STATUS: "未知状态",
    STATE_UNKNOWN_ACTION: "未知状态推进动作",
    STATE_ACTION_NOT_ALLOWED: "该动作不允许从此状态推进",
    STATE_ITEM_NOT_FOUND: "台账事项不存在",
}


class StateTransitionError(Exception):
    """状态守卫拒绝。``code`` 是机器可读错误码。"""

    def __init__(
        self,
        code: str,
        *,
        source: str = "",
        target: str = "",
        action: str = "",
        detail: str = "",
    ) -> None:
        self.code = code
        self.source = source
        self.target = target
        self.action = action
        self.detail = detail
        self.message = ERROR_MESSAGES.get(code, code)
        text = f"[{code}] {self.message}"
        if source or target:
            text += f"：{source or '?'} → {target or '?'}"
        if action:
            text += f"（动作={action}）"
        if detail:
            text += f"：{detail}"
        super().__init__(text)


# --- 迁移表 ---------------------------------------------------------------

@dataclass(frozen=True)
class Transition:
    """一条迁移：动作 + 源状态 + 目标状态。``source == target`` 表示原地记因。"""

    action: str
    source: str
    target: str
    note: str = ""


#: 唯一事实来源。动作在设计上「单动作单目标」，因此可由动作反推目标态。
TRANSITION_TABLE: tuple[Transition, ...] = (
    Transition("transcribe", STATUS_DRAFT, STATUS_TRANSCRIBED, "转写完成"),
    Transition("extract", STATUS_TRANSCRIBED, STATUS_EXTRACTED, "事项抽取完成"),
    Transition("submit_confirm", STATUS_EXTRACTED, STATUS_PENDING_CONFIRM, "进入人工确认闸门"),
    Transition("confirm", STATUS_PENDING_CONFIRM, STATUS_CONFIRMED, "人工确认（唯一入口）"),
    Transition("reject", STATUS_PENDING_CONFIRM, STATUS_PENDING_CONFIRM, "驳回：原地保留并记原因"),
    Transition("writeback_success", STATUS_CONFIRMED, STATUS_WRITTEN_BACK, "写回成功（唯一入口）"),
    Transition("writeback_success", STATUS_FAILED, STATUS_WRITTEN_BACK, "端点恢复后重放成功"),
    Transition("receipt", STATUS_WRITTEN_BACK, STATUS_RECEIPTED, "回执落定（写回成功的收尾）"),
    Transition("writeback_failure", STATUS_CONFIRMED, STATUS_FAILED, "端点不可达"),
    Transition("writeback_failure", STATUS_WRITTEN_BACK, STATUS_FAILED, "回执获取失败"),
    Transition("degrade", STATUS_DRAFT, STATUS_DEGRADED, "模型不可达，仅出转写"),
    Transition("degrade", STATUS_TRANSCRIBED, STATUS_DEGRADED, "模型不可达，不推进事项"),
    Transition("degrade", STATUS_EXTRACTED, STATUS_DEGRADED, "模型不可达，转人工整理"),
    Transition("extract", STATUS_DEGRADED, STATUS_EXTRACTED, "模型恢复后重试抽取"),
)


def _build_indexes() -> tuple[dict[str, frozenset[str]], dict[str, str], dict[str, frozenset[str]], frozenset[str]]:
    """从迁移表派生三组索引，避免维护两份互相漂移的状态定义。"""

    sources: dict[str, set[str]] = {}
    targets: dict[str, str] = {}
    outgoing: dict[str, set[str]] = {}
    self_loops: set[tuple[str, str, str]] = set()
    for transition in TRANSITION_TABLE:
        sources.setdefault(transition.action, set()).add(transition.source)
        previous = targets.get(transition.action)
        if previous is not None and previous != transition.target:
            raise RuntimeError(f"动作 {transition.action} 映射到多个目标态，状态推进不可判定")
        targets[transition.action] = transition.target
        if transition.source == transition.target:
            self_loops.add((transition.source, transition.target, transition.action))
        else:
            outgoing.setdefault(transition.source, set()).add(transition.target)
    return (
        {action: frozenset(values) for action, values in sources.items()},
        dict(targets),
        {status: frozenset(values) for status, values in outgoing.items()},
        frozenset(self_loops),
    )


ACTION_SOURCES, ACTION_TARGET, TRANSITIONS, SELF_LOOPS = _build_indexes()

#: 允许「原地记因」的动作集合（驳回）。
SELF_LOOP_ACTIONS: frozenset[str] = frozenset({action for _, _, action in SELF_LOOPS})


def validate_transition_table() -> None:
    """自检迁移表：所有状态必须在 9 态内，且每个动作恰好一个目标态。"""

    for transition in TRANSITION_TABLE:
        if transition.source not in LEDGER_STATUSES or transition.target not in LEDGER_STATUSES:
            raise StateTransitionError(
                STATE_UNKNOWN_STATUS,
                source=transition.source,
                target=transition.target,
                action=transition.action,
            )
        if ACTION_TARGET[transition.action] != transition.target:
            raise StateTransitionError(
                STATE_ACTION_NOT_ALLOWED,
                source=transition.source,
                target=transition.target,
                action=transition.action,
                detail="动作目标态不唯一",
            )


def assert_transition(source: str, target: str, *, action: str = "") -> str:
    """守卫：校验 ``source → target`` 合法，非法跃迁抛明确错误。

    ``action`` 仅用于允许驳回的原地记因（``pending_confirm → pending_confirm``）；
    其余自环一律拒绝。
    """

    if source not in LEDGER_STATUSES or target not in LEDGER_STATUSES:
        raise StateTransitionError(
            STATE_UNKNOWN_STATUS, source=source, target=target, action=action
        )
    if source == target:
        if action and (source, target, action) in SELF_LOOPS:
            return target
        raise StateTransitionError(
            STATE_ILLEGAL_TRANSITION,
            source=source,
            target=target,
            action=action,
            detail="同一状态不构成迁移",
        )
    if target not in TRANSITIONS.get(source, frozenset()):
        raise StateTransitionError(
            STATE_ILLEGAL_TRANSITION,
            source=source,
            target=target,
            action=action,
            detail=f"{source} 仅允许迁移到 {sorted(TRANSITIONS.get(source, frozenset()))}",
        )
    return target


def can_transition(source: str, target: str, *, action: str = "") -> bool:
    """是否合法迁移（守卫的非抛错版本）。"""

    try:
        assert_transition(source, target, action=action)
    except StateTransitionError:
        return False
    return True


def target_for_action(source: str, action: str) -> str:
    """按动作反推目标态；动作不适用于当前状态时抛明确错误。

    已处于目标态时返回 ``source``（幂等重复执行），但驳回自环例外——
    驳回需要每次都记原因，因此走正常路径返回 ``pending_confirm``。
    """

    if source not in LEDGER_STATUSES:
        raise StateTransitionError(STATE_UNKNOWN_STATUS, source=source, action=action)
    target = ACTION_TARGET.get(action)
    if target is None:
        raise StateTransitionError(STATE_UNKNOWN_ACTION, source=source, action=action)
    if source == target and action not in SELF_LOOP_ACTIONS:
        return source
    if source not in ACTION_SOURCES.get(action, frozenset()):
        raise StateTransitionError(
            STATE_ACTION_NOT_ALLOWED,
            source=source,
            target=target,
            action=action,
            detail=f"该动作仅允许源自 {sorted(ACTION_SOURCES.get(action, frozenset()))}",
        )
    return target


__all__ = [
    "ACTION_SOURCES",
    "ACTION_TARGET",
    "ERROR_MESSAGES",
    "LEDGER_STATUSES",
    "MAIN_STATUSES",
    "SELF_LOOPS",
    "SELF_LOOP_ACTIONS",
    "STATE_ACTION_NOT_ALLOWED",
    "STATE_ILLEGAL_TRANSITION",
    "STATE_ITEM_NOT_FOUND",
    "STATE_UNKNOWN_ACTION",
    "STATE_UNKNOWN_STATUS",
    "STATUS_CONFIRMED",
    "STATUS_DEGRADED",
    "STATUS_DRAFT",
    "STATUS_EXTRACTED",
    "STATUS_FAILED",
    "STATUS_PENDING_CONFIRM",
    "STATUS_RECEIPTED",
    "STATUS_TRANSCRIBED",
    "STATUS_WRITTEN_BACK",
    "TERMINAL_STATUSES",
    "TRANSITIONS",
    "TRANSITION_TABLE",
    "StateTransitionError",
    "Transition",
    "assert_transition",
    "can_transition",
    "target_for_action",
    "validate_transition_table",
]
