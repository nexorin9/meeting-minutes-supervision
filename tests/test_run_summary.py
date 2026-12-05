"""运行摘要单测：摘要与 JSON 数字一致、超阈值提示、单条失败错误码可读。

三条断言各管一件事；终端文本与 JSON 都从同一份 :class:`RunSummaryData` 取数，
这里逐项把两边的数字抠出来对齐，防止两处各写一套而对不上。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from minutes_supervision.export.package import ERR_EXPORT_FILE_WRITE, write_package
from minutes_supervision.layout import split_threshold
from minutes_supervision.models import Segment
from minutes_supervision.runsummary import (
    build_run_summary,
    render_terminal_summary,
    write_run_summary,
)
from minutes_supervision.ui.sample_data import demo_items, demo_items_bulk, demo_meeting


def _segments() -> list[Segment]:
    """两段转写，便于只核对数字不被字幕内容干扰。"""

    return [
        Segment(index=0, start_ms=0, end_ms=4600, text="甲", speaker="SPK1", track="主录.wav"),
        Segment(index=1, start_ms=8000, end_ms=12600, text="乙", speaker="SPK2", track="主录.wav"),
    ]


def _number(terminal: str, pattern: str) -> int:
    """从终端摘要里抠出一个数字，抠不到即断言失败。"""

    match = re.search(pattern, terminal)
    assert match, f"终端摘要里找不到 {pattern!r}"
    return int(match.group(1))


def test_terminal_summary_matches_json_numbers(tmp_path: Path):
    """终端摘要与 run-summary.json 的每一项数字都相等。"""

    meeting = demo_meeting()
    items = demo_items()
    summary = build_run_summary(
        meeting,
        _segments(),
        items,
        error_codes=[{"code": "llm_not_configured", "target": "llm", "detail": "未配置"}],
        drift_rows=[{"track": "主录.wav", "code": "speakers_drift_exceeded", "note": "分轨标注"}],
        degraded=True,
        model_calls=3,
        elapsed_ms=1234,
    )
    path = tmp_path / "run-summary.json"
    write_run_summary(path, summary)
    data = json.loads(path.read_text(encoding="utf-8"))
    terminal = render_terminal_summary(summary)

    for key, pattern in (
        ("segment_count", r"转写 (\d+) 段"),
        ("item_count", r"事项 (\d+) 条"),
        ("pending_count", r"待判定 (\d+) 条"),
        ("degraded_count", r"降级 (\d+) 条"),
        ("elapsed_ms", r"耗时 (\d+) ms"),
        ("model_calls", r"模型调用 (\d+) 次"),
        ("row_limit", r"行上限 (\d+)"),
    ):
        assert _number(terminal, pattern) == data[key], f"{key} 两处不相等"

    assert _number(terminal, r"错误码 (\d+) 条") == len(data["error_codes"])
    assert _number(terminal, r"漂移轨 (\d+) 条") == len(data["track_drift"])
    assert ("是否降级 是" if data["degraded"] else "是否降级 否") in terminal

    # ui/summary.py 的 RunSummary 复用同一份数据，数字也逐项相等。
    ui_summary = summary.as_ui_summary()
    assert (
        ui_summary.segment_count,
        ui_summary.item_count,
        ui_summary.pending_count,
        ui_summary.degraded_count,
        ui_summary.elapsed_ms,
    ) == (
        data["segment_count"],
        data["item_count"],
        data["pending_count"],
        data["degraded_count"],
        data["elapsed_ms"],
    )


def test_over_200_rows_prompts_split_without_truncation(tmp_path: Path):
    """单批超 200 行时摘要与导出物都提示分批，且不静默截断。"""

    meeting = demo_meeting()
    segments = _segments()
    items = demo_items_bulk(split_threshold() + 1)

    summary = build_run_summary(meeting, segments, items)
    data = summary.to_dict()
    assert "分批导出" in data["split_hint"]
    assert str(len(items)) in data["split_hint"]
    assert "未做截断" in data["split_hint"]
    assert "分批导出" in render_terminal_summary(summary)
    assert data["item_count"] == len(items)
    assert data["truncated"] is False

    result = write_package(tmp_path, meeting, segments, items)
    on_disk = json.loads((result.directory / "run-summary.json").read_text(encoding="utf-8"))
    manifest = json.loads((result.directory / "package.json").read_text(encoding="utf-8"))
    assert "分批导出" in on_disk["split_hint"]
    assert "分批导出" in manifest["split_hint"]
    tsv_rows = (result.directory / "items.tsv").read_text(encoding="utf-8").splitlines()
    assert len(tsv_rows) == len(items) + 1


def test_single_failure_error_code_is_readable(tmp_path: Path, monkeypatch):
    """单条写盘失败的错误码在 JSON 与终端摘要里都可读。"""

    original = Path.write_text

    def fail_speakers(self, data, *args, **kwargs):
        if self.name == "speakers.csv":
            raise OSError("permission denied")
        return original(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_speakers)
    meeting = demo_meeting()
    summary = build_run_summary(meeting, _segments(), demo_items())
    result = write_package(tmp_path, meeting, _segments(), demo_items(), summary=summary)

    data = json.loads((result.directory / "run-summary.json").read_text(encoding="utf-8"))
    entry = next(
        error for error in data["error_codes"]
        if error["code"] == ERR_EXPORT_FILE_WRITE and error["target"] == "speakers.csv"
    )
    assert "permission denied" in entry["detail"]

    terminal = render_terminal_summary(summary)
    assert f"[{ERR_EXPORT_FILE_WRITE}] speakers.csv" in terminal
    assert "permission denied" in terminal
    assert data["degraded"] is True
    assert data["degraded_count"] >= 1
