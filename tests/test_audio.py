"""任务 21：音频探测、转码兜底与多轨偏移拼接的五条断言。"""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from minutes_supervision.ingest.audio import (
    AudioError,
    build_timeline,
    normalize_audio,
    probe_audio,
)
from minutes_supervision.models import Track


def _write_wav(path: Path, *, rate: int = 16000, channels: int = 1, seconds: float = 2.0) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds * channels))
    return path


def test_native_16k_mono_probe(tmp_path: Path) -> None:
    """16k 原生：时长 / 采样率 / 声道 / 指纹齐备且无需转码。"""

    path = _write_wav(tmp_path / "主录.wav")
    probe = probe_audio(path)
    assert probe.sample_rate == 16000
    assert probe.channels == 1
    assert probe.duration_sec == pytest.approx(2.0)
    assert len(probe.sha256) == 64
    assert probe.needs_normalization is False
    assert "16k 原生" in probe.note
    assert normalize_audio(probe, tmp_path / "不应生成.wav") == path
    assert not (tmp_path / "不应生成.wav").exists()


def test_non_16k_requires_transcode_and_reports_error(tmp_path: Path) -> None:
    """非 16k / 非单声道：明确标注需转码；无 ffmpeg 时报 audio_transcode_unavailable。"""

    path = _write_wav(tmp_path / "手机录音.wav", rate=8000, channels=2)
    probe = probe_audio(path)
    assert (probe.sample_rate, probe.channels) == (8000, 2)
    assert probe.needs_normalization is True
    assert "16 kHz 单声道" in probe.note

    with pytest.raises(AudioError) as excinfo:
        normalize_audio(probe, tmp_path / "归一化.wav")
    assert excinfo.value.code == "audio_transcode_unavailable"
    assert not (tmp_path / "归一化.wav").exists(), "不得伪造转码产物"


def test_corrupted_wav_reports_probe_failed(tmp_path: Path) -> None:
    """损坏音频：报 audio_probe_failed，不静默给 0 时长。"""

    path = tmp_path / "损坏.wav"
    path.write_bytes(b"this is not a wav file")
    with pytest.raises(AudioError) as excinfo:
        probe_audio(path)
    assert excinfo.value.code == "audio_probe_failed"

    m4a = tmp_path / "手机.m4a"
    m4a.write_bytes(b"not-a-real-m4a")
    with pytest.raises(AudioError) as excinfo:
        probe_audio(m4a)
    assert excinfo.value.code == "audio_probe_unsupported"


def test_missing_offset_warns_and_defaults_to_zero(tmp_path: Path) -> None:
    """缺 offset_sec：告警并用 0.0 秒兜底，不猜设备顺序。"""

    path = _write_wav(tmp_path / "补录.wav")
    track = Track(
        record_id="REC-002",
        path=str(path),
        filename=path.name,
        offset_sec=None,  # type: ignore[arg-type]
        duration_sec=2.0,
    )
    result = build_timeline([track])
    assert result.entries[0].start_ms == 0
    assert result.entries[0].end_ms == 2000
    assert any("audio_offset_missing" in warning for warning in result.warnings)


def test_two_tracks_overlap_sorted_stably_by_track_index(tmp_path: Path) -> None:
    """两轨重叠：按 offset 平移，同起点按轨序号稳定排序。"""

    first = _write_wav(tmp_path / "主录.wav", seconds=2.0)
    second = _write_wav(tmp_path / "补录.wav", seconds=2.0)
    tracks = [
        Track(record_id="REC-001", path=str(first), filename="主录.wav", offset_sec=0.0, duration_sec=2.0),
        Track(record_id="REC-002", path=str(second), filename="补录.wav", offset_sec=1.5, duration_sec=2.0),
        Track(record_id="REC-003", path=str(first), filename="同位.wav", offset_sec=0.0, duration_sec=1.0),
    ]

    result = build_timeline(tracks)
    assert [(entry.start_ms, entry.track_index) for entry in result.entries] == [
        (0, 0), (0, 2), (1500, 1)
    ]
    assert result.entries[0].end_ms == 2000
    assert result.entries[1].end_ms == 1000
    assert result.entries[2].end_ms == 3500
    assert all(len(entry.sha256) == 64 for entry in result.entries)
