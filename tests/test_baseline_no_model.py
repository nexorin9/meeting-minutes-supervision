"""任务 37 端到端基线：模型不可达 → 只出转写与待人工整理标记。

把 ``LLM_BASE_URL`` 指向已关闭的本地端口（本地协议替身对模型通道关闭），
ASR 仍走正常替身，跑完整条 batch。断言产物只有转写与待人工整理标记：
没有任何判定、没有事项数据行、没有回执或台账状态推进。
"""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from minutes_supervision.cli import run_batch
from tests.fakes.stack import Handler

BATCH_ID = "2026-W45-院务会"


def test_model_unreachable_batch_has_no_outcomes_and_no_ledger_progress(
    project_root: Path,
    local_endpoint: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """整批降级：转写可见，事项表空表头，无判定字段、无状态推进。"""

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]

    monkeypatch.setenv("ASR_BASE_URL", local_endpoint)
    monkeypatch.setenv("ASR_API_KEY", "local-fixture")
    monkeypatch.setenv("ASR_MODEL", "sensevoice")
    monkeypatch.setenv("ASR_TIMEOUT", "10")
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{closed_port}")
    monkeypatch.setenv("LLM_API_KEY", "local-fixture")
    monkeypatch.setenv("LLM_MODEL", "meeting-items")
    monkeypatch.setenv("LLM_TIMEOUT", "1")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")
    # 替身对模型通道也关闭；即便误连也不会拿到任何候选。
    monkeypatch.setattr(Handler, "fail_llm", True)
    monkeypatch.setattr("minutes_supervision.llm.gateway._sleep", lambda _seconds: None)

    inbox = project_root / "tests" / "samples" / "inbox"
    out_root = tmp_path / "out"
    exit_code = run_batch(inbox, out_root)
    assert exit_code in (0, 1), f"降级路径不应崩溃：{exit_code}"

    captured = capsys.readouterr()
    assert "只出转写与待人工整理标记" in captured.err
    assert "降级：无判定" in captured.out

    package = out_root / BATCH_ID
    transcript = (package / "transcript.srt").read_text(encoding="utf-8")
    minutes = (package / "minutes.md").read_text(encoding="utf-8")
    item_rows = (package / "items.tsv").read_text(encoding="utf-8").splitlines()

    # 转写与字幕仍在：降级不抹掉已拿到的客观事实。
    assert "-->" in transcript and "[SPK" in transcript
    # 待人工整理标记在位，且没有判定字段。
    assert "待人工逐条确认" in minutes
    for forbidden in ("合规", "违规", "已完成", "责任判定"):
        assert forbidden not in minutes
        assert forbidden not in "\n".join(item_rows)
    # 事项表只有表头：一条候选也没有，更没有确认 / 回执 / 状态推进。
    assert len(item_rows) == 1, f"降级不应产出事项：{item_rows}"
    assert not list(out_root.rglob("*.db")), "不得在降级路径创建台账"
    assert not (package / "receipts.tsv").exists()
