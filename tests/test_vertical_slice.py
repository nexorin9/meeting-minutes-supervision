"""端到端竖切：真实形态输入 → 第一条带依据的督办事项 → 落导出包。

覆盖四条主线：
1. 批次扫描（缺 meta.yaml、GB18030 生僻字、合并单元格、中文与空格文件名）；
2. ASR 客户端按真实协议取回分段（含说话人编号）；
3. 模型通道按 OpenAI 兼容协议取回结构化候选；
4. 一条命令产出 minutes.md / items.tsv / transcript.srt，且事项带责任岗位、
   期限、证据秒点与依据条款号。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from minutes_supervision.basis.clauses import clause_by_id
from minutes_supervision.config import AsrConfig, LlmConfig
from minutes_supervision.ingest.scanner import build_meeting, scan_inbox

BATCH_ID = "2026-W45-院务会"


@pytest.fixture()
def inbox_dir(project_root: Path) -> Path:
    return project_root / "tests" / "samples" / "inbox"


@pytest.fixture()
def scanned(inbox_dir: Path):
    batches = scan_inbox(inbox_dir)
    assert BATCH_ID in batches, f"未发现批次 {BATCH_ID}，实际：{list(batches)}"
    return build_meeting(BATCH_ID, batches[BATCH_ID])


def test_scanner_tolerates_missing_meta_and_mixed_rosters(scanned):
    """缺 meta.yaml 的记录不炸；xlsx 与 GB18030 csv 两路岗位表都进来了。"""

    assert scanned.meeting_id == "YW-2026-044"
    assert scanned.meeting_date == "2026-11-12"
    assert scanned.dept_code == "YW"

    roles = {entry.role for entry in scanned.roster}
    assert {"院办秘书", "医疗质量管理科", "医务科", "设备科", "护理部"} <= roles

    # GB18030 生僻字（邵彧 / 蔺玥）解码正确
    participants = {entry.participant for entry in scanned.roster}
    assert "邵彧" in participants and "蔺玥" in participants

    # 合并单元格前向填充：医务科的科室由上一行继承
    medical = next(entry for entry in scanned.roster if entry.role == "医务科")
    assert medical.dept == "医务科"


def test_scanner_finds_two_tracks_with_offsets(scanned):
    """两条轨：主录 8 kHz、补录 22.05 kHz；补录声明偏移 +2.5 秒。"""

    filenames = {track.filename for track in scanned.tracks}
    assert filenames == {"第一会议室 主录.wav", "旁听席 补录.wav"}

    main = next(track for track in scanned.tracks if "主录" in track.filename)
    side = next(track for track in scanned.tracks if "补录" in track.filename)
    assert main.sample_rate == 8000
    assert side.sample_rate == 22050
    assert side.offset_sec == pytest.approx(2.5)


def test_asr_client_speaks_openai_compatible_protocol(local_endpoint, scanned):
    """ASR 客户端按 multipart + Bearer 协议取回带 speaker 的分段。"""

    from minutes_supervision.asr.client import transcribe_track

    config = AsrConfig(
        base_url=local_endpoint,
        api_key="local-fixture",
        model="sensevoice",
        timeout=30.0,
    )
    track = scanned.tracks[0]
    segments = transcribe_track(config, Path(track.path), track_label=track.filename)

    assert segments, "转写应返回分段"
    assert all(segment.speaker for segment in segments), "每段都应带说话人编号"
    assert segments[0].start_ms == 0
    assert segments[0].end_ms == 4600


def test_model_gateway_returns_structured_items(local_endpoint):
    """模型通道按 OpenAI 兼容协议 + json_schema 取回结构化候选。"""

    from minutes_supervision.extract.items import extract_candidates

    config = LlmConfig(
        base_url=local_endpoint,
        api_key="local-fixture",
        model="meeting-items",
        timeout=30.0,
    )
    candidates = extract_candidates(config, "会议转写正文占位")
    assert len(candidates) == 4
    assert candidates[0].owner_role_candidate == "设备科"
    assert candidates[-1].needs_review is True


def test_batch_command_produces_first_verified_item(project_root, inbox_dir, local_endpoint, tmp_path):
    """一条命令跑完竖切：产出三件导出物，且至少一条事项带岗位/期限/秒点/条款号。"""

    env = dict(os.environ)
    env.update(
        {
            "ASR_BASE_URL": local_endpoint,
            "ASR_API_KEY": "local-fixture",
            "ASR_MODEL": "sensevoice",
            "ASR_TIMEOUT": "30",
            "LLM_BASE_URL": local_endpoint,
            "LLM_API_KEY": "local-fixture",
            "LLM_MODEL": "meeting-items",
            "LLM_TIMEOUT": "30",
            "PYTHONPATH": str(project_root),
        }
    )
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "minutes_supervision",
            "batch",
            "--inbox",
            str(inbox_dir),
            "--out",
            str(out_dir),
        ],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"batch 失败：\n{result.stdout}\n{result.stderr}"

    package = out_dir / BATCH_ID
    minutes = package / "minutes.md"
    items = package / "items.tsv"
    srt = package / "transcript.srt"
    assert minutes.exists() and items.exists() and srt.exists()

    rows = items.read_text(encoding="utf-8").splitlines()
    header, data_rows = rows[0], rows[1:]
    assert len(data_rows) == 4, f"应有 4 条事项，实际 {len(data_rows)}"

    # 第一条：设备科 / 下周五之前 / 有回听秒点
    first = data_rows[0]
    assert "设备科" in first
    assert "2026-11-20" in first or "11-20" in first, f"下周五应归一为绝对日期：{first}"
    assert "00:" in first

    # 依据条款号：术前讨论与交接班两条应带条款
    with_clause = [row for row in data_rows if "八-4" in row or "五-8" in row]
    assert len(with_clause) >= 2, f"应有两条事项带依据条款号：{data_rows}"

    # 缺岗位/期限的一条应落 needs_review（状态列显示待人工确认 + 待补）
    assert any("待指认" in row for row in data_rows), f"缺岗位的一条应显示待指认：{data_rows}"

    # 字幕里能核到事项的秒点
    srt_text = srt.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:04,600" in srt_text
    assert "[SPK1]" in srt_text

    # 纪要草稿按议题分节
    minutes_text = minutes.read_text(encoding="utf-8")
    assert minutes_text.startswith("# ")
    assert "## " in minutes_text
    assert "待人工逐条确认" in minutes_text


def test_clause_table_is_verbatim_and_traceable():
    """条款原文逐字、可回指文号与条号。"""

    clause = clause_by_id("core18-08-04")
    assert clause is not None
    assert clause.text == "术前讨论的结论应当记入病历。"
    assert clause.doc_number == "国卫医发〔2018〕8号"
    assert clause.citation == "国卫医发〔2018〕8号 八（术前讨论制度）第 4 条"
