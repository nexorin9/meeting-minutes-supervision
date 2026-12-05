"""任务 19：meta.yaml 解析、编码兜底与三元键校验的五条断言。"""

from __future__ import annotations

from pathlib import Path

import pytest

from minutes_supervision.ingest.meta import MetaError, apply_meta, parse_meta
from minutes_supervision.models import Meeting


def _write(path: Path, body: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(body.encode(encoding))
    return path


COMPLETE = """meeting_id: YW-2026-044
meeting_date: 2026年11月12日
dept_code: YW
dept_name: 院办
offset_sec: -1.25
roster: 参会岗位表.xlsx
"""


def test_complete_meta_normalizes_date_and_triple_key(tmp_path: Path) -> None:
    """完整元信息：日期归一、三元键完整、允许自动匹配。"""

    payload = parse_meta(_write(tmp_path / "meta.yaml", COMPLETE))
    assert payload.meeting_id == "YW-2026-044"
    assert payload.meeting_date == "2026-11-12"
    assert payload.dept_code == "YW"
    assert payload.auto_match_allowed is True
    assert payload.needs_manual_meeting is False
    assert payload.roster_declaration == "参会岗位表.xlsx"

    meeting = Meeting(batch_id="B-1", meeting_id="", meeting_date="", dept_code="")
    apply_meta(meeting, payload)
    assert (meeting.meeting_id, meeting.meeting_date, meeting.dept_code) == (
        "YW-2026-044", "2026-11-12", "YW"
    )


def test_missing_meeting_id_rejects_auto_match(tmp_path: Path) -> None:
    """缺会议号：拒绝自动匹配并产出「需人工指认会议」标记。"""

    payload = parse_meta(_write(tmp_path / "meta.yaml", "meeting_date: 2026-11-12\ndept_code: YW\n"))
    assert payload.auto_match_allowed is False
    assert payload.needs_manual_meeting is True
    assert payload.missing_keys == ["会议号"]

    meeting = Meeting(batch_id="B-1", meeting_id="B-1", meeting_date="", dept_code="")
    apply_meta(meeting, payload)
    assert any("需人工指认会议" in warning for warning in meeting.warnings)


def test_invalid_date_reports_explicit_error_code(tmp_path: Path) -> None:
    """非法日期不猜值，报 meta_invalid_date 错误码。"""

    path = _write(tmp_path / "meta.yaml", "meeting_id: YW-1\nmeeting_date: 2026-13-40\ndept_code: YW\n")
    with pytest.raises(MetaError) as excinfo:
        parse_meta(path)
    assert excinfo.value.code == "meta_invalid_date"
    assert "2026-13-40" in str(excinfo.value)


def test_gb18030_fallback_decodes_rare_characters(tmp_path: Path) -> None:
    """GB18030 落盘元信息按兜底编码解码，生僻字保留。"""

    body = "meeting_id: YW-2\nmeeting_date: 2026-11-12\ndept_code: YW\ntitle: 院务会 蔺玥\n"
    payload = parse_meta(_write(tmp_path / "meta.yaml", body, encoding="gb18030"))
    assert payload.encoding == "gb18030"
    assert "蔺玥" in payload.title


def test_negative_fractional_offset_is_preserved(tmp_path: Path) -> None:
    """offset_sec 允许负值小数；各轨偏移同样保留符号与精度。"""

    body = """meeting_id: YW-3
meeting_date: 2026-11-12
dept_code: YW
offset_sec: -2.75
offsets:
  旁听席 补录: -0.5
"""
    payload = parse_meta(_write(tmp_path / "meta.yaml", body))
    assert payload.offset_sec == pytest.approx(-2.75)
    assert payload.seats["旁听席 补录"] == pytest.approx(-0.5)
