"""导出包七件套与版式单测。

覆盖三件事：
1. 七个固定文件名全部落盘，package.json 的清单、行数与内部结构自洽；
2. 单件写盘失败记错误码、批状态 degraded，其余文件照常落盘；
3. 版式：事项表固定列宽 / 右对齐 / 秒点强调标记，秒点能在字幕里定位，
   纪要分节数与议题数一致，speakers.csv 与待核表列宽走令牌。
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from minutes_supervision.export.package import (
    EVIDENCE_MARK,
    ERR_EXPORT_FILE_WRITE,
    ITEM_COLUMNS,
    PACKAGE_FILENAMES,
    PENDING_COLUMNS,
    REVIEW_NOTE,
    SPEAKER_COLUMNS,
    build_sections,
    render_items_tsv,
    render_minutes_md,
    write_package,
)
from minutes_supervision.export.srt import format_srt, locate_seconds, seconds_label
from minutes_supervision.models import Segment
from minutes_supervision.textutil import display_width
from minutes_supervision.ui.sample_data import demo_items, demo_meeting


def _segments() -> list[Segment]:
    """每条事项的证据秒点都有一条 cue 覆盖，便于回听定位。"""

    return [
        Segment(index=0, start_ms=0, end_ms=4600, text="各位，今天先过一下议题", speaker="SPK1", track="主录.wav"),
        Segment(index=1, start_ms=8000, end_ms=12600, text="夜班缺口让护理部先统计一下", speaker="SPK1", track="主录.wav"),
        Segment(index=2, start_ms=13000, end_ms=18400, text="设备科本周内把通风系统检查一遍", speaker="SPK2", track="主录.wav"),
        Segment(index=3, start_ms=30000, end_ms=35200, text="回执那部分医务科月底前更新", speaker="SPK2", track="主录.wav"),
        Segment(index=4, start_ms=41000, end_ms=44100, text="这个材料会后我们再补", speaker="SPK1", track="主录.wav"),
    ]


# ── 一、七件套写盘与行数自洽 ─────────────────────────────────────────


def test_seven_files_all_land_with_consistent_manifest(tmp_path: Path):
    """七个固定文件名全部落盘，清单与行数逐文件一致。"""

    meeting = demo_meeting()
    segments = _segments()
    items = demo_items()
    result = write_package(tmp_path, meeting, segments, items)

    assert result.directory == tmp_path / meeting.batch_id
    assert set(result.names) == set(PACKAGE_FILENAMES)
    for name in PACKAGE_FILENAMES:
        assert (result.directory / name).is_file(), f"缺文件：{name}"

    manifest = json.loads((result.directory / "package.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in manifest["files"]] == list(PACKAGE_FILENAMES)
    assert manifest["batch_id"] == meeting.batch_id
    assert manifest["meeting_key"] == {
        "meeting_id": meeting.meeting_id,
        "meeting_date": meeting.meeting_date,
        "dept_code": meeting.dept_code,
    }
    for entry in manifest["files"]:
        actual = len((result.directory / entry["name"]).read_text(encoding="utf-8").splitlines())
        assert entry["lines"] == actual, f"{entry['name']} 行数不一致"
        assert entry["status"] == "ok"
    assert result.degraded is False


def test_file_line_counts_match_internal_structure(tmp_path: Path):
    """各文件的行数与其内部结构一致（表头 + 数据行、每条 cue 四行）。"""

    meeting = demo_meeting()
    segments = _segments()
    items = demo_items()
    write_package(tmp_path, meeting, segments, items)
    directory = tmp_path / meeting.batch_id

    items_rows = (directory / "items.tsv").read_text(encoding="utf-8").splitlines()
    assert len(items_rows) == 1 + len(items)

    srt_rows = (directory / "transcript.srt").read_text(encoding="utf-8").splitlines()
    assert len(srt_rows) == 4 * len(segments) - 1

    summary = json.loads((directory / "run-summary.json").read_text(encoding="utf-8"))
    assert summary["segment_count"] == len(segments)
    assert summary["item_count"] == len(items)
    assert summary["pending_count"] == sum(1 for item in items if item.needs_review)


def test_single_file_failure_records_code_and_continues(tmp_path: Path, monkeypatch):
    """一件写盘失败记错误码继续写其余，批状态 degraded。"""

    original = Path.write_text

    def fail_items(self, data, *args, **kwargs):
        if self.name == "items.tsv":
            raise OSError("disk full")
        return original(self, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_items)
    result = write_package(tmp_path, demo_meeting(), _segments(), demo_items())

    assert result.degraded is True
    assert "items.tsv" not in result.names
    assert set(result.names) == set(PACKAGE_FILENAMES) - {"items.tsv"}

    codes = [entry["code"] for entry in result.error_codes]
    assert ERR_EXPORT_FILE_WRITE in codes

    manifest = json.loads((result.directory / "package.json").read_text(encoding="utf-8"))
    failed = next(entry for entry in manifest["files"] if entry["name"] == "items.tsv")
    assert failed["status"] == "failed"
    assert failed["error_code"] == ERR_EXPORT_FILE_WRITE
    assert failed["lines"] == 0
    assert manifest["degraded"] is True

    summary = json.loads((result.directory / "run-summary.json").read_text(encoding="utf-8"))
    assert any(
        entry["code"] == ERR_EXPORT_FILE_WRITE and entry["target"] == "items.tsv"
        for entry in summary["error_codes"]
    )
    assert summary["degraded"] is True


# ── 二、事项表版式 ───────────────────────────────────────────────────


def test_items_tsv_fixed_columns_and_evidence_emphasis():
    """事项表表头与列宽固定，数值列右对齐，秒点列带强调前缀。"""

    text = render_items_tsv(demo_items())
    rows = [line.split("\t") for line in text.splitlines()]
    assert [cell.strip() for cell in rows[0]] == [name for name, _width, _align in ITEM_COLUMNS]

    for row in rows[1:]:
        assert len(row) == len(ITEM_COLUMNS)
        for cell, (_name, width, _align) in zip(row, ITEM_COLUMNS):
            assert display_width(cell) == width, f"列宽不符：{cell!r}"

    seconds = rows[1][3]
    assert seconds.strip().startswith(EVIDENCE_MARK)
    assert seconds.endswith("00:13")
    assert seconds.strip() == f"{EVIDENCE_MARK}00:13"


def test_evidence_seconds_are_locatable_in_transcript():
    """items.tsv 的证据秒点能在 transcript.srt 中定位，字幕格式正确。"""

    segments = _segments()
    text = format_srt(segments)
    for index, block in enumerate(text.strip().split("\n\n"), start=1):
        rows = block.splitlines()
        assert rows[0] == str(index)
        assert re.fullmatch(
            r"\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}", rows[1]
        )
        assert rows[2].startswith("[SPK")

    for item in demo_items():
        label = seconds_label(item.evidence_start_ms)
        assert locate_seconds(text, label), f"秒点 {label} 在字幕里定位不到"


# ── 三、纪要分节与其余两表版式 ──────────────────────────────────────


def test_minutes_sections_match_topic_count_and_review_note():
    """纪要分节数与议题数一致，节末标提出岗位、依据与人工确认提示。"""

    items = demo_items()
    text = render_minutes_md(demo_meeting(), items)
    headings = [
        line for line in text.splitlines()
        if line.startswith("## ") and not line.startswith("### ")
    ]
    topics = {item.topic or "待归类议题" for item in items}
    assert len(headings) == len(topics)

    sections = build_sections(items)
    assert [section["title"] for section in sections] == [line[3:] for line in headings]
    assert "本节由「设备科」提出" in text
    assert "依据条款号" in text
    assert text.count(REVIEW_NOTE) >= len(items)
    assert all(section["review_note"] == REVIEW_NOTE for section in sections)


def test_speakers_csv_and_pending_tsv_use_token_columns(tmp_path: Path):
    """speakers.csv 与待核表列宽、表头固定，数值列按令牌右对齐。"""

    meeting = demo_meeting()
    pending_rows = [["张三", "12", "00:13", "主录.wav", "张山", "未命中待补录"]]
    result = write_package(
        tmp_path, meeting, _segments(), demo_items(), pending_rows=pending_rows
    )

    speakers = list(csv.reader(io.StringIO((result.directory / "speakers.csv").read_text(encoding="utf-8"))))
    assert [cell.strip() for cell in speakers[0]] == [name for name, _width, _align in SPEAKER_COLUMNS]
    for row in speakers[1:]:
        assert len(row) == len(SPEAKER_COLUMNS)
        for cell, (_name, width, _align) in zip(row, SPEAKER_COLUMNS):
            assert display_width(cell) == width

    pending = (result.directory / "named-terms-pending.tsv").read_text(encoding="utf-8").splitlines()
    header, *data_rows = [line.split("\t") for line in pending]
    assert [cell.strip() for cell in header] == [name for name, _width, _align in PENDING_COLUMNS]
    assert len(data_rows) == len(pending_rows)
    for row in data_rows:
        assert len(row) == len(PENDING_COLUMNS)
        for cell, (_name, width, _align) in zip(row, PENDING_COLUMNS):
            assert display_width(cell) == width
    assert "12" in data_rows[0][1]
