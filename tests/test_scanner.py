"""任务 5：批次扫描与批次目录发现的五条现场断言。"""

from __future__ import annotations

import wave
from pathlib import Path

from minutes_supervision.ingest.scanner import build_meeting, scan_inbox, scan_batch


def _write_wav(path: Path, seconds: float = 1.0, rate: int = 16000) -> None:
    """用 stdlib wave 造一条最小可探测音轨。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))


def _write_meta(path: Path, *, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


META = """meeting_id: YW-2026-044
meeting_date: 2026-11-12
dept_code: YW
offset_sec: 0
offsets:
  第一会议室 主录: 0
  旁听席 补录: 2.5
"""


def test_standard_batch(tmp_path: Path) -> None:
    """标准批次：三元键、音轨、名册都按约定目录结构发现。"""

    batch = tmp_path / "2026-W45-院务会"
    record = batch / "REC-001"
    _write_meta(record / "meta.yaml", body=META)
    _write_wav(record / "第一会议室 主录.wav")
    (record / "参会岗位表.csv").write_text("岗位,参会人\n院办秘书,沈亦然\n", encoding="utf-8")

    batches = scan_inbox(tmp_path)
    assert list(batches) == ["2026-W45-院务会"]
    meeting = build_meeting("2026-W45-院务会", batches["2026-W45-院务会"])
    assert (meeting.meeting_id, meeting.meeting_date, meeting.dept_code) == (
        "YW-2026-044", "2026-11-12", "YW"
    )
    assert len(meeting.tracks) == 1
    assert [entry.role for entry in meeting.roster] == ["院办秘书"]


def test_missing_meta_falls_back_to_batch_id(tmp_path: Path) -> None:
    """缺 meta.yaml：用 batch_id 兜底并明确标注会议号待人工确认。"""

    record = tmp_path / "B-02" / "REC-001"
    _write_wav(record / "录音.wav")

    scans = scan_batch(tmp_path, "B-02")
    assert scans and scans[0].has_meta is False
    meeting = build_meeting("B-02", scans)
    assert meeting.meeting_id == "B-02"
    assert meeting.meta_missing is True
    assert any("会议号待人工确认" in warning for warning in meeting.warnings)


def test_chinese_and_space_filename_and_unexpected_extension(tmp_path: Path) -> None:
    """中文与空格文件名完整保留；非预期扩展名只记录告警不抛异常。"""

    record = tmp_path / "B-03" / "REC-001"
    _write_wav(record / "第一会议室 主录 2026.wav")
    record.mkdir(parents=True, exist_ok=True)
    (record / "临时便签.txt").write_text("现场备注", encoding="utf-8")

    scans = scan_batch(tmp_path, "B-03")
    meeting = build_meeting("B-03", scans)
    assert [track.filename for track in meeting.tracks] == ["第一会议室 主录 2026.wav"]
    assert any("跳过未识别文件" in warning for warning in meeting.warnings)


def test_two_tracks_in_same_record_are_sorted_group(tmp_path: Path) -> None:
    """同记录两轨按文件名排序归组，各自采用 meta 声明的偏移。"""

    record = tmp_path / "B-04" / "REC-001"
    _write_meta(record / "meta.yaml", body=META)
    _write_wav(record / "旁听席 补录.wav", seconds=2.0, rate=22050)
    _write_wav(record / "第一会议室 主录.wav", seconds=3.0, rate=16000)

    scans = scan_batch(tmp_path, "B-04")
    expected = ["旁听席 补录.wav", "第一会议室 主录.wav"]  # 按文件名字典序
    assert [path.name for path in scans[0].audio_group] == expected

    meeting = build_meeting("B-04", scans)
    assert [track.filename for track in meeting.tracks] == expected
    assert [track.offset_sec for track in meeting.tracks] == [2.5, 0.0]


def test_empty_batch_directory_is_reported(tmp_path: Path) -> None:
    """空批次目录被列出但不炸，下游收到明确告警。"""

    (tmp_path / "B-05-空批次").mkdir(parents=True, exist_ok=True)

    batches = scan_inbox(tmp_path)
    assert batches["B-05-空批次"] == []

    meeting = build_meeting("B-05-空批次", batches["B-05-空批次"])
    assert meeting.tracks == []
    assert any("空批次目录" in warning for warning in meeting.warnings)
