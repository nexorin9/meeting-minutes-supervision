"""七态：默认 / 悬停 / 按下 / 焦点可见 / 禁用 / 加载 / 空与错。

基线里的「空与错」在终端上拆成空态与错态两套文案（空态给下一步动作，
错态给原因与处置建议），合计仍是七态口径。每态有独立文案，骨架页逐态可看。

色值一律取自 ``tokens.py``，本模块不写裸色值。
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import tokens
from ..layout import TONE_ROLES

STATE_DEFAULT = "default"
STATE_HOVER = "hover"
STATE_PRESSED = "pressed"
STATE_FOCUS = "focus"
STATE_DISABLED = "disabled"
STATE_LOADING = "loading"
STATE_EMPTY = "empty"
STATE_ERROR = "error"

ALL_STATES = (
    STATE_DEFAULT,
    STATE_HOVER,
    STATE_PRESSED,
    STATE_FOCUS,
    STATE_DISABLED,
    STATE_LOADING,
    STATE_EMPTY,
    STATE_ERROR,
)

#: 基线的七态口径（「空与错」合一，终端上拆成两套文案）。
SEVEN_STATES = ("默认", "悬停", "按下", "焦点可见", "禁用", "加载", "空与错")

_TINT = tokens.TINT["terminal"]


@dataclass(frozen=True)
class StateStyle:
    """一个状态在终端会话上的配色与文案。"""

    name: str
    label: str
    note: str
    bg: str
    fg: str
    accent: str
    dim: bool = False
    bold: bool = False


STYLES: dict[str, StateStyle] = {
    STATE_DEFAULT: StateStyle(
        name=STATE_DEFAULT,
        label="默认",
        note="默认态：一屏的主角是运行摘要那一行计数，督办事项表在下。",
        bg=tokens.TERMINAL_SURFACE,
        fg=tokens.TERMINAL_TEXT,
        accent=tokens.TERMINAL_ACCENT,
    ),
    STATE_HOVER: StateStyle(
        name=STATE_HOVER,
        label="悬停",
        note="悬停态：指针所在行底色加深，提示该行可展开原话。",
        bg=_TINT["hover"],
        fg=tokens.TERMINAL_TEXT,
        accent=tokens.TERMINAL_ACCENT,
    ),
    STATE_PRESSED: StateStyle(
        name=STATE_PRESSED,
        label="按下",
        note="按下态：行反显并加粗，表示当前选中的条目。",
        bg=_TINT["pressed"],
        fg=tokens.TERMINAL_TEXT,
        accent=tokens.TERMINAL_ACCENT,
        bold=True,
    ),
    STATE_FOCUS: StateStyle(
        name=STATE_FOCUS,
        label="焦点可见",
        note="焦点可见态：焦点环用强调色描边并加下划线，键盘可达。",
        bg=_TINT["selected"],
        fg=tokens.TERMINAL_TEXT,
        accent=_TINT["focus-ring"],
        bold=True,
    ),
    STATE_DISABLED: StateStyle(
        name=STATE_DISABLED,
        label="禁用",
        note="禁用态：模型通道不可用，本批只出转写与待人工整理标记，不产出任何判定。",
        bg=_TINT["disabled-bg"],
        fg=_TINT["disabled-text"],
        accent=_TINT["disabled-text"],
        dim=True,
    ),
    STATE_LOADING: StateStyle(
        name=STATE_LOADING,
        label="加载",
        note="加载态：按转写、抽取、规则、导出四段报进度，超过两秒给进度条。",
        bg=tokens.TERMINAL_SURFACE,
        fg=tokens.TERMINAL_TEXT,
        accent=_TINT["loading-bar"],
    ),
    STATE_EMPTY: StateStyle(
        name=STATE_EMPTY,
        label="空态",
        note=(
            "空态：本批没有待确认事项。下一步："
            "python -m minutes_supervision batch --inbox 批次目录 --out out"
        ),
        bg=tokens.TERMINAL_SURFACE,
        fg=tokens.TERMINAL_TEXT_MUTED,
        accent=tokens.TERMINAL_INFO,
    ),
    STATE_ERROR: StateStyle(
        name=STATE_ERROR,
        label="错态",
        note=(
            "错态：端点不可达，本批未产出任何判定。下一步：检查 LLM_BASE_URL 与 "
            "LLM_API_KEY 后重跑；只想听录音可先看 transcript.srt。"
        ),
        bg=tokens.TERMINAL_SURFACE,
        fg=tokens.TERMINAL_ERROR,
        accent=tokens.TERMINAL_ERROR,
    ),
}


def state_style(name: str) -> StateStyle:
    """取某个状态的样式；未知状态报明确错误。"""

    try:
        return STYLES[name]
    except KeyError:
        raise ValueError(
            f"未知状态 {name!r}，可用状态：{'、'.join(ALL_STATES)}"
        ) from None


def base_bg() -> str:
    """普通行的底色（悬停与按下等状态只改当前行）。"""

    return tokens.TERMINAL_SURFACE


def terminal_tone_color(tone: str, style: StateStyle) -> str:
    """语气 → 终端色值；禁用态统一走占位色。"""

    if style.dim:
        return style.fg
    role = TONE_ROLES.get(tone, "primary-text")
    return tokens.ROLE_TERMINAL[role]


def export_tone_color(tone: str) -> str:
    """语气 → 导出报告页色值。"""

    role = TONE_ROLES.get(tone, "primary-text")
    return tokens.ROLE_EXPORT[role]


# ── 三态与反馈：文案 + 显式错误码（色值一律来自令牌角色层） ─────────────

#: 未知类别的显式错误码：拼错类别时报错而不是静默什么都不显示。
ERR_UNKNOWN_ERROR_KIND = "ui_unknown_error_kind"
ERR_UNKNOWN_EMPTY_KIND = "ui_unknown_empty_kind"
ERR_UNKNOWN_FEEDBACK_KIND = "ui_unknown_feedback_kind"

# 错误态四类：端点不可达 / 模型降级 / 字段缺失 / 权限不足。
ERROR_ENDPOINT = "endpoint_unreachable"
ERROR_MODEL_DEGRADED = "model_degraded"
ERROR_FIELD_MISSING = "field_missing"
ERROR_PERMISSION = "permission_denied"


@dataclass(frozen=True)
class ErrorNotice:
    """一类错误的可读文案与处置建议（不显示堆栈）。"""

    code: str
    title: str
    advice: str
    tone: str


ERROR_NOTICES: dict[str, ErrorNotice] = {
    ERROR_ENDPOINT: ErrorNotice(
        code=ERROR_ENDPOINT,
        title="端点不可达：本次没有拿到任何判定。",
        advice=(
            "处置：检查 ASR_BASE_URL / SUPERVISION_BASE_URL 与院内网络后重跑；"
            "只想回听可先看 transcript.srt。"
        ),
        tone="failure",
    ),
    ERROR_MODEL_DEGRADED: ErrorNotice(
        code=ERROR_MODEL_DEGRADED,
        title="模型降级：本批只出转写与待人工整理标记，不产出任何判定。",
        advice=(
            "处置：检查 LLM_BASE_URL 与 LLM_API_KEY 后重跑；"
            "降级没有推进任何督办状态，台账保持原样。"
        ),
        tone="alert",
    ),
    ERROR_FIELD_MISSING: ErrorNotice(
        code=ERROR_FIELD_MISSING,
        title="字段缺失：事项缺责任岗位或期限，未进入写回。",
        advice=(
            "处置：在逐条确认里补齐责任岗位与期限后再写回；"
            "缺字段的行留在待确认清单并标「需补全」。"
        ),
        tone="alert",
    ),
    ERROR_PERMISSION: ErrorNotice(
        code=ERROR_PERMISSION,
        title="权限不足：督办系统拒绝了写回请求（HTTP 403）。",
        advice=(
            "处置：联系信息科确认 SUPERVISION_TOKEN 的权限范围后重试；"
            "本批其余条目不受影响，失败项进重放清单。"
        ),
        tone="failure",
    ),
}


def error_notice(kind: str) -> ErrorNotice:
    """按错误码取文案；未知类别给显式错误码。"""

    try:
        return ERROR_NOTICES[kind]
    except KeyError:
        raise ValueError(
            f"[{ERR_UNKNOWN_ERROR_KIND}] 未知错误类别 {kind!r}，可用类别：{'、'.join(ERROR_NOTICES)}"
        ) from None


# 空态三种：名单为空 / 无待确认事项 / 本批无新增督办。
EMPTY_ROSTER = "roster_empty"
EMPTY_PENDING = "pending_empty"
EMPTY_NO_NEW = "no_new_items"


@dataclass(frozen=True)
class EmptyNotice:
    """一类空态的说明与下一步动作。"""

    kind: str
    message: str
    action: str


EMPTY_NOTICES: dict[str, EmptyNotice] = {
    EMPTY_ROSTER: EmptyNotice(
        kind=EMPTY_ROSTER,
        message="参会岗位表为空，无法把匿名说话人归位到责任岗位。",
        action=(
            "下一步：补齐参会岗位表 xlsx（岗位 → 参会人 → 设备位）后重跑："
            "python -m minutes_supervision batch --inbox 批次目录 --out out"
        ),
    ),
    EMPTY_PENDING: EmptyNotice(
        kind=EMPTY_PENDING,
        message="本批没有待确认事项。",
        action=(
            "下一步：先跑一次批处理拿到事项表："
            "python -m minutes_supervision batch --inbox 批次目录 --out out"
        ),
    ),
    EMPTY_NO_NEW: EmptyNotice(
        kind=EMPTY_NO_NEW,
        message="本批没有新增督办事项。",
        action=(
            "下一步：用 ledger 查上次未销号事项，确认本场是否沿用旧单："
            "python -m minutes_supervision ledger --unsettled"
        ),
    ),
}


def empty_notice(kind: str) -> EmptyNotice:
    """按空态类别取文案；未知类别给显式错误码。"""

    try:
        return EMPTY_NOTICES[kind]
    except KeyError:
        raise ValueError(
            f"[{ERR_UNKNOWN_EMPTY_KIND}] 未知空态类别 {kind!r}，可用类别：{'、'.join(EMPTY_NOTICES)}"
        ) from None


# 反馈三条：确认成功 / 写回成功 / 单条失败。
FEEDBACK_CONFIRM = "confirm_ok"
FEEDBACK_WRITEBACK = "writeback_ok"
FEEDBACK_ITEM_FAILED = "item_failed"


@dataclass(frozen=True)
class FeedbackNotice:
    """一条 toast 式反馈：文本前缀（rich 前缀，非 emoji）+ 语义语气 + 缺省说明。"""

    kind: str
    prefix: str
    tone: str
    hint: str


FEEDBACK_NOTICES: dict[str, FeedbackNotice] = {
    FEEDBACK_CONFIRM: FeedbackNotice(
        kind=FEEDBACK_CONFIRM,
        prefix="[确认成功]",
        tone="pass",
        hint="确认人与确认时间已落台账，状态置为已确认。",
    ),
    FEEDBACK_WRITEBACK: FeedbackNotice(
        kind=FEEDBACK_WRITEBACK,
        prefix="[写回成功]",
        tone="pass",
        hint="已拿到回执号，回执进本地台账，状态置为已回执。",
    ),
    FEEDBACK_ITEM_FAILED: FeedbackNotice(
        kind=FEEDBACK_ITEM_FAILED,
        prefix="[单条失败]",
        tone="failure",
        hint="定位：failed-items.tsv 的同批行；按错误码修复后沿同一幂等键单独重投。",
    ),
}


def feedback_notice(kind: str) -> FeedbackNotice:
    """按反馈类别取文案；未知类别给显式错误码。"""

    try:
        return FEEDBACK_NOTICES[kind]
    except KeyError:
        raise ValueError(
            f"[{ERR_UNKNOWN_FEEDBACK_KIND}] 未知反馈类别 {kind!r}，可用类别：{'、'.join(FEEDBACK_NOTICES)}"
        ) from None


def terminal_role_color(role: str) -> str:
    """语义角色 → 终端色值（直接取令牌角色层）。"""

    return tokens.ROLE_TERMINAL[role]


def export_role_color(role: str) -> str:
    """语义角色 → 导出页色值（直接取令牌角色层）。"""

    return tokens.ROLE_EXPORT[role]


#: 加载态的分阶段进度：转写 → 抽取 → 规则 → 导出。
PROGRESS_PHASES: tuple[str, ...] = ("转写", "抽取", "规则", "导出")
