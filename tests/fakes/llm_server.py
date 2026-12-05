"""OpenAI-compatible 协议替身：本地起服务，按开关返回正常 / 失败响应。

**只在 tests/ 出现**，产品代码永远按真实协议发请求。每个用例拿一个独立实例，
用 ``state.calls`` 核对重试次数，用 ``state.requests`` 核对修复指令是否回传。

用法::

    with llm_server(MODE_SERVER_ERROR) as (base_url, state):
        ...
        assert state.calls == 3
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

FIXTURES = Path(__file__).resolve().parents[1] / "samples" / "fixtures"

MODE_OK = "ok"
MODE_TIMEOUT = "timeout"
MODE_RATE_LIMITED = "rate_limited"
MODE_UNAUTHORIZED = "unauthorized"
MODE_SERVER_ERROR = "server_error"
MODE_UNPARSEABLE = "unparseable"
MODE_SCHEMA_INVALID = "schema_invalid"
MODE_REPAIR_THEN_OK = "repair_then_ok"
MODE_CUSTOM = "custom"


def ok_payload() -> dict[str, Any]:
    """合法结构化响应（直接复用竖切夹具，保证与业务层同形状）。"""

    return json.loads((FIXTURES / "model_response.json").read_text(encoding="utf-8"))


def invalid_payload() -> dict[str, Any]:
    """缺字段的结构化响应：第一次校验必失败。"""

    fixture = ok_payload()
    content = json.loads(fixture["choices"][0]["message"]["content"])
    content["items"][0].pop("owner_role_candidate", None)
    fixture["choices"][0]["message"]["content"] = json.dumps(content, ensure_ascii=False)
    return fixture


@dataclass
class FakeState:
    """替身开关与可观测状态。"""

    mode: str = MODE_OK
    calls: int = 0
    requests: list[dict[str, Any]] = field(default_factory=list)
    payload: dict[str, Any] | None = None
    timeout_sec: float = 1.0


def _content_response(content: Any) -> dict[str, Any]:
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "model": "meeting-items",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
    }


def _make_handler(state: FakeState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "FakeLlmServer/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length)
            try:
                request = json.loads(raw or b"{}")
            except ValueError:
                request = {}
            state.calls += 1
            state.requests.append(request)

            if self.path.rstrip("/") != "/v1/chat/completions":
                self._send(404, {"error": {"message": "not found"}})
                return

            mode = state.mode
            if mode == MODE_REPAIR_THEN_OK and state.calls > 1:
                mode = MODE_OK

            if mode == MODE_TIMEOUT:
                time.sleep(state.timeout_sec)
                self._send(200, ok_payload())
            elif mode == MODE_RATE_LIMITED:
                self._send(429, {"error": {"message": "rate limited"}})
            elif mode == MODE_UNAUTHORIZED:
                self._send(401, {"error": {"message": "bad credentials"}})
            elif mode == MODE_SERVER_ERROR:
                self._send(503, {"error": {"message": "model not ready"}})
            elif mode == MODE_UNPARSEABLE:
                self._send(200, _content_response("not-json{{{"))
            elif mode == MODE_SCHEMA_INVALID:
                self._send(200, invalid_payload())
            elif mode == MODE_REPAIR_THEN_OK:
                self._send(200, invalid_payload())
            elif mode == MODE_CUSTOM:
                content = json.dumps(state.payload or {}, ensure_ascii=False)
                self._send(200, _content_response(content))
            else:
                self._send(200, ok_payload())

    return Handler


@contextmanager
def llm_server(
    mode: str = MODE_OK,
    *,
    payload: dict[str, Any] | None = None,
    timeout_sec: float = 1.0,
) -> Iterator[tuple[str, FakeState]]:
    """起一个独立替身实例，yield ``(base_url, state)``，退出时关闭。"""

    state = FakeState(mode=mode, payload=payload, timeout_sec=timeout_sec)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
