"""音频探测、归一化转码与多轨偏移拼接。

现场录音格式杂，转写端点只收 16 kHz 单声道。本模块优先用 stdlib ``wave``
读 WAV 头拿时长 / 采样率 / 声道；``ffprobe`` / ``ffmpeg`` 只作为**可选**加速，
不可用时一律走纯 wave 兜底并给明确错误码，绝不硬依赖外部进程。

录音本体不入库：结果里只保留路径与 ``sha256`` 指纹，作为台账审计链的输入。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from ..models import Track

TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1

ERROR_CODES = {
    "audio_file_missing": "待探测音频不存在",
    "audio_probe_failed": "WAV 头损坏，无法探测时长 / 采样率 / 声道",
    "audio_probe_unsupported": "非 WAV 格式且 ffprobe 不可用，无法用 stdlib 探测",
    "audio_transcode_unavailable": "需转码为 16 kHz 单声道，但 ffmpeg 不可用",
    "audio_transcode_failed": "ffmpeg 转码失败",
    "audio_offset_missing": "音轨缺 offset_sec 声明，按 0.0 秒处理",
    "audio_timeline_empty": "没有可用于拼接的音轨",
}


class AudioError(Exception):
    """音频探测 / 转码失败。``code`` 为明确的机器可读错误码。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.message = ERROR_CODES.get(code, code)
        self.detail = detail
        super().__init__(f"[{code}] {self.message}" + (f"：{detail}" if detail else ""))


def sha256_of_file(path: Path) -> str:
    """只读文件流算指纹；录音本体不入库、不复制。"""

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class AudioProbe:
    """单轨探测结果：时长 / 采样率 / 声道 / 指纹 / 是否需归一化。"""

    path: str
    duration_sec: float
    sample_rate: int
    channels: int
    sha256: str
    needs_normalization: bool = False
    note: str = ""
    code: str = "audio_ok"

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "duration_sec": self.duration_sec,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "sha256": self.sha256,
            "needs_normalization": self.needs_normalization,
            "note": self.note,
            "code": self.code,
        }


def _probe_with_ffprobe(path: Path) -> tuple[float, int, int] | None:
    """可选加速：本机有 ffprobe 才调用，失败返回 None 由 wave 兜底。"""

    executable = shutil.which("ffprobe")
    if not executable:
        return None
    try:
        completed = subprocess.run(
            [
                executable, "-v", "error",
                "-show_entries", "format=duration:stream=sample_rate,channels",
                "-of", "json", str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        payload = json.loads(completed.stdout)
        stream = (payload.get("streams") or [{}])[0]
        rate = int(stream.get("sample_rate") or 0)
        channels = int(stream.get("channels") or 0)
        duration = float((payload.get("format") or {}).get("duration") or 0.0)
        if rate and channels and duration:
            return duration, rate, channels
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return None


def probe_audio(path: Path) -> AudioProbe:
    """探测一条音轨；非 WAV 且无 ffprobe 时报 ``audio_probe_unsupported``。"""

    if not path.exists():
        raise AudioError("audio_file_missing", str(path))

    probed = _probe_with_ffprobe(path) if path.suffix.lower() != ".wav" else None
    if probed is None:
        if path.suffix.lower() != ".wav":
            raise AudioError("audio_probe_unsupported", f"{path.name}（{path.suffix or '无扩展名'}）")
        try:
            with wave.open(str(path), "rb") as handle:
                frames = handle.getnframes()
                rate = handle.getframerate()
                channels = handle.getnchannels()
        except (wave.Error, OSError, EOFError) as exc:
            raise AudioError("audio_probe_failed", f"{path.name}：{exc}") from exc
        if rate <= 0:
            raise AudioError("audio_probe_failed", f"{path.name}：采样率非法")
        duration = frames / float(rate)
    else:
        duration, rate, channels = probed

    needs = rate != TARGET_SAMPLE_RATE or channels != TARGET_CHANNELS
    note = (
        f"探测到 {rate} Hz / {channels} 声道：需转码为 16 kHz 单声道"
        "（ffprobe/ffmpeg 不可用时仅记录，不伪造转码文件）"
        if needs
        else "16k 原生：16 kHz 单声道，无需转码"
    )
    return AudioProbe(
        path=str(path),
        duration_sec=duration,
        sample_rate=rate,
        channels=channels,
        sha256=sha256_of_file(path),
        needs_normalization=needs,
        note=note,
    )


def normalize_audio(probe: AudioProbe, target_path: Path) -> Path:
    """需要时转码为 16 kHz 单声道；无 ffmpeg 时报明确错误码，不伪造产物。"""

    if not probe.needs_normalization:
        return Path(probe.path)
    executable = shutil.which("ffmpeg")
    if not executable:
        raise AudioError("audio_transcode_unavailable", probe.path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [
            executable, "-hide_banner", "-loglevel", "error", "-y",
            "-i", probe.path, "-ac", str(TARGET_CHANNELS),
            "-ar", str(TARGET_SAMPLE_RATE), str(target_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    if completed.returncode != 0 or not target_path.exists():
        raise AudioError("audio_transcode_failed", completed.stderr.strip() or probe.path)
    return target_path


@dataclass
class TimelineEntry:
    """拼到统一时间轴上的一条轨片段。"""

    track_index: int
    track_id: str
    path: str
    sha256: str
    start_ms: int
    end_ms: int
    duration_ms: int
    offset_ms: int
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_index": self.track_index,
            "track_id": self.track_id,
            "path": self.path,
            "sha256": self.sha256,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "duration_ms": self.duration_ms,
            "offset_ms": self.offset_ms,
            "note": self.note,
        }


@dataclass
class TimelineResult:
    entries: list[TimelineEntry]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"entries": [entry.to_dict() for entry in self.entries], "warnings": list(self.warnings)}


def build_timeline(tracks: Sequence[Track]) -> TimelineResult:
    """按 ``offset_sec`` 把各轨平移到统一时间轴，重叠段按轨序号稳定排序。"""

    warnings: list[str] = []
    if not tracks:
        warnings.append("[audio_timeline_empty] 无音轨可拼接")
        return TimelineResult(entries=[], warnings=warnings)

    entries: list[TimelineEntry] = []
    for index, track in enumerate(tracks):
        offset = getattr(track, "offset_sec", None)
        if offset is None:
            warnings.append(f"[audio_offset_missing] {track.filename}：按 0.0 秒处理")
            offset = 0.0
        offset_ms = int(round(float(offset) * 1000))
        duration_sec = getattr(track, "duration_sec", None) or 0.0
        duration_ms = int(round(float(duration_sec) * 1000))
        fingerprint = getattr(track, "sha256", None) or ""
        if not fingerprint and Path(track.path).exists():
            fingerprint = sha256_of_file(Path(track.path))
        entries.append(
            TimelineEntry(
                track_index=index,
                track_id=track.filename or track.record_id,
                path=track.path,
                sha256=fingerprint,
                start_ms=offset_ms,
                end_ms=offset_ms + duration_ms,
                duration_ms=duration_ms,
                offset_ms=offset_ms,
                note=getattr(track, "note", "") or "",
            )
        )

    entries.sort(key=lambda entry: (entry.start_ms, entry.track_index))
    return TimelineResult(entries=entries, warnings=warnings)
