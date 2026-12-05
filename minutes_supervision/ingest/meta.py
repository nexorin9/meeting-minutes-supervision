"""meta.yaml 解析与会议三元键校验：会议事实的权威入口。

现场落盘的编码不统一，先 UTF-8 再 GB18030 兜底；解析失败不猜默认值，
而是把错误暴露给调用方，由上层标注「会议号待人工确认」。

跨系统匹配用**会议号 + 日期 + 科室**三重键，缺任一项拒绝自动匹配，
产出「需人工指认会议」标记而不是猜。日期归一为 ``YYYY-MM-DD``，
``offset_sec`` 允许负值并保留小数。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from ..models import Meeting

ENCODINGS = ("utf-8", "utf-8-sig", "gb18030")

# 会议三元键：缺任一项都不得自动匹配
TRIPLE_KEY_LABELS = {
    "meeting_id": "会议号",
    "meeting_date": "会议日期",
    "dept_code": "科室代码",
}

_DATE_PATTERNS = (
    re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$"),
    re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$"),
    re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})$"),
    re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?$"),
    re.compile(r"^(\d{4})(\d{2})(\d{2})$"),
)


class MetaError(Exception):
    """meta.yaml 无法解析（编码不对 / YAML 结构不对 / 字段非法）。

    ``code`` 为明确的机器可读错误码，便于上层进运行摘要。
    """

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        message = {
            "meta_encoding_unsupported": "无法用 UTF-8 / GB18030 解码",
            "meta_yaml_invalid": "YAML 解析失败",
            "meta_not_mapping": "顶层不是映射结构",
            "meta_invalid_date": "会议日期非法（应为 YYYY-MM-DD）",
        }.get(code, code)
        super().__init__(f"[{code}] {message}" + (f"：{detail}" if detail else ""))


def read_text_with_fallback(path: Path) -> tuple[str, str]:
    """按 UTF-8 → UTF-8-BOM → GB18030 顺序解码，返回 ``(文本, 命中编码)``。"""

    raw = path.read_bytes()
    for encoding in ENCODINGS:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise MetaError("meta_encoding_unsupported", path.name)


def normalize_date(value: Any) -> str:
    """把会议日期归一为 ``YYYY-MM-DD``；非法值抛 ``meta_invalid_date``。"""

    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    for pattern in _DATE_PATTERNS:
        match = pattern.match(text)
        if match:
            year, month, day = (int(part) for part in match.groups())
            try:
                return date(year, month, day).isoformat()
            except ValueError as exc:
                raise MetaError("meta_invalid_date", text) from exc
    raise MetaError("meta_invalid_date", text or "空值")


@dataclass
class MetaPayload:
    """meta.yaml 的解析结果。"""

    meeting_id: str = ""
    meeting_date: str = ""
    dept_code: str = ""
    dept_name: str = ""
    topic: str = ""
    title: str = ""
    offset_sec: float = 0.0
    seats: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    encoding: str = "utf-8"
    warnings: list[str] = field(default_factory=list)
    roster_declaration: str = ""
    missing_keys: list[str] = field(default_factory=list)
    auto_match_allowed: bool = False
    needs_manual_meeting: bool = True


def _as_float(value: Any, default: float = 0.0) -> float:
    """偏移允许负值小数；解析失败才回落默认值。"""

    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_meta(path: Path) -> MetaPayload:
    """解析 meta.yaml；缺字段不抛异常，交给上游按「待人工确认」处理。

    若 ``meeting_id`` / ``meeting_date`` / ``dept_code`` 任一缺失，
    产出 ``auto_match_allowed=False`` + ``needs_manual_meeting=True``。
    """

    text, encoding = read_text_with_fallback(path)
    try:
        raw = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise MetaError("meta_yaml_invalid", exc.__class__.__name__) from exc
    except ValueError as exc:
        # PyYAML 会把 2026-13-40 当时间戳构造，非法日期在此处抛出 ValueError
        match = re.search(r"(?:meeting_date|会议日期)\s*:\s*(\S+)", text)
        raise MetaError("meta_invalid_date", match.group(1) if match else str(exc)) from exc
    if not isinstance(raw, dict):
        raise MetaError("meta_not_mapping", path.name)

    seats_raw = raw.get("offsets") or raw.get("seats") or raw.get("轨道偏移") or {}
    seats: dict[str, float] = {}
    if isinstance(seats_raw, dict):
        for key, value in seats_raw.items():
            seats[str(key)] = _as_float(value)
        legacy_seats = raw.get("座位")
        if isinstance(legacy_seats, dict):
            for key, value in legacy_seats.items():
                seats.setdefault(str(key), _as_float(value))

    raw_date = raw.get("meeting_date") or raw.get("会议日期")
    normalized_date = normalize_date(raw_date) if raw_date not in (None, "") else ""

    declaration = (
        raw.get("roster")
        or raw.get("roster_file")
        or raw.get("参会岗位表")
        or raw.get("position_table")
        or ""
    )

    payload = MetaPayload(
        meeting_id=str(raw.get("meeting_id") or raw.get("会议号") or "").strip(),
        meeting_date=normalized_date,
        dept_code=str(raw.get("dept_code") or raw.get("科室代码") or "").strip(),
        dept_name=str(raw.get("dept_name") or raw.get("科室") or "").strip(),
        topic=str(raw.get("topic") or raw.get("议题") or "").strip(),
        title=str(raw.get("title") or raw.get("会议名称") or "").strip(),
        offset_sec=_as_float(raw.get("offset_sec")),
        seats=seats,
        encoding=encoding,
        roster_declaration=str(declaration).strip(),
    )
    payload.missing_keys = [
        label for field_name, label in TRIPLE_KEY_LABELS.items() if not getattr(payload, field_name)
    ]
    payload.auto_match_allowed = not payload.missing_keys
    payload.needs_manual_meeting = bool(payload.missing_keys)
    if payload.needs_manual_meeting:
        payload.warnings.append(
            "需人工指认会议：三元键不完整（缺 " + " / ".join(payload.missing_keys) + "）"
        )

    payload.extra = {
        k: v
        for k, v in raw.items()
        if k not in {
            "meeting_id", "meeting_date", "dept_code", "dept_name", "topic", "title",
            "offset_sec", "offsets", "seats", "轨道偏移", "座位", "roster",
            "roster_file", "参会岗位表", "position_table",
        }
    }
    return payload


def apply_meta(meeting: Meeting, payload: MetaPayload) -> None:
    """把 meta 内容写回会议对象（缺字段保留批次兜底值）。

    三元键不完整时不自动匹配，同时在会议告警里留下「需人工指认会议」。
    """

    if payload.meeting_id:
        meeting.meeting_id = payload.meeting_id
    if payload.meeting_date:
        meeting.meeting_date = payload.meeting_date
    if payload.dept_code:
        meeting.dept_code = payload.dept_code
    if payload.dept_name:
        meeting.dept_name = payload.dept_name
    if payload.topic:
        meeting.topic = payload.topic
    if payload.title:
        meeting.title = payload.title
    if payload.needs_manual_meeting:
        warning = "需人工指认会议：三元键不完整（缺 " + " / ".join(payload.missing_keys) + "）"
        if warning not in meeting.warnings:
            meeting.warnings.append(warning)
    meeting.warnings.extend(warning for warning in payload.warnings if warning not in meeting.warnings)
