"""批次扫描：按 ``inbox/<batch_id>/<record_id>/`` 发现批次、音轨与名册。

现场现实：录音文件名带中文与空格、元信息有时没落盘、同一场会有多台设备各录一段。
扫描器只做**发现与归类**，不猜内容：

* 缺 ``meta.yaml`` 时用 ``batch_id`` 兜底并标「会议号待人工确认」；
* 文件名异常只记录不抛异常；
* 同一 ``record_id`` 下的多个音频按文件名排序归为一轨组，供后续按 ``offset_sec`` 拼接。
"""

from __future__ import annotations

import hashlib
import wave
from dataclasses import dataclass, field
from pathlib import Path

from ..ledger.query import REQUIRED_ITEM_FIELDS, item_from_mapping, map_columns
from ..models import Item, Meeting, RosterEntry, Track
from .meta import MetaError, MetaPayload, apply_meta, parse_meta, read_text_with_fallback
from .roster import RosterError, load_roster

AUDIO_EXTENSIONS = (".wav", ".m4a", ".amr", ".mp3", ".flac", ".ogg", ".aac", ".wma")
ROSTER_EXTENSIONS = (".xlsx", ".csv", ".tsv")
META_FILENAME = "meta.yaml"
LONG_FILENAME_CHARS = 120  # 超过即标注，不抛异常


@dataclass
class RecordScan:
    """一个 ``<record_id>`` 目录的扫描结果。"""

    record_id: str
    directory: Path
    meta_payload: MetaPayload | None = None
    meta_path: Path | None = None
    audio_files: list[Path] = field(default_factory=list)
    roster_files: list[Path] = field(default_factory=list)
    roster_entries: list[RosterEntry] = field(default_factory=list)
    rejected_rows: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def audio_group(self) -> list[Path]:
        """同一 ``record_id`` 下的音轨组，按文件名排序供后续按偏移拼接。"""

        return sorted(self.audio_files, key=lambda p: p.name)

    @property
    def has_meta(self) -> bool:
        return self.meta_payload is not None


def _is_hidden(path: Path) -> bool:
    return path.name.startswith(".")


