"""任务 56：bench 人工基线对照基准。

用竖切夹具会话里的真实形态会议跑一遍，断言报告含四段耗时与漏项率字段，
并用注入时钟让数值可逐段核对；基线对照的漏项 / 多出项另有纯函数断言。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from minutes_supervision.bench import (
    DEFAULT_BASELINE,
    PHASES,
    BenchConfig,
    compare_with_baseline,
    run_bench,
)
from minutes_supervision.models import Item


def test_bench_reports_phases_and_comparison(
    project_root: Path,
    local_endpoint: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """四段耗时 / 条目数 / 漏项率字段齐备且数值可核对。"""

    monkeypatch.setenv("ASR_BASE_URL", local_endpoint)
    monkeypatch.setenv("ASR_API_KEY", "local-fixture")
    monkeypatch.setenv("ASR_MODEL", "sensevoice")
    monkeypatch.setenv("ASR_TIMEOUT", "10")
    monkeypatch.setenv("LLM_BASE_URL", local_endpoint)
    monkeypatch.setenv("LLM_API_KEY", "local-fixture")
    monkeypatch.setenv("LLM_MODEL", "meeting-items")
    monkeypatch.setenv("LLM_TIMEOUT", "10")
    monkeypatch.setenv("LLM_MAX_RETRIES", "0")

    # 每次读时钟 +0.5 s：四段各 0.5 s，总计 2.0 s。
    ticks = iter(index * 0.5 for index in range(10))
    config = BenchConfig(
        clock=lambda: next(ticks),
        reports_dir=tmp_path / "reports",
        verbose=True,
    )

    report = run_bench(project_root / "tests" / "samples" / "inbox", tmp_path / "out", config)

    assert report["batch_id"] == "2026-W45-院务会"
    assert set(report["phase_elapsed_sec"]) == set(PHASES)
    assert report["item_count"] >= 1
    assert isinstance(report["segment_count"], int)
    for phase in PHASES:
        assert report["phase_elapsed_sec"][phase] == pytest.approx(0.5)
    assert report["total_elapsed_sec"] == pytest.approx(sum(report["phase_elapsed_sec"].values()))
    assert report["total_elapsed_sec"] == pytest.approx(2.0)

    comparison = report["comparison"]
    assert 0.0 <= comparison["miss_rate"] <= 1.0
    assert comparison["extra_count"] >= 0
    assert comparison["baseline_item_count"] == 3
    assert report["human_baseline"]["source"], "基线耗时必须标注来源"

    report_path = Path(report["report_path"])
    assert report_path.exists()
    on_disk = json.loads(report_path.read_text(encoding="utf-8"))
    assert on_disk["phase_elapsed_sec"] == report["phase_elapsed_sec"]
    assert on_disk["comparison"] == comparison


def test_compare_with_baseline_counts_misses_and_extras() -> None:
    """漏掉一条基线项、多出一条产品项：漏项率与多出项数可核对。"""

    items = [
        Item(item_no="1", item_text="补齐全院急诊设备巡检记录"),
        Item(item_no="2", item_text="统一术前讨论记录模板并补齐各科室记录"),
        Item(item_no="3", item_text="一条与基线无关的额外事项"),
    ]
    result = compare_with_baseline(items, DEFAULT_BASELINE)

    assert result["missed_items"] == ["补签夜班交接班本缺页"]
    assert result["miss_rate"] == pytest.approx(1 / 3)
    assert result["extra_items"] == ["一条与基线无关的额外事项"]
    assert result["extra_count"] == 1
