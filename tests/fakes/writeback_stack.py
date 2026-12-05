"""写回协议替身：本地 ``/api/v1/supervision/items`` 端点，只在 tests/ 出现。

产品代码始终按真实协议发请求；本替身说同一种话，让请求头 / 请求体逐字段
断言与 409 / 422 / 403 / 404 错误路径在没有院内端点时也能端到端验证。
``writeback_stub`` 是上下文管理器，返回 ``(base_url, Handler)``，测试可通过
``Handler.requests`` 核对实际发出的每一笔请求。
"""

from __future__ import annotations

import json
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Iterator


class WritebackHandler(BaseHTTPRequestHandler):
    """可切换场景的本地督办写回替身。"""

    scenario = "normal"
    item_responses: dict[str, tuple[int, dict[str, Any]]] = {}
    requests: list[dict[str, Any]] = []

    def log_message(self, fmt: str, *args) -> None:  # 静音：避免污染测试输出
        return

    def _send(self, status: int, payload: dict[str, Any] | None = None, raw: str | None = None) -> None:
        body = raw.encode("utf-8") if raw is not None else json.dumps(
            payload or {}, ensure_ascii=False
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            value = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _record(self, method: str, payload: dict[str, Any]) -> None:
        type(self).requests.append(
            {
                "method": method,
                "path": self.path,
                "headers": {key.lower(): value for key, value in self.headers.items()},
                "body": payload,
            }
        )

    def do_POST(self) -> None:
        payload = self._read_body()
        self._record("POST", payload)
        item_no = str(payload.get("item_no") or "")

        custom = type(self).item_responses.get(item_no)
        if custom is not None:
            self._send(*custom)
            return

        scenario = type(self).scenario
        if scenario == "missing_receipt":
            self._send(200, {"item_id": f"ID-{item_no}"})
            return
        if scenario == "bad_json":
            self._send(200, raw="not-json")
            return
        if scenario == "409":
            self._send(409, {"receipt_no": "RC-EXIST", "item_id": "ID-EXIST"})
            return
        if scenario == "422":
            self._send(
                422,
                {
                    "errors": [
                        {"field": "due_date", "message": "期限格式不可解析"},
                        {"field": "owner_role", "message": "岗位不在参会岗位表"},
                    ]
                },
            )
            return
        if scenario == "403":
            self._send(403, {"error": {"message": "forbidden"}})
            return
        self._send(200, {"receipt_no": f"RC-{item_no}", "item_id": f"ID-{item_no}"})

    def do_PATCH(self) -> None:
        payload = self._read_body()
        self._record("PATCH", payload)
        item_id = self.path.rstrip("/").rsplit("/", 1)[-1]
        scenario = type(self).scenario
        if scenario == "revoke_404":
            self._send(404, {"error": {"message": "item not found"}})
            return
        if scenario == "revoke_409":
            self._send(409, {"receipt_no": "RC-EXIST", "item_id": item_id})
            return
        self._send(
            200,
            {"receipt_no": f"RC-{item_id}", "item_id": item_id, "status": "revoked"},
        )


@contextmanager
def writeback_stub(
    scenario: str = "normal",
    item_responses: dict[str, tuple[int, dict[str, Any]]] | None = None,
) -> Iterator[tuple[str, type[WritebackHandler]]]:
    """启动本地替身，yield ``(base_url, Handler)``；退出时关闭 server。"""

    WritebackHandler.scenario = scenario
    WritebackHandler.item_responses = dict(item_responses or {})
    WritebackHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), WritebackHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}", WritebackHandler
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
