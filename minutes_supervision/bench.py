"""bench：一场真实形态会议的人工基线对照基准。

把「录音 → 可交办的督办事项表」从头跑一遍，分转写 / 抽取 / 规则 / 导出四段
计时，并与院办秘书的人工誊写结果对照：人工找到的事项产品漏了几条（漏项率）、
产品多出了几条（假阳性）。基线耗时按固定记录填写并标注来源，保证数字可复现、
可核对；报告落在 ``reports/bench-<batch_id>.json``。
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .asr.client import AsrError, transcribe_track
from .cli import _max_duration_ms, _merge_tracks
from .config import (
    PROJECT_ROOT,
    AsrConfig,
    LlmConfig,
    load_asr_config,
    load_llm_config,
)
from .export.package import write_package
from .extract.items import build_items, extract_candidates
from .ingest.scanner import build_meeting, scan_inbox
from .llm.gateway import LlmError
from .models import Item, Meeting, Segment

PHASES = ("transcribe", "extract", "rules", "export")


@dataclass(frozen=True)
class HumanBaseline:
    """人工基线：事项原文、匹配关键词、誊写耗时与来源标注。"""

    batch_id: str
    items: tuple[str, ...]
    keywords: tuple[tuple[str, ...], ...]
    elapsed_sec: float
    source: str


#: 固定基线：院办秘书听同一场院务会录音、逐条誊写的事项与耗时记录。
#: 第 4 条候选「规范院区秩序管理」是模型多出的低置信提示，不在人工基线内。
DEFAULT_BASELINE = HumanBaseline(
    batch_id="2026-W45-院务会",
    items=(
        "补齐全院急诊设备巡检记录",
        "统一术前讨论记录模板并补齐各科室记录",
        "补签夜班交接班本缺页",
    ),
    keywords=(
        ("急诊设备巡检", "巡检记录"),
        ("术前讨论记录模板", "术前讨论"),
        ("交接班本", "交接班签字"),
    ),
    elapsed_sec=40 * 60,
    source="院办秘书人工听录音逐条誊写记录（任务 56 固定样本，40 分钟）",
)


@dataclass
class BenchConfig:
    """bench 的可注入配置：端点、时钟、基线与报告目录。"""

    asr: AsrConfig | None = None
    llm: LlmConfig | None = None
    clock: Callable[[], float] = field(default_factory=time.perf_counter)
    baseline: HumanBaseline | None = None
    reports_dir: Path | None = None
    verbose: bool = False


def _matched_baseline(text: str, baseline: HumanBaseline) -> int | None:
    """返回事项命中的基线序号；命中多个时取第一个，未命中返回 None。"""

    for index, keywords in enumerate(baseline.keywords):
        if any(keyword in text for keyword in keywords):
            return index
    return None


def compare_with_baseline(items: list[Item], baseline: HumanBaseline) -> dict[str, Any]:
    """统计漏项率与多出项；返回可核对的对照明细。"""

    texts = [item.item_text for item in items]
    hit_indices = {matched for text in texts if (matched := _matched_baseline(text, baseline)) is not None}

    missed = [
        text for index, text in enumerate(baseline.items) if index not in hit_indices
    ]
    extra = [text for text in texts if _matched_baseline(text, baseline) is None]
    total = len(baseline.items)
    return {
        "baseline_item_count": total,
        "product_item_count": len(items),
        "missed_items": missed,
        "miss_rate": (len(missed) / total) if total else 0.0,
        "extra_items": extra,
        "extra_count": len(extra),
    }


def run_bench(inbox: Path, out: Path, config: BenchConfig | None = None) -> dict[str, Any]:
    """跑一场真实形态会议，返回含四段耗时与基线对照的 dict，并落 JSON 报告。"""

    cfg = config or BenchConfig()
    baseline = cfg.baseline or DEFAULT_BASELINE
    asr_config = cfg.asr if cfg.asr is not None else load_asr_config()
    llm_config = cfg.llm if cfg.llm is not None else load_llm_config()

    batches = scan_inbox(inbox)
    if not batches:
        raise ValueError(f"{inbox} 下没有发现任何批次目录")
    batch_id = next(iter(batches))
    meeting: Meeting = build_meeting(batch_id, batches[batch_id])

    segments: list[Segment] = []
    items: list[Item] = []
    degraded = False
    asr_errors: list[str] = []

    start = cfg.clock()
    # --- 段 1：转写（含多轨合并与时间轴归一） ---
    per_track: dict[str, list[Segment]] = {}
    for track in meeting.tracks:
        try:
            per_track[track.filename] = transcribe_track(
                asr_config, Path(track.path), track_label=track.filename
            )
        except AsrError as exc:
            asr_errors.append(f"{track.filename}：{exc}")
    segments = _merge_tracks(meeting, per_track)
    t_transcribe = cfg.clock()

    # --- 段 2：抽取（模型通道产出候选） ---
    transcript_text = "".join(segment.text for segment in segments)
    candidates: list[dict[str, Any]] = []
    try:
        candidates = extract_candidates(llm_config, transcript_text)
    except LlmError as exc:
        degraded = True
    t_extract = cfg.clock()

    # --- 段 3：规则（岗位 / 期限 / 证据 / 条款逐条核验） ---
    try:
        duration_ms = _max_duration_ms(meeting)
        items = build_items(candidates, segments, meeting, duration_ms=duration_ms)
    except LlmError:
        degraded = True
    t_rules = cfg.clock()

    # --- 段 4：导出（七件套写盘） ---
    result = write_package(out, meeting, segments, items)
    t_export = cfg.clock()

    phase_elapsed = {
        "transcribe": max(0.0, t_transcribe - start),
        "extract": max(0.0, t_extract - t_transcribe),
        "rules": max(0.0, t_rules - t_extract),
        "export": max(0.0, t_export - t_rules),
    }
    total_elapsed = max(0.0, t_export - start)

    comparison = compare_with_baseline(items, baseline)
    report: dict[str, Any] = {
        "batch_id": batch_id,
        "meeting_id": meeting.meeting_id,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_elapsed_sec": total_elapsed,
        "phase_elapsed_sec": phase_elapsed,
        "segment_count": len(segments),
        "item_count": len(items),
        "degraded": degraded,
        "asr_errors": asr_errors,
        "human_baseline": {
            "batch_id": baseline.batch_id,
            "item_count": len(baseline.items),
            "elapsed_sec": baseline.elapsed_sec,
            "source": baseline.source,
            "items": list(baseline.items),
        },
        "comparison": comparison,
        "export_directory": str(result.directory),
    }

    reports_dir = cfg.reports_dir if cfg.reports_dir is not None else PROJECT_ROOT / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_path = reports_dir / f"bench-{batch_id}.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report["report_path"] = str(report_path)

    if cfg.verbose:
        print(
            f"bench {batch_id}｜总耗时 {total_elapsed:.3f}s"
            f"｜事项 {len(items)} 条"
            f"｜漏项率 {comparison['miss_rate']:.1%}"
            f"｜多出 {comparison['extra_count']} 条",
            file=sys.stdout,
        )
    return report


__all__ = [
    "PHASES",
    "DEFAULT_BASELINE",
    "BenchConfig",
    "HumanBaseline",
    "compare_with_baseline",
    "run_bench",
]