def probe_wav(path: Path) -> tuple[float | None, int | None, int | None]:
    """读 WAV 头拿时长 / 采样率 / 声道。非 WAV 或读失败返回 ``(None, None, None)``。

    正式探测（ffprobe + 非 16k 转码）见 ingest/audio.py；
    这里只做 stdlib 级别的轻量探测，保证批量扫描不依赖外部进程。
    """

    if path.suffix.lower() != ".wav":
        return None, None, None
    try:
        with wave.open(str(path), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            channels = handle.getnchannels()
    except (wave.Error, OSError, EOFError):
        return None, None, None
    duration = frames / float(rate) if rate else None
    return duration, rate, channels


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan_record(record_id: str, directory: Path) -> RecordScan:
    """扫描单个记录目录。"""

    scan = RecordScan(record_id=record_id, directory=directory)

    for child in sorted(directory.iterdir(), key=lambda p: p.name):
        if not child.is_file() or _is_hidden(child):
            continue
        if len(child.name) > LONG_FILENAME_CHARS:
            scan.warnings.append(f"文件名超长（{len(child.name)} 字符）：{child.name}")
        suffix = child.suffix.lower()
        if child.name == META_FILENAME or suffix in {".yaml", ".yml"}:
            if scan.meta_path is None:
                scan.meta_path = child
            continue
        if suffix in AUDIO_EXTENSIONS:
            scan.audio_files.append(child)
            continue
        if suffix in ROSTER_EXTENSIONS:
            scan.roster_files.append(child)
            continue
        # 非预期扩展名只记录，不抛异常；中文与空格文件名不受影响
        scan.warnings.append(f"跳过未识别文件：{child.name}")

    if scan.meta_path is not None:
        try:
            scan.meta_payload = parse_meta(scan.meta_path)
            if scan.meta_payload.encoding != "utf-8":
                scan.warnings.append(
                    f"{scan.meta_path.name}：以 {scan.meta_payload.encoding} 解码"
                )
        except MetaError as exc:
            scan.warnings.append(str(exc))

    for roster_path in scan.roster_files:
        try:
            result = load_roster(roster_path)
            scan.roster_entries.extend(result.entries)
            for rejected in result.rejected:
                scan.rejected_rows.append(rejected.to_tsv())
                scan.warnings.append(f"{roster_path.name}：第 {rejected.line_no} 行未采用（{rejected.reason}）")
        except RosterError as exc:
            scan.warnings.append(str(exc))

    return scan


def scan_batch(inbox: Path, batch_id: str) -> list[RecordScan]:
    """扫描一个批次目录下的全部记录。"""

    batch_dir = inbox / batch_id
    if not batch_dir.is_dir():
        return []
    scans: list[RecordScan] = []
    for child in sorted(batch_dir.iterdir(), key=lambda p: p.name):
        if child.is_dir() and not _is_hidden(child):
            scans.append(scan_record(child.name, child))
    return scans


def scan_inbox(inbox: Path) -> dict[str, list[RecordScan]]:
    """扫描整个 ``inbox``，返回 ``{batch_id: [RecordScan, ...]}``。"""

    if not inbox.is_dir():
        return {}
    batches: dict[str, list[RecordScan]] = {}
    for child in sorted(inbox.iterdir(), key=lambda p: p.name):
        if child.is_dir() and not _is_hidden(child):
            # 空批次目录也进入清单，值置空列表，由下游显式告警而不是静默漏掉
            batches[child.name] = scan_batch(inbox, child.name)
    return batches


def build_meeting(batch_id: str, scans: list[RecordScan]) -> Meeting:
    """把一批记录的扫描结果拼成内部会议结构。"""

    meta_records = [s for s in scans if s.meta_payload is not None]
    primary = meta_records[0].meta_payload if meta_records else None

    meeting = Meeting(
        batch_id=batch_id,
        meeting_id=primary.meeting_id if primary and primary.meeting_id else batch_id,
        meeting_date=primary.meeting_date if primary else "",
        dept_code=primary.dept_code if primary else "",
        dept_name=primary.dept_name if primary else "",
        topic=primary.topic if primary else "",
        title=primary.title if primary else "",
    )
    if primary is None:
        meeting.meta_missing = True
        meeting.warnings.append("meta.yaml 缺失：会议号待人工确认")
    if not scans:
        meeting.warnings.append("空批次目录：无记录、无音轨、无元信息")

    for scan in scans:
        if scan.meta_payload is not None:
            apply_meta(meeting, scan.meta_payload)
        meeting.roster.extend(scan.roster_entries)
        meeting.warnings.extend(scan.warnings)

    # 各轨偏移以批次主元信息为准；其他记录补齐自己没有声明的轨
    offsets: dict[str, float] = dict(primary.seats) if primary else {}
    default_offset = primary.offset_sec if primary else 0.0
    for scan in scans:
        if scan.meta_payload is None:
            continue
        for stem, value in scan.meta_payload.seats.items():
            offsets.setdefault(stem, value)

    for scan in scans:
        # audio_group 按文件名排序；同记录多轨归入同一轨组，按各自偏移拼时间轴
        for audio in scan.audio_group:
            duration, rate, channels = probe_wav(audio)
            track = Track(
                record_id=scan.record_id,
                path=str(audio),
                filename=audio.name,
                offset_sec=offsets.get(audio.stem, default_offset),
                duration_sec=duration,
                sample_rate=rate,
                channels=channels,
                note="" if duration is not None else "未探测到时长（非 WAV 或文件损坏）",
            )
            meeting.tracks.append(track)

    return meeting


class IngestError(Exception):
    """文件投递解析失败（缺列 / 空文件）。``code`` 与可用列名可核对。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        available_columns: list[str] | None = None,
    ) -> None:
        self.code = code
        self.detail = detail
        self.available_columns = list(available_columns or [])
        text = f"[{code}] 文件投递解析失败"
        if self.available_columns:
            text += "；可用列名：" + ", ".join(self.available_columns)
        if detail:
            text += f"：{detail}"
        super().__init__(text)


def load_delivered_items(path: Path) -> list[Item]:
    """文件投递形态：把上期督办事项 tsv/csv 归一成内部 Item 列表。

    表头允许中文别名；缺关键列时报 ``ingest_missing_column`` 并列出实际列名，
    不静默返回空集。
    """

    text, _ = read_text_with_fallback(path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise IngestError("ingest_empty_file", path.name)

    header = [cell.strip() for cell in lines[0].split(delimiter)]
    columns = map_columns(header)
    missing = [field for field in REQUIRED_ITEM_FIELDS if field not in columns]
    if missing:
        raise IngestError(
            "ingest_missing_column",
            f"缺少字段：{', '.join(missing)}",
            available_columns=header,
        )

    items: list[Item] = []
    for line_no, line in enumerate(lines[1:], start=2):
        cells = [cell.strip() for cell in line.split(delimiter)]
        if not any(cells):
            continue
        row = {name: cells[index] if index < len(cells) else "" for index, name in enumerate(header)}
        items.append(item_from_mapping(row, source=f"{path.name}:{line_no}"))
    return items
