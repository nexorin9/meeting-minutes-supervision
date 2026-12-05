"""任务 22：ASR 客户端六条协议路径断言（正常 / 缺 segments / 缺 speaker / 401 / 超时 / 5xx）。

协议替身只在 tests/ 内：``local_endpoint`` 来自 conftest，错误路径用本文件自建
``http.server``，产品代码始终按真实 OpenAI 兼容协议发请求。
"""

from __future__ import annotations

import json
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from minutes_supervision.asr.client import (
    AsrError,
    speaker_mapping_allowed,
    transcribe_track,
)
from minutes_supervision.asr.retry import RetryPolicy, retry_asr
from minutes_supervision.config import AsrConfig


def _write_wav(path: Path) -> Path:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 1600)
    return path


class ScenarioHandler(BaseHTTPRequestHandler):
    """可切换场景的本地 ASR 替身，只在本测试文件里出现。"""

    scenario = "normal"
    calls = 0

    def log_message(self, fmt: str, *args) -> None:  # 静音
        return

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self) -> None:
        type(self).calls += 1
        scenario = type(self).scenario
        if scenario == "timeout":
            time.sleep(0.15)
        if scenario == "401":
            self._send(401, {"error": {"message": "bad key"}})
            return
        if scenario == "503":
            self._send(503, {"error": {"message": "model not ready"}})
            return
        if scenario == "missing_segments":
            self._send(200, {"text": "无分段"})
            return
        if scenario == "missing_speaker":
            self._send(
                200,
                {
                    "text": "测试",
                    "segments": [{"id": 0, "start": 0.0, "end": 1.0, "text": "测试"}],
                },
            )
            return
        self._send(
            200,
            {
                "text": "测试",
                "segments": [
                    {"id": 0, "start": 0.0, "end": 1.2, "text": "测试", "speaker": "SPK1"}
                ],
            },
        )


@pytest.fixture()
def scenario_endpoint():
    ScenarioHandler.scenario = "normal"
    ScenarioHandler.calls = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScenarioHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _config(base_url: str, timeout: float = 5.0) -> AsrConfig:
    return AsrConfig(base_url=base_url, api_key="fixture-key", model="sensevoice", timeout=timeout)


def test_normal_verbose_json_via_conftest_endpoint(local_endpoint, tmp_path: Path) -> None:
    """正常路径：conftest 的协议替身返回带 speaker 的 verbose_json。"""

    path = _write_wav(tmp_path / "第一会议室 主录.wav")
    config = _config(local_endpoint)
    segments = transcribe_track(config, path, track_label=path.name)
    assert segments and all(segment.speaker for segment in segments)
    assert (segments[0].start_ms, segments[0].end_ms) == (0, 4600)


def test_missing_segments_is_rejected(scenario_endpoint: str, tmp_path: Path) -> None:
    """缺 segments：asr_missing_segments，不重试、不造空分段。"""

    ScenarioHandler.scenario = "missing_segments"
    path = _write_wav(tmp_path / "a.wav")
    with pytest.raises(AsrError) as excinfo:
        transcribe_track(_config(scenario_endpoint), path, sleep=lambda _: None)
    assert excinfo.value.code == "asr_missing_segments"
    assert ScenarioHandler.calls == 1


def test_missing_speaker_is_hard_gate(scenario_endpoint: str, tmp_path: Path) -> None:
    """缺 speaker：标 degraded 并拒绝岗位映射，绝不伪造 SPK 编号。"""

    ScenarioHandler.scenario = "missing_speaker"
    path = _write_wav(tmp_path / "a.wav")
    with pytest.raises(AsrError) as excinfo:
        transcribe_track(_config(scenario_endpoint), path, sleep=lambda _: None)
    assert excinfo.value.code == "asr_missing_speaker"
    assert excinfo.value.degraded is True
    assert speaker_mapping_allowed({"segments": [{"text": "测试"}]}) is False


def test_401_is_not_retried(scenario_endpoint: str, tmp_path: Path) -> None:
    """401：直接失败，一次请求即止。"""

    ScenarioHandler.scenario = "401"
    path = _write_wav(tmp_path / "a.wav")
    with pytest.raises(AsrError) as excinfo:
        transcribe_track(_config(scenario_endpoint), path, sleep=lambda _: None)
    assert excinfo.value.code == "asr_unauthorized"
    assert ScenarioHandler.calls == 1


def test_timeout_retries_up_to_three_times(scenario_endpoint: str, tmp_path: Path) -> None:
    """超时：指数退避重试，最多 3 次。"""

    ScenarioHandler.scenario = "timeout"
    path = _write_wav(tmp_path / "a.wav")
    with pytest.raises(AsrError) as excinfo:
        transcribe_track(
            _config(scenario_endpoint, timeout=0.03), path, sleep=lambda _: None
        )
    assert excinfo.value.code == "asr_timeout"
    assert ScenarioHandler.calls == 3

    delays: list[float] = []
    attempts = {"count": 0}

    def flaky() -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise AsrError("asr_timeout")
        return "ok"

    assert retry_asr(flaky, policy=RetryPolicy(base_delay=0.1), sleep=delays.append) == "ok"
    assert delays == [0.1, 0.2]


def test_5xx_retries_and_then_fails(scenario_endpoint: str, tmp_path: Path) -> None:
    """503（模型未就绪）：5xx 退避 3 次后明确失败。"""

    ScenarioHandler.scenario = "503"
    path = _write_wav(tmp_path / "a.wav")
    with pytest.raises(AsrError) as excinfo:
        transcribe_track(_config(scenario_endpoint), path, sleep=lambda _: None)
    assert excinfo.value.code == "asr_model_not_ready"
    assert ScenarioHandler.calls == 3
