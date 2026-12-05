"""pytest 公共夹具：把项目根放进 sys.path，并起一个本地协议替身。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

# 沙箱环境下默认 TMPDIR（/private/var/folders）建目录会被拦截；给每次 pytest
# 进程一个 /tmp 下的独立临时根，避免 tmp_path 夹具报 FileExistsError。
_TMP_BASE = Path("/tmp/mms-pytest-runs")
_TMP_BASE.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = tempfile.mkdtemp(prefix="run-", dir=str(_TMP_BASE))

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests.fakes.stack import Handler  # noqa: E402

SAMPLES_INBOX = PROJECT_ROOT / "tests" / "samples" / "inbox"


@pytest.fixture(scope="session")
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture(scope="session")
def local_endpoint():
    """启动本地协议替身，返回 ``base_url``。"""

    Handler.fail_llm = False
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
