"""UI 状态与打磨单测（任务 57）。

覆盖六件事：
1. 七态齐备（8 种具体状态 / 7 条基线口径，各有独立文案）；
2. 加载态分阶段进度（转写 / 抽取 / 规则 / 导出）+ 当前批次与轨数；
3. 错误态四类（端点不可达 / 模型降级 / 字段缺失 / 权限不足）可读文案与处置建议；
4. 空态三种（名单为空 / 无待确认事项 / 本批无新增督办）下一步动作；
5. 反馈三条（确认成功 / 写回成功 / 单条失败）+ 失败条目定位提示；
6. 三态在终端与导出报告页均可复现，且源码无 emoji 图标。
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest
from rich.console import Console

from minutes_supervision import tokens
from minutes_supervision.ui import (
    EMPTY_NO_NEW,
    EMPTY_PENDING,
    EMPTY_ROSTER,
    ERROR_ENDPOINT,
    ERROR_FIELD_MISSING,
    ERROR_MODEL_DEGRADED,
    ERROR_PERMISSION,
    FEEDBACK_CONFIRM,
    FEEDBACK_ITEM_FAILED,
    FEEDBACK_WRITEBACK,
    PROGRESS_PHASES,
    preview,
)
from minutes_supervision.ui.items_table import (
    render_empty_state,
    render_error_state,
    render_feedback,
    render_progress,
)
from minutes_supervision.ui.states import (
    ALL_STATES,
    EMPTY_NOTICES,
    ERROR_NOTICES,
    FEEDBACK_NOTICES,
    SEVEN_STATES,
    STATE_EMPTY,
    STATE_ERROR,
    STATE_LOADING,
    empty_notice,
    error_notice,
    feedback_notice,
    state_style,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = PROJECT_ROOT / "minutes_supervision" / "ui"

#: emoji 图标区段（U+1F300–U+1FAFF 图形符号、U+2600–U+27BF 杂项符号、
#: U+2B00–U+2BFF 杂项符号与箭头），中文、全角标点与文本箭头不在其中。
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]")


def _rgb(hex_color: str) -> str:
    """十六进制色值 → rich 输出的真彩色参数。"""

    value = hex_color.lstrip("#")
    red, green, blue = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    return f"38;2;{red};{green};{blue}"


def _render_console(width: int = 140) -> tuple[Console, io.StringIO]:
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
    )
    return console, buffer


# ── 一、七态齐备 ─────────────────────────────────────────────────────


def test_seven_states_are_complete_and_distinct():
    """七条基线口径齐备，终端拆成 8 种具体状态且文案互不重样。"""

    assert len(SEVEN_STATES) == 7
    assert len(ALL_STATES) == 8
    assert len({state_style(name).note for name in ALL_STATES}) == 8
    assert len({state_style(name).label for name in ALL_STATES}) == 8


def test_error_empty_feedback_categories_are_complete():
    """错误四类 / 空态三种 / 反馈三条 / 进度四阶段齐全。"""

    assert len(ERROR_NOTICES) == 4
    assert len(EMPTY_NOTICES) == 3
    assert len(FEEDBACK_NOTICES) == 3
    assert len(PROGRESS_PHASES) == 4
    assert PROGRESS_PHASES == ("转写", "抽取", "规则", "导出")


# ── 二、加载态分阶段进度 ─────────────────────────────────────────────


def test_loading_progress_has_stages_batch_tracks_and_token_color():
    """进度显示四阶段、当前批次与轨数，进度色走令牌。"""

    console, buffer = _render_console()
    render_progress(
        console,
        state_style(STATE_LOADING),
        batch_id="B-77",
        track_count=3,
        stage=2,
    )
    output = buffer.getvalue()
    assert "B-77" in output
    assert "3 条" in output
    for phase in PROGRESS_PHASES:
        assert phase in output
    assert "阶段：转写 → 抽取 → 规则 → 导出" in output
    assert _rgb(tokens.TINT["terminal"]["loading-bar"]) in output


# ── 三、错误态四类 ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "advice_marker"),
    [
        (ERROR_ENDPOINT, "ASR_BASE_URL"),
        (ERROR_MODEL_DEGRADED, "LLM_BASE_URL"),
        (ERROR_FIELD_MISSING, "补齐责任岗位"),
        (ERROR_PERMISSION, "SUPERVISION_TOKEN"),
    ],
)
def test_error_kinds_give_readable_advice_without_traceback(kind: str, advice_marker: str):
    """四类错误各给可读原因与处置建议，不显示堆栈。"""

    notice = error_notice(kind)
    assert notice.title and notice.advice
    assert "Traceback" not in notice.title + notice.advice
    assert advice_marker in notice.advice
    console, buffer = _render_console()
    render_error_state(console, state_style(STATE_ERROR), kind)
    output = buffer.getvalue()
    assert notice.title in output
    assert advice_marker in output
    assert "Traceback" not in output


# ── 四、空态三种 ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "message_marker"),
    [
        (EMPTY_ROSTER, "参会岗位表为空"),
        (EMPTY_PENDING, "本批没有待确认事项"),
        (EMPTY_NO_NEW, "本批没有新增督办事项"),
    ],
)
def test_empty_kinds_give_next_action(kind: str, message_marker: str):
    """三种空态各给下一步动作，不留空白页。"""

    notice = empty_notice(kind)
    assert message_marker in notice.message
    assert "下一步" in notice.action
    console, buffer = _render_console()
    render_empty_state(console, state_style(STATE_EMPTY), kind)
    output = buffer.getvalue()
    assert message_marker in output
    assert "下一步" in output


# ── 五、反馈三条 ─────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", [FEEDBACK_CONFIRM, FEEDBACK_WRITEBACK, FEEDBACK_ITEM_FAILED])
def test_feedback_renders_text_prefix(kind: str):
    """三条反馈用文本前缀（非 emoji）渲染，并带条目细节。"""

    notice = feedback_notice(kind)
    console, buffer = _render_console()
    render_feedback(console, kind, detail="第 2 条 · 错误码 writeback_422")
    output = buffer.getvalue()
    assert notice.prefix in output
    assert "第 2 条" in output


def test_item_failed_feedback_points_to_failed_items():
    """单条失败给失败条目定位提示，方便院办按错误码重放。"""

    console, buffer = _render_console()
    render_feedback(console, FEEDBACK_ITEM_FAILED)
    output = buffer.getvalue()
    assert "failed-items.tsv" in output
    assert "重投" in output


# ── 六、三态在终端与导出页复现 / 无 emoji ────────────────────────────


@pytest.mark.parametrize(
    ("state", "terminal_marker", "export_marker"),
    [
        ("loading", "批处理进度", "导出报告页：正在生成导出包"),
        ("error", "本批未产出任何判定", "导出报告页：本批未产出任何判定"),
        ("empty", "本批没有待确认事项", "导出报告页：本批没有待确认事项"),
    ],
)
def test_three_states_reproduce_in_terminal_and_export(
    tmp_path, state: str, terminal_marker: str, export_marker: str
):
    """加载 / 空 / 错三态在终端会话与导出报告页两处都能复现。"""

    target = tmp_path / f"preview-{state}.txt"
    assert preview.main(["--state", state, "--out", str(target)]) == 0
    output = target.read_text(encoding="utf-8")
    assert terminal_marker in output
    assert export_marker in output


def test_unknown_kinds_raise_with_explicit_error_code():
    """拼错错误 / 空态 / 反馈类别时带显式错误码，不静默无输出。"""

    from minutes_supervision.ui.states import (
        ERR_UNKNOWN_EMPTY_KIND,
        ERR_UNKNOWN_ERROR_KIND,
        ERR_UNKNOWN_FEEDBACK_KIND,
    )

    with pytest.raises(ValueError) as exc:
        error_notice("不存在")
    assert ERR_UNKNOWN_ERROR_KIND in str(exc.value)
    with pytest.raises(ValueError) as exc:
        empty_notice("不存在")
    assert ERR_UNKNOWN_EMPTY_KIND in str(exc.value)
    with pytest.raises(ValueError) as exc:
        feedback_notice("不存在")
    assert ERR_UNKNOWN_FEEDBACK_KIND in str(exc.value)


def test_ui_source_has_no_emoji_icons():
    """界面层源码不出现 emoji 图标（用文本符号与 rich 样式代替）。"""

    offenders = {
        str(source.relative_to(PROJECT_ROOT)): match.group(0)
        for source in UI_DIR.glob("*.py")
        if (match := EMOJI_RE.search(source.read_text(encoding="utf-8")))
    }
    assert not offenders, f"界面源码出现 emoji 图标：{offenders}"
