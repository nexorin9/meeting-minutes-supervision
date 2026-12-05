"""任务 50：审计链三条断言——确认留痕、写回留回执号、录音只存哈希。

另覆盖按 ``model_call_id`` 回指 :class:`CallLog` 元数据的能力。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from minutes_supervision.ledger.audit import (
    AUDIT_COLUMNS,
    ItemAudit,
    audio_sha256_of,
    audits_for_item,
    audits_for_model_call,
    model_call_id_for,
    model_call_metadata,
    record_confirm,
    record_reject,
    record_writeback,
    register_audio,
)
from minutes_supervision.ledger.db import LedgerDB
from minutes_supervision.llm.audit import CallLog, clear_logs, record_call
from minutes_supervision.models import Item, Receipt


def _item() -> Item:
    return Item(item_no="I-001", item_text="补齐巡检记录", owner_role="设备科", due_date="2026-11-20")


def _call_log() -> CallLog:
    return CallLog(
        base_url="http://llm.local/v1",
        model="meeting-items",
        request_sha256="req-" + "a" * 60,
        request_bytes=128,
        response_sha256="resp-" + "b" * 60,
        response_bytes=256,
        duration_ms=321,
        retries=1,
        is_degraded=False,
        is_repair_retry=False,
    )


def test_confirm_leaves_operator_time_and_action(tmp_path: Path) -> None:
    """确认留痕：确认人、确认时间、动作类型落进事项级审计行。"""

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), meeting_id="YW-2026-044", dept_code="YW")
        record_confirm(
            db,
            _item(),
            meeting_id="YW-2026-044",
            operator="院办秘书",
            acted_at="2026-11-20T09:30:00+00:00",
        )
        rows = audits_for_item(db, "I-001")

    assert len(rows) == 1
    assert rows[0].operator == "院办秘书"
    assert rows[0].acted_at == "2026-11-20T09:30:00+00:00"
    assert rows[0].action == "confirm"
    assert rows[0].meeting_id == "YW-2026-044"


def test_writeback_leaves_receipt_and_idempotency_key(tmp_path: Path) -> None:
    """写回留痕：幂等键与回执号进审计行，驳回单独记原因。"""

    receipt = Receipt(
        item_no="I-001",
        receipt_no="RC-2026-0001",
        item_id="ITEM-9",
        idempotency_key="k-001",
        written_at="2026-11-21T10:00:00+00:00",
    )
    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), meeting_id="YW-2026-044", dept_code="YW")
        record_writeback(db, _item(), receipt, operator="系统")
        record_reject(db, _item(), operator="院办秘书", reason="期限不明确", acted_at="2026-11-20T09:00:00+00:00")
        rows = audits_for_item(db, "I-001")

    assert [row.action for row in rows] == ["writeback", "reject"]
    assert rows[0].receipt_no == "RC-2026-0001"
    assert rows[0].idempotency_key == "k-001"
    assert rows[0].acted_at == receipt.written_at
    assert rows[1].reason == "期限不明确"


def test_audio_stores_only_path_and_sha256(tmp_path: Path) -> None:
    """录音只存路径与 sha256：库 schema 与导出物都不含本体。"""

    audio = tmp_path / "recording.wav"
    audio.write_bytes(b"RIFF" + b"\x00\x01\x02\x03" * 64)
    digest = hashlib.sha256(audio.read_bytes()).hexdigest()
    assert audio_sha256_of(audio) == digest

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), meeting_id="YW-2026-044")
        assert register_audio(db, "I-001", audio) == digest
        path, stored_hash = db.audio_fingerprint("I-001")
        assert path == str(audio)
        assert stored_hash == digest

        columns = {
            row[1] for row in db.connection.execute("PRAGMA table_info(ledger_items)").fetchall()
        }
        audit_columns = {
            row[1] for row in db.connection.execute("PRAGMA table_info(item_audit)").fetchall()
        }
        assert "audio_sha256" in columns and "audio_path" in columns
        assert not any("body" in name or "blob" in name for name in columns | audit_columns)

        record_confirm(db, _item(), operator="秘书", audio_path=str(audio), audio_sha256=digest)
        exported = audits_for_item(db, "I-001")[0].to_dict()

    assert set(AUDIT_COLUMNS) == set(exported)
    assert exported["audio_sha256"] == digest
    assert exported["audio_path"] == str(audio)
    assert all(isinstance(value, str) for value in exported.values())
    assert not any("body" in key or "bytes" in key for key in exported)


def test_model_call_id_links_back_to_call_log(tmp_path: Path) -> None:
    """按 model_call_id 回指 llm 调用元数据，且可按 id 反查审计行。"""

    clear_logs()
    log = _call_log()
    record_call(log)
    model_call_id = model_call_id_for(log)
    assert model_call_id == model_call_id_for(_call_log())  # 稳定 id
    assert model_call_metadata(model_call_id) is log

    with LedgerDB(tmp_path / "ledger.db") as db:
        db.upsert_item(_item(), meeting_id="YW-2026-044")
        record_confirm(db, _item(), operator="秘书", model_call_id=model_call_id)
        linked = audits_for_model_call(db, model_call_id)

    assert len(linked) == 1
    assert linked[0].model_call_id == model_call_id
    assert linked[0].operator == "秘书"
    clear_logs()
