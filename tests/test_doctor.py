"""任务 55：doctor 端点能力前置检查的四种情形。

服务端替身只在 tests/ 里出现：自建 http.server，支持模型清单、试转写与
督办写回探活，用 ``with_speaker`` 开关模拟「响应缺 speaker 字段」。
"""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from minutes_supervision.doctor import print_report, run_doctor


class DoctorHandler(BaseHTTPRequestHandler):
    """测试专用端点替身：行为可由类属性切换。"""

    with_speaker = True

    def log_message(self, fmt: str, *args) -> None:  # 静音
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.rstrip("/")
        if path == "/v1/models":
            self._send_json(200, {"object": "list", "data": [{"id": "meeting-items"}]})
            return
        if path.endswith("/api/v1/supervision/items"):
            self._send_json(200, {"items": []})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path.rstrip("/").endswith("/audio/transcriptions"):
            segment = {"start": 0, "end": 1, "text": "试转写样本"}
            if DoctorHandler.with_speaker:
                segment["speaker"] = "SPK1"
            self._send_json(200, {"task": "transcribe", "segments": [segment]})
            return
        self._send_json(404, {"error": "not found"})


@pytest.fixture()
def doctor_endpoint():
    """启动替身并返回 base_url；每个用例结束自动关闭。"""

    DoctorHandler.with_speaker = True
    server = ThreadingHTTPServer(("127.0.0.1", 0), DoctorHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _point_env_to(monkeypatch: pytest.MonkeyPatch, base_url: str) -> None:
    monkeypatch.setenv("ASR_BASE_URL", base_url)
    monkeypatch.setenv("LLM_BASE_URL", base_url)
    monkeypatch.setenv("SUPERVISION_BASE_URL", base_url)
    monkeypatch.setenv("ASR_API_KEY", "local-fixture")
    monkeypatch.setenv("LLM_API_KEY", "local-fixture")
    monkeypatch.setenv("SUPERVISION_TOKEN", "local-fixture")


def test_doctor_all_ok(monkeypatch: pytest.MonkeyPatch, doctor_endpoint: str) -> None:
    """全 ok：五个检查项均通过，退出码 0。"""

    _point_env_to(monkeypatch, doctor_endpoint)
    report = run_doctor()

    assert len(report.checks) == 5
    assert report.ok is True
    assert report.exit_code == 0
    assert all(check.level == "ok" for check in report.checks)


def test_doctor_endpoint_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    """端点全挂：三条 fail，退出码 3，其余检查仍逐条跑完。"""

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{probe.getsockname()[1]}"

    _point_env_to(monkeypatch, closed)
    report = run_doctor()

    assert report.exit_code == 3
    assert len(report.checks) == 5, "一个来源挂掉不应终止其余检查"
    for name in ("asr_models", "asr_speaker", "llm_models", "supervision_items"):
        assert report.by_name(name) is not None
        assert report.by_name(name).level == "fail"  # type: ignore[union-attr]


def test_doctor_missing_credentials_only_names(
    monkeypatch: pytest.MonkeyPatch, doctor_endpoint: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """缺凭据：只报缺失的环境变量名，绝不打印密钥值。"""

    _point_env_to(monkeypatch, doctor_endpoint)
    for name in ("ASR_API_KEY", "LLM_API_KEY", "SUPERVISION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    # 端点未缺失，所以没有 fail；凭据缺失只记 warn。
    report = run_doctor()
    assert report.exit_code == 0
    credential = report.by_name("credentials")
    assert credential is not None and credential.level == "warn"
    for name in ("ASR_API_KEY", "LLM_API_KEY", "SUPERVISION_TOKEN"):
        assert name in credential.message

    print_report(report)
    captured = capsys.readouterr()
    assert "local-fixture" not in captured.out
    assert "缺环境变量" in captured.out


def test_doctor_response_missing_speaker(
    monkeypatch: pytest.MonkeyPatch, doctor_endpoint: str
) -> None:
    """试转写响应缺 speaker：记 warn，其余检查照常执行。"""

    _point_env_to(monkeypatch, doctor_endpoint)
    DoctorHandler.with_speaker = False
    report = run_doctor()

    speaker = report.by_name("asr_speaker")
    assert speaker is not None and speaker.level == "warn"
    assert "speaker" in speaker.message
    assert report.by_name("asr_models").level == "ok"  # type: ignore[union-attr]
    assert report.exit_code == 0
