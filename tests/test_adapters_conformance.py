"""任务 23：只读 SQL 视图 + 三形态一致性 conformance。

同一份样例（同批音频 + 同份名册 + 同一转写响应 + 同一视图结果）经
文件投递、正式接口、只读视图三条路解析成同一个内部 ``Item``，逐字段相等；
三种形态各有一条失败路径断言。读取真实数据库只用 sqlite3 标准库，
协议替身只在 tests/ 内，AI 层不连真实网络。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import wave
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from minutes_supervision.asr.client import AsrError, item_from_response, transcribe_track
from minutes_supervision.asr.client import parse_response as asr_parse_response
from minutes_supervision.config import AsrConfig
from minutes_supervision.ingest.scanner import IngestError, build_meeting, load_delivered_items, scan_inbox
from minutes_supervision.ledger.query import LedgerQueryError, item_from_mapping, query_prior_items

BATCH_ID = "2026-W45-院务会"

# 三形态共用的同一条事项样例
CANONICAL: dict[str, Any] = {
    "item_no": "I-001",
    "item_text": "补齐全院急诊设备巡检记录",
    "owner_role": "设备科",
    "owner_role_candidate": "设备科",
    "due_date": "2026-11-20",
    "due_date_raw": "下周五之前",
    "evidence_text": "设备科这边，下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。",
    "evidence_start_ms": 13800,
    "evidence_end_ms": 19600,
    "speaker_label": "SPK3",
    "basis_clause_ids": ["core18-05-03"],
    "basis_note": "经验推断·制度关联提示，需人工确认",
    "status": "pending_confirm",
    "confirmed": False,
    "needs_review": False,
    "issues": [],
    "confidence": 0.93,
    "topic": "设备巡检",
}

# 文件投递表头（中文别名）与视图列名（另一种别名写法）
DELIVERY_HEADERS = [
    "事项编号", "事项内容", "责任岗位", "岗位候选", "期限", "期限原文", "依据原话",
    "证据起点ms", "证据终点ms", "说话人", "依据条款", "依据说明", "状态",
    "已确认", "需复核", "问题清单", "置信度", "议题",
]


def _cell(field: str) -> str:
    value = CANONICAL[field]
    if isinstance(value, list):
        return ";".join(value)
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def _write_wav(path: Path, seconds: float = 2.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * seconds))
    return path


@pytest.fixture()
def sample(tmp_path: Path) -> dict[str, Path]:
    """同一份样例：批次目录 + 名册 + 事项表 + ASR 响应 + 视图结果。"""

    inbox = tmp_path / "inbox"
    main = inbox / BATCH_ID / "REC-001"
    main.mkdir(parents=True)
    (main / "meta.yaml").write_text(
        "meeting_id: YW-2026-044\nmeeting_date: 2026-11-12\ndept_code: YW\n"
        "offset_sec: 0\noffsets:\n  第一会议室 主录: 0\n  旁听席 补录: 2.5\n",
        encoding="utf-8",
    )
    _write_wav(main / "第一会议室 主录.wav", 4.0)
    side = inbox / BATCH_ID / "REC-002"
    side.mkdir(parents=True)
    _write_wav(side / "旁听席 补录.wav", 3.0)
    (side / "参会岗位表.csv").write_text(
        "岗位,参会人,设备位,科室\n设备科,邵彧,补录,设备科\n", encoding="utf-8"
    )

    delivery = tmp_path / "上期督办事项.tsv"
    delivery.write_text(
        "\t".join(DELIVERY_HEADERS) + "\n"
        + "\t".join(_cell(field) for field in [
            "item_no", "item_text", "owner_role", "owner_role_candidate", "due_date",
            "due_date_raw", "evidence_text", "evidence_start_ms", "evidence_end_ms",
            "speaker_label", "basis_clause_ids", "basis_note", "status", "confirmed",
            "needs_review", "issues", "confidence", "topic",
        ]) + "\n",
        encoding="utf-8",
    )

    asr_payload = dict(CANONICAL)
    asr_payload["segments"] = [
        {
            "id": 0,
            "start": 13.8,
            "end": 19.6,
            "text": CANONICAL["evidence_text"],
            "speaker": CANONICAL["speaker_label"],
        }
    ]
    response_path = tmp_path / "asr_response.json"
    response_path.write_text(json.dumps(asr_payload, ensure_ascii=False), encoding="utf-8")

    db_path = tmp_path / "supervision.db"
    connection = sqlite3.connect(db_path)
    table_columns = ", ".join(f'"{name}" TEXT' for name in DELIVERY_HEADERS)
    connection.execute(f"CREATE TABLE prior_items ({table_columns})")
    placeholders = ", ".join("?" for _ in DELIVERY_HEADERS)
    connection.execute(
        f"INSERT INTO prior_items VALUES ({placeholders})",
        [_cell(field) for field in [
            "item_no", "item_text", "owner_role", "owner_role_candidate", "due_date",
            "due_date_raw", "evidence_text", "evidence_start_ms", "evidence_end_ms",
            "speaker_label", "basis_clause_ids", "basis_note", "status", "confirmed",
            "needs_review", "issues", "confidence", "topic",
        ]],
    )
    selected = ", ".join(f'"{name}"' for name in DELIVERY_HEADERS)
    connection.execute(f"CREATE VIEW supervision_item_view AS SELECT {selected} FROM prior_items")
    connection.commit()
    connection.close()

    return {
        "inbox": inbox, "delivery": delivery, "response": response_path, "db": db_path,
    }


def test_three_adapters_produce_identical_item(sample: dict[str, Path], monkeypatch) -> None:
    """文件投递 / 正式接口 / 只读视图三条路逐字段相等。"""

    batches = scan_inbox(sample["inbox"])
    meeting = build_meeting(BATCH_ID, batches[BATCH_ID])
    assert (meeting.meeting_id, meeting.meeting_date, meeting.dept_code) == (
        "YW-2026-044", "2026-11-12", "YW"
    )
    assert len(meeting.tracks) == 2
    assert {entry.role for entry in meeting.roster} == {"设备科"}

    delivered = load_delivered_items(sample["delivery"])
    assert len(delivered) == 1

    payload = json.loads(sample["response"].read_text(encoding="utf-8"))
    segments = asr_parse_response(payload)
    assert segments[0].speaker == CANONICAL["speaker_label"]
    from_asr = item_from_response(payload)

    monkeypatch.setenv("SUPERVISION_DB_DSN", f"sqlite:///{sample['db']}")
    from_view = query_prior_items()

    assert asdict(delivered[0]) == asdict(from_asr)
    assert asdict(from_asr) == asdict(from_view[0])
    assert asdict(from_view[0]) == asdict(item_from_mapping(CANONICAL))


class ConflictHandler(BaseHTTPRequestHandler):
    """正式接口的 409 替身，只在 tests/ 内。"""

    status = 409

    def log_message(self, fmt: str, *args) -> None:  # 静音
        return

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":{"message":"conflict"}}')


@pytest.fixture()
def conflict_endpoint():
    server = ThreadingHTTPServer(("127.0.0.1", 0), ConflictHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_failure_paths_for_each_adapter(sample: dict[str, Path], conflict_endpoint: str, tmp_path: Path) -> None:
    """三形态各一条失败路径：文件缺列 / 接口 409 / 视图列改名与无权限。"""

    # ① 文件投递缺列：可用列名清单可核对
    broken = tmp_path / "缺列.tsv"
    broken.write_text("事项编号\t状态\nI-001\tpending_confirm\n", encoding="utf-8")
    with pytest.raises(IngestError) as file_exc:
        load_delivered_items(broken)
    assert file_exc.value.code == "ingest_missing_column"
    assert "事项编号" in str(file_exc.value) and "事项内容" not in str(file_exc.value)

    # ② 正式接口 409：不重试、不把冲突当成功
    wav = _write_wav(tmp_path / "a.wav")
    config = AsrConfig(base_url=conflict_endpoint, api_key="k", model="sensevoice", timeout=5.0)
    with pytest.raises(AsrError) as asr_exc:
        transcribe_track(config, wav, sleep=lambda _: None)
    assert asr_exc.value.code == "asr_conflict"

    # ③ 视图列改名：报错列出可用列名
    connection = sqlite3.connect(sample["db"])
    connection.execute(
        "CREATE VIEW renamed_view AS SELECT 事项编号, 事项内容 AS 说明, 状态 FROM prior_items"
    )
    connection.commit()
    with pytest.raises(LedgerQueryError) as view_exc:
        query_prior_items(connection=connection, view_name="renamed_view")
    assert view_exc.value.code == "ledger_columns_mismatch"
    assert "说明" in str(view_exc.value) and "可用列名" in str(view_exc.value)

    # ③ 只读账号无权限：明确报错，不静默返回空集
    def deny_read(action, arg1, arg2, dbname, trigger):
        if action == sqlite3.SQLITE_READ and arg1 == "supervision_item_view":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    connection.set_authorizer(deny_read)
    with pytest.raises(LedgerQueryError) as denied:
        query_prior_items(connection=connection)
    assert denied.value.code == "ledger_permission_denied"
    connection.close()
