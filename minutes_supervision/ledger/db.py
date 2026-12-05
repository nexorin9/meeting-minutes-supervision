"""本地台账 SQLite 模式、幂等迁移与状态推进唯一入口（M10 / 任务 48）。

* 路径默认取 :func:`~minutes_supervision.config.ledger_db_path`，可通过
  ``LedgerDB(path=...)`` 注入临时库便于测试；
* :func:`apply_migrations` 以 ``schema_version`` 版本号推进，重复执行不报错；
* :meth:`LedgerDB.advance_state` 是**唯一**改写 ``status`` 列的方法，
  它通过 :mod:`ledger.states` 的动作表反推目标态并过守卫。其他写入方法
  只碰内容列、回执列与审计列，不构成状态旁路。

录音本体永不入库：审计表只有 ``audio_path`` 与 ``audio_sha256`` 两列，
 schema 层面不存在 blob 字段。
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import ledger_db_path
from ..models import Item
from ..writeback.idempotency import utc_now
from . import states
from .states import StateTransitionError

SCHEMA_VERSION = 1

#: 唯一的状态列更新语句。AST 自检据此确认没有第二条状态写入路径。
SQL_UPDATE_STATUS = "UPDATE ledger_items SET status = ?, updated_at = ? WHERE item_no = ?"

# 版本号表必须先于版本号读取创建；此语句本身幂等。
_META_DDL = """
CREATE TABLE IF NOT EXISTS ledger_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
"""

# 版本 1：事项表 + 迁移审计表 + 事项级审计表。
_MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        """
        CREATE TABLE IF NOT EXISTS ledger_items (
            item_no         TEXT PRIMARY KEY,
            meeting_id      TEXT NOT NULL DEFAULT '',
            dept_code       TEXT NOT NULL DEFAULT '',
            batch_id        TEXT NOT NULL DEFAULT '',
            meeting_date    TEXT NOT NULL DEFAULT '',
            item_text       TEXT NOT NULL DEFAULT '',
            owner_role      TEXT DEFAULT '',
            due_date        TEXT DEFAULT '',
            status          TEXT NOT NULL,
            confirmed       INTEGER NOT NULL DEFAULT 0,
            receipt_no      TEXT DEFAULT '',
            idempotency_key TEXT DEFAULT '',
            reject_reason   TEXT DEFAULT '',
            audio_path      TEXT DEFAULT '',
            audio_sha256    TEXT DEFAULT '',
            payload         TEXT NOT NULL DEFAULT '{}',
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_ledger_items_status ON ledger_items(status)",
        "CREATE INDEX IF NOT EXISTS idx_ledger_items_meeting ON ledger_items(meeting_id)",
        "CREATE INDEX IF NOT EXISTS idx_ledger_items_dept ON ledger_items(dept_code)",
        """
        CREATE TABLE IF NOT EXISTS ledger_transitions (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            item_no      TEXT NOT NULL,
            from_status  TEXT NOT NULL,
            to_status    TEXT NOT NULL,
            action       TEXT NOT NULL,
            operator     TEXT DEFAULT '',
            reason       TEXT DEFAULT '',
            occurred_at  TEXT NOT NULL
        )
        """,
        # 审计表：只存录音路径与 sha256，不存本体（schema 无 blob 列）。
        """
        CREATE TABLE IF NOT EXISTS item_audit (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            item_no         TEXT NOT NULL,
            meeting_id      TEXT NOT NULL DEFAULT '',
            operator        TEXT DEFAULT '',
            acted_at        TEXT DEFAULT '',
            action          TEXT DEFAULT '',
            idempotency_key TEXT DEFAULT '',
            receipt_no      TEXT DEFAULT '',
            audio_path      TEXT DEFAULT '',
            audio_sha256    TEXT DEFAULT '',
            model_call_id   TEXT DEFAULT '',
            reason          TEXT DEFAULT ''
        )
        """,
    ),
}


def apply_migrations(connection: sqlite3.Connection) -> int:
    """幂等迁移：重复调用不报错，返回迁移完成后的 schema 版本号。

    只执行版本号大于当前版本的迁移；每条迁移都是 ``IF NOT EXISTS``，
    即便库里已有同版本表也不会重建、不丢数据。
    """

    connection.execute(_META_DDL)
    row = connection.execute(
        "SELECT value FROM ledger_meta WHERE key = 'schema_version'"
    ).fetchone()
    current = int(row[0]) if row is not None else 0
    for version in sorted(_MIGRATIONS):
        if version <= current:
            continue
        for ddl in _MIGRATIONS[version]:
            connection.execute(ddl)
        connection.execute(
            "INSERT OR REPLACE INTO ledger_meta(key, value) VALUES('schema_version', ?)",
            (str(version),),
        )
        current = version
    connection.commit()
    return current


