"""协议级替身：本地 OpenAI 兼容端点，只在测试数据层出现。

本文件**不是**产品的一部分。产品代码永远按真实协议发请求；这里提供一个
说同一种话的服务端，让整条链路在没有院内端点时也能被端到端验证：

* ``POST /v1/audio/transcriptions`` —— multipart 上传音频，按文件名回夹具里的 verbose_json；
* ``POST /v1/chat/completions`` —— 回夹具里的结构化响应。

启动：``python tests/fakes/stack.py --port 8765``
之后：

    export ASR_BASE_URL=http://127.0.0.1:8765
    export LLM_BASE_URL=http://127.0.0.1:8765
    export ASR_API_KEY=local-fixture
    export LLM_API_KEY=local-fixture

``--fail-llm`` 让模型端点返回 503，用于验证「模型不可达 → 降级」路径。
"""

from __future__ import annotations

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "samples" / "fixtures"

DISPOSITION_RE = re.compile(rb'name="file"; filename="([^"]+)"')


def load_transcripts() -> dict:
    return json.loads((FIXTURES / "transcripts.json").read_text(encoding="utf-8"))


def load_model_response() -> dict:
    return json.loads((FIXTURES / "model_response.json").read_text(encoding="utf-8"))


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalProtocolDouble/1.0"
    fail_llm = False

    def log_message(self, fmt: str, *args) -> None:  # 静音：避免污染测试输出
        return

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/v1/models":
            self._send_json(200, {"object": "list", "data": [{"id": "meeting-items"}]})
            return
        if self.path.rstrip("/") == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._send_json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)

        if self.path.rstrip("/").endswith("/audio/transcriptions"):
            self._handle_transcription(body)
            return
        if self.path.rstrip("/").endswith("/chat/completions"):
            self._handle_chat()
            return
        self._send_json(404, {"error": {"message": "not found"}})

    def _handle_transcription(self, body: bytes) -> None:
        match = DISPOSITION_RE.search(body)
        filename = match.group(1).decode("utf-8") if match else ""
        transcripts = load_transcripts()
        if filename not in transcripts:
            self._send_json(
                400,
                {"error": {"message": f"no fixture for {filename}", "type": "invalid_request_error"}},
            )
            return
        self._send_json(200, transcripts[filename])

    def _handle_chat(self) -> None:
        if self.fail_llm:
            self._send_json(503, {"error": {"message": "model not ready"}})
            return
        self._send_json(200, load_model_response())


def serve(port: int, fail_llm: bool = False) -> None:
    Handler.fail_llm = fail_llm
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    mode = "（模型端点返回 503）" if fail_llm else ""
    print(f"本地协议替身已启动： http://127.0.0.1:{port}{mode}")
    print("  POST /v1/audio/transcriptions   POST /v1/chat/completions")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="本地 OpenAI 兼容协议替身（仅测试用）")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--fail-llm", action="store_true", help="让模型端点返回 503")
    args = parser.parse_args()
    serve(args.port, fail_llm=args.fail_llm)


if __name__ == "__main__":
    main()
