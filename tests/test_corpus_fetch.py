"""M13 / 任务 17：公开会议语料取数脚本三路径测试。

全部用 monkeypatch 与 tmp_path 模拟，不真下载、不写真实 tests/corpus 与
tests/stress。三条路径：已落盘语料返回 ok、缺文件返回缺项清单、离线返回降级标记。
"""

from __future__ import annotations

import importlib.util
import struct
import sys
import urllib.error
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = PROJECT_ROOT / "scripts" / "fetch_meeting_corpus.py"

_spec = importlib.util.spec_from_file_location("fetch_meeting_corpus", SCRIPT_PATH)
assert _spec is not None and _spec.loader is not None
fetch = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fetch
_spec.loader.exec_module(fetch)


def _write_wav(path: Path, seconds: float = 1.0, rate: int = 8000) -> None:
    """写一段极短 WAV，仅用于时长计数测试。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(struct.pack("<h", 0) * int(seconds * rate))


def test_verify_existing_corpus_returns_ok(tmp_path: Path) -> None:
    """已落盘语料达到约定规模时返回 ok，缺项清单为空。"""
    corpus = tmp_path / "corpus"
    per_meeting = fetch.MIN_UTTERANCES // fetch.MIN_MEETINGS
    for index in range(fetch.MIN_MEETINGS):
        meeting = corpus / fetch.MEETINGS_DIRNAME / f"MEET-{index:02d}"
        meeting.mkdir(parents=True)
        _write_wav(meeting / "audio.wav")
        (meeting / "transcript.txt").write_text(
            "\n".join(f"SPK1 第{line_no}句人工转写" for line_no in range(per_meeting)) + "\n",
            encoding="utf-8",
        )
    result = fetch.verify_corpus(corpus)
    assert result.ok is True
    assert result.missing == ()
    assert result.meeting_count >= fetch.MIN_MEETINGS
    assert result.utterance_count >= fetch.MIN_UTTERANCES


def test_verify_missing_files_returns_missing_list(tmp_path: Path) -> None:
    """语料缺失时逐条报出会议数 / 转写行数 / 音频时长三项。"""
    result = fetch.verify_corpus(tmp_path / "empty-corpus")
    assert result.ok is False
    assert len(result.missing) == 3
    assert any("会议数" in item for item in result.missing)
    assert any("转写行数" in item for item in result.missing)
    assert any("音频" in item for item in result.missing)


def test_offline_simulation_returns_degraded_marker(
    tmp_path: Path, monkeypatch
) -> None:
    """离线模拟：monkeypatch 掉网络读取，退出码 0 且 MANIFEST 标 degraded=true。"""

    def _offline(url: str, timeout: float | None = None) -> bytes:
        raise urllib.error.URLError("offline for test")

    monkeypatch.setattr(fetch, "_http_get", _offline)
    monkeypatch.setattr(fetch, "SYNTH_MEETINGS", 2)
    monkeypatch.setattr(fetch, "SYNTH_LINES_PER_MEETING", 3)

    corpus = tmp_path / "corpus"
    stress = tmp_path / "stress"
    code = fetch.main(corpus_dir=corpus, stress_dir=stress)

    manifest = (corpus / fetch.MANIFEST_NAME).read_text(encoding="utf-8")
    assert code == fetch.EXIT_DEGRADED_OK
    assert "degraded=true" in manifest
    assert fetch.SOURCE_URL in manifest
    assert fetch.LICENSE in manifest
    assert len(list((stress / "synthetic").glob("MEET-*.txt"))) == 2


def test_discover_download_urls_only_public_archives() -> None:
    """落地页只筛公开压缩包链接，忽略首页与文档链接。"""
    html = (
        '<a href="/119/">Home</a> '
        '<a href="https://www.openslr.org/resources/119/AliMeeting.zip">zip</a> '
        '<a href="resources/119/sample.tar.gz">tar</a> '
        '<a href="/resources/119/README">readme</a>'
    )
    assert fetch.discover_download_urls(html) == [
        "https://www.openslr.org/resources/119/AliMeeting.zip",
        "https://www.openslr.org/119/resources/119/sample.tar.gz",
    ]