@dataclass(frozen=True)
class TransitionRecord:
    """一次状态推进的留痕（含幂等重复提交的原地记录）。"""

    item_no: str
    from_status: str
    to_status: str
    action: str
    operator: str = ""
    reason: str = ""
    occurred_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_no": self.item_no,
            "from_status": self.from_status,
            "to_status": self.to_status,
            "action": self.action,
            "operator": self.operator,
            "reason": self.reason,
            "occurred_at": self.occurred_at,
        }


def _row_to_item(row: sqlite3.Row) -> Item:
    """把事项行还原成内部 Item；状态与确认标志以台账列为准。"""

    payload = row["payload"]
    data = json.loads(payload) if payload else {}
    data["item_no"] = row["item_no"]
    data["status"] = row["status"]
    data["confirmed"] = bool(row["confirmed"])
    return Item(**data)


class LedgerDB:
    """本地台账。``path`` 可注入；缺省取 ``config.ledger_db_path()``。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else ledger_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection: sqlite3.Connection | None = None

    # --- 连接与迁移 -------------------------------------------------------

    @property
    def connection(self) -> sqlite3.Connection:
        """惰性连接，首次取用时执行幂等迁移。"""

        if self._connection is None:
            self._connection = sqlite3.connect(str(self.path))
            self._connection.row_factory = sqlite3.Row
            apply_migrations(self._connection)
        return self._connection

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> LedgerDB:
        _ = self.connection
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # --- 内容写入（不碰 status 列） ---------------------------------------

    def upsert_item(
        self,
        item: Item,
        *,
        meeting_id: str = "",
        dept_code: str = "",
        batch_id: str = "",
        meeting_date: str = "",
        status: str = states.STATUS_DRAFT,
    ) -> bool:
        """入库一条事项；已存在时只更新内容与检索列，**不改状态**。

        返回 ``True`` 表示新建。初始状态默认 ``draft``，之后一律经
        :meth:`advance_state` 推进。
        """

        conn = self.connection
        now = utc_now()
        payload = item.to_json()
        existing = conn.execute(
            "SELECT 1 FROM ledger_items WHERE item_no = ?", (item.item_no,)
        ).fetchone()
        if existing is not None:
            conn.execute(
                """
                UPDATE ledger_items
                   SET meeting_id = ?, dept_code = ?, batch_id = ?, meeting_date = ?,
                       item_text = ?, owner_role = ?, due_date = ?, payload = ?,
                       updated_at = ?
                 WHERE item_no = ?
                """,
                (
                    meeting_id,
                    dept_code,
                    batch_id,
                    meeting_date,
                    item.item_text,
                    item.owner_role or "",
                    item.due_date or "",
                    payload,
                    now,
                    item.item_no,
                ),
            )
            conn.commit()
            return False
        conn.execute(
            """
            INSERT INTO ledger_items (
                item_no, meeting_id, dept_code, batch_id, meeting_date, item_text,
                owner_role, due_date, status, confirmed, receipt_no,
                idempotency_key, reject_reason, payload, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '', ?, ?, ?)
            """,
            (
                item.item_no,
                meeting_id,
                dept_code,
                batch_id,
                meeting_date,
                item.item_text,
                item.owner_role or "",
                item.due_date or "",
                status,
                int(item.confirmed),
                payload,
                now,
                now,
            ),
        )
        conn.commit()
        return True

    def set_confirmed(self, item_no: str, confirmed: bool, *, reject_reason: str = "") -> None:
        """落确认标志与驳回原因；不改 ``status`` 列。"""

        self.connection.execute(
            "UPDATE ledger_items SET confirmed = ?, reject_reason = ?, updated_at = ? WHERE item_no = ?",
            (int(confirmed), reject_reason, utc_now(), item_no),
        )
        self.connection.commit()

    def set_receipt(self, item_no: str, receipt_no: str, *, idempotency_key: str = "") -> None:
        """落回执号与幂等键；不改 ``status`` 列（回执态由 ``receipt`` 动作推进）。"""

        self.connection.execute(
            "UPDATE ledger_items SET receipt_no = ?, idempotency_key = ?, updated_at = ? WHERE item_no = ?",
            (receipt_no, idempotency_key, utc_now(), item_no),
        )
        self.connection.commit()

    def set_audio_fingerprint(self, item_no: str, audio_path: str, audio_sha256: str) -> None:
        """只落录音路径与 sha256；录音本体不入库。"""

        self.connection.execute(
            """
            UPDATE ledger_items
               SET audio_path = ?, audio_sha256 = ?, updated_at = ?
             WHERE item_no = ?
            """,
            (audio_path, audio_sha256, utc_now(), item_no),
        )
        self.connection.commit()

    def audio_fingerprint(self, item_no: str) -> tuple[str, str]:
        """返回 ``(录音路径, sha256)``；不存在返回两个空串。"""

        row = self.connection.execute(
            "SELECT audio_path, audio_sha256 FROM ledger_items WHERE item_no = ?",
            (item_no,),
        ).fetchone()
        if row is None:
            raise StateTransitionError(
                states.STATE_ITEM_NOT_FOUND, detail=f"item_no={item_no}"
            )
        return str(row[0] or ""), str(row[1] or "")

    # --- 状态推进唯一入口 -------------------------------------------------

    def advance_state(
        self,
        item_no: str,
        action: str,
        *,
        operator: str = "",
        reason: str = "",
    ) -> str:
        """状态推进的唯一入口：按动作反推目标态、过守卫、写库、留痕。

        只有 ``confirm`` 能把 ``pending_confirm → confirmed``，只有
        ``writeback_success`` / ``receipt`` 能把 ``confirmed → written_back /
        receipted``。重复执行同一动作且已处于目标态时视为幂等成功，
        不再改写状态，但仍留一条可核对的迁移行。
        """

        conn = self.connection
        row = conn.execute(
            "SELECT status FROM ledger_items WHERE item_no = ?", (item_no,)
        ).fetchone()
        if row is None:
            raise StateTransitionError(
                states.STATE_ITEM_NOT_FOUND, action=action, detail=f"item_no={item_no}"
            )
        source = row[0]
        target = states.target_for_action(source, action)
        if source != target:
            states.assert_transition(source, target, action=action)
            conn.execute(SQL_UPDATE_STATUS, (target, utc_now(), item_no))
        conn.execute(
            """
            INSERT INTO ledger_transitions (
                item_no, from_status, to_status, action, operator, reason, occurred_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (item_no, source, target, action, operator, reason, utc_now()),
        )
        conn.commit()
        return target

    # --- 只读查询 ---------------------------------------------------------

    def get_status(self, item_no: str) -> str | None:
        row = self.connection.execute(
            "SELECT status FROM ledger_items WHERE item_no = ?", (item_no,)
        ).fetchone()
        return str(row[0]) if row is not None else None

    def get_item(self, item_no: str) -> Item | None:
        row = self.connection.execute(
            "SELECT * FROM ledger_items WHERE item_no = ?", (item_no,)
        ).fetchone()
        return _row_to_item(row) if row is not None else None

    def list_items(
        self,
        *,
        meeting_id: str = "",
        dept_code: str = "",
        statuses: Iterable[str] | None = None,
        date_from: str = "",
        date_to: str = "",
    ) -> list[Item]:
        """按会议 / 科室 / 状态 / 期限范围筛选事项（只读）。"""

        clauses: list[str] = []
        params: list[Any] = []
        if meeting_id:
            clauses.append("meeting_id = ?")
            params.append(meeting_id)
        if dept_code:
            clauses.append("dept_code = ?")
            params.append(dept_code)
        if statuses is not None:
            wanted = list(statuses)
            if not wanted:
                return []
            clauses.append("status IN (" + ",".join("?" for _ in wanted) + ")")
            params.extend(wanted)
        if date_from:
            clauses.append("due_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("due_date <= ?")
            params.append(date_to)
        sql = "SELECT * FROM ledger_items"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY due_date ASC, item_no ASC"
        return [_row_to_item(row) for row in self.connection.execute(sql, params).fetchall()]

    def transitions_for(self, item_no: str) -> list[TransitionRecord]:
        """按时间顺序返回一条事项的全部状态迁移行。"""

        rows = self.connection.execute(
            """
            SELECT item_no, from_status, to_status, action, operator, reason, occurred_at
              FROM ledger_transitions WHERE item_no = ? ORDER BY id ASC
            """,
            (item_no,),
        ).fetchall()
        return [TransitionRecord(*row) for row in rows]

    def schema_version(self) -> int:
        row = self.connection.execute(
            "SELECT value FROM ledger_meta WHERE key = 'schema_version'"
        ).fetchone()
        return int(row[0]) if row is not None else 0


__all__ = [
    "SCHEMA_VERSION",
    "SQL_UPDATE_STATUS",
    "LedgerDB",
    "TransitionRecord",
    "apply_migrations",
]
