"""督办库只读 SQL 视图：会前查上期督办状态，并把视图列名归一到内部 Item。

DSN 从 ``$SUPERVISION_DB_DSN`` 读，支持 sqlite 路径、``sqlite:///`` 与
``file:`` URI（一律以 ``mode=ro`` 打开）；AI 层不连真实网络。
失败必须明确报错，不静默返回空集：

* ``ledger_columns_mismatch`` —— 字段改名 / 缺列，错误里列出所有可用列名；
* ``ledger_permission_denied`` —— 只读账号无权访问视图；
* ``ledger_connect_timeout`` —— 连接 / 查询超时；
* ``ledger_view_missing`` —— 视图不存在。
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..models import Item

VIEW_NAME = "supervision_item_view"

ITEM_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "item_no": ("item_no", "事项编号", "编号"),
    "item_text": ("item_text", "事项内容", "事项"),
    "owner_role": ("owner_role", "责任岗位", "岗位"),
    "owner_role_candidate": ("owner_role_candidate", "岗位候选"),
    "due_date": ("due_date", "期限", "完成期限"),
    "due_date_raw": ("due_date_raw", "期限原文"),
    "evidence_text": ("evidence_text", "依据原话", "证据文本"),
    "evidence_start_ms": ("evidence_start_ms", "证据起点ms", "起始毫秒"),
    "evidence_end_ms": ("evidence_end_ms", "证据终点ms", "结束毫秒"),
    "speaker_label": ("speaker_label", "说话人", "说话人编号"),
    "basis_clause_ids": ("basis_clause_ids", "依据条款", "条款编号"),
    "basis_note": ("basis_note", "依据说明"),
    "status": ("status", "状态"),
    "confirmed": ("confirmed", "已确认"),
    "needs_review": ("needs_review", "需复核", "待复核"),
    "issues": ("issues", "问题清单"),
    "confidence": ("confidence", "置信度"),
    "topic": ("topic", "议题"),
}

REQUIRED_ITEM_FIELDS = ("item_no", "item_text", "status")

ERROR_MESSAGES = {
    "ledger_dsn_not_configured": "未配置 SUPERVISION_DB_DSN，无法查询督办视图",
    "ledger_dsn_invalid": "SUPERVISION_DB_DSN 不是可用的 sqlite 路径或 URI",
    "ledger_connect_failed": "无法连接督办库只读视图",
    "ledger_connect_timeout": "连接督办库只读视图超时",
    "ledger_view_missing": "督办库只读视图不存在",
    "ledger_permission_denied": "只读账号无权访问督办视图或字段",
    "ledger_query_failed": "督办视图查询失败",
    "ledger_columns_mismatch": "督办视图列名与内部字段对不上",
}


def _is_permission_error(message: str) -> bool:
    lower = message.lower()
    return any(
        token in lower
        for token in ("not authorized", "authorization", "prohibited", "access denied", "permission denied")
    )


class LedgerQueryError(Exception):
    """只读视图查询失败，``code`` 与 ``available_columns`` 可核对。"""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        available_columns: Iterable[str] | None = None,
    ) -> None:
        self.code = code
        self.message = ERROR_MESSAGES.get(code, code)
        self.detail = detail
        self.available_columns = list(available_columns or [])
        text = f"[{code}] {self.message}"
        if self.available_columns:
            text += "；可用列名：" + ", ".join(self.available_columns)
        if detail:
            text += f"：{detail}"
        super().__init__(text)


def _field_for_header(header: str) -> str | None:
    name = str(header).strip().lower()
    for field, aliases in ITEM_FIELD_ALIASES.items():
        if name in {alias.lower() for alias in aliases}:
            return field
    return None


def map_columns(headers: Iterable[str]) -> dict[str, str]:
    """把视图 / 文件列名映射到内部 Item 字段名。"""

    mapping: dict[str, str] = {}
    for header in headers:
        field = _field_for_header(header)
        if field and field not in mapping:
            mapping[field] = str(header).strip()
    return mapping


def _as_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "是", "已确认"}


def _as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    for delimiter in (";", "；", ",", "，"):
        if delimiter in text:
            return [part.strip() for part in text.split(delimiter) if part.strip()]
    return [text]


def _coerce(field: str, value: Any) -> Any:
    if field in {"evidence_start_ms", "evidence_end_ms"}:
        return _as_int(value)
    if field == "confidence":
        return _as_float(value)
    if field in {"confirmed", "needs_review"}:
        return _as_bool(value)
    if field in {"basis_clause_ids", "issues"}:
        return _as_list(value)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def item_from_mapping(mapping: Mapping[str, Any], *, source: str = "") -> Item:
    """把任意来源的一行映射成内部 :class:`Item`；字段对不上报可用列名清单。"""

    headers = list(mapping.keys())
    columns = map_columns(headers)
    missing = [field for field in REQUIRED_ITEM_FIELDS if field not in columns]
    if missing:
        raise LedgerQueryError(
            "ledger_columns_mismatch",
            f"{source} 缺少字段：{', '.join(missing)}" if source else f"缺少字段：{', '.join(missing)}",
            available_columns=headers,
        )

    defaults = Item(item_no="", item_text="")
    values: dict[str, Any] = {}
    for field, header in columns.items():
        raw = mapping[header]
        coerced = _coerce(field, raw)
        if coerced is None:
            coerced = getattr(defaults, field)
        values[field] = coerced
    return Item(**values)


def _sqlite_uri(dsn: str) -> str:
    """把 sqlite DSN 归一成只读 URI；非 sqlite 协议明确拒绝。"""

    if dsn.startswith("sqlite:///"):
        path = dsn[len("sqlite:///"):]
    elif dsn.startswith("sqlite:"):
        path = dsn[len("sqlite:"):]
    elif dsn.startswith("file:"):
        path = dsn
        if "mode=" in path:
            return re.sub(r"mode=[^&]*", "mode=ro", path)
        separator = "&" if "?" in path else "?"
        return f"{path}{separator}mode=ro"
    elif "://" in dsn:
        raise LedgerQueryError("ledger_dsn_invalid", dsn)
    else:
        path = dsn
    return f"file:{quote(str(Path(path).resolve()), safe='/')}?mode=ro"


def query_prior_items(
    dsn: str | None = None,
    *,
    connection: sqlite3.Connection | None = None,
    view_name: str = VIEW_NAME,
    timeout: float = 1.0,
) -> list[Item]:
    """查上期督办状态并归一为内部 Item 列表。

    ``connection`` 可注入真实 sqlite3 连接用于权限 / 超时等失败路径测试；
    生产路径按 DSN 以只读方式打开。
    """

    owns = connection is None
    if owns:
        resolved = dsn or os.environ.get("SUPERVISION_DB_DSN")
        if not resolved:
            raise LedgerQueryError("ledger_dsn_not_configured")
        try:
            connection = sqlite3.connect(_sqlite_uri(resolved), uri=True, timeout=timeout)
        except sqlite3.OperationalError as exc:
            code = "ledger_connect_timeout" if "locked" in str(exc) or "busy" in str(exc) else "ledger_connect_failed"
            raise LedgerQueryError(code, str(exc)) from exc

    assert connection is not None
    try:
        existing = connection.execute(
            "SELECT name FROM sqlite_master WHERE name = ?", (view_name,)
        ).fetchone()
        if not existing:
            tables = [
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
                ).fetchall()
            ]
            raise LedgerQueryError("ledger_view_missing", view_name, available_columns=tables)

        try:
            cursor = connection.execute(f"SELECT * FROM {view_name}")
        except sqlite3.OperationalError as exc:
            code = "ledger_connect_timeout" if "locked" in str(exc) or "busy" in str(exc) else "ledger_query_failed"
            raise LedgerQueryError(code, str(exc)) from exc
        except sqlite3.DatabaseError as exc:
            message = str(exc)
            code = "ledger_permission_denied" if _is_permission_error(message) else "ledger_query_failed"
            raise LedgerQueryError(code, message) from exc

        columns = [description[0] for description in (cursor.description or [])]
        rows = cursor.fetchall()
    except LedgerQueryError:
        raise
    except sqlite3.OperationalError as exc:
        code = "ledger_connect_timeout" if "locked" in str(exc) or "busy" in str(exc) else "ledger_query_failed"
        raise LedgerQueryError(code, str(exc)) from exc
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        code = (
            "ledger_permission_denied"
            if "not authorized" in message.lower() or "authorization" in message.lower()
            else "ledger_query_failed"
        )
        raise LedgerQueryError(code, message) from exc
    finally:
        if owns:
            connection.close()

    return [
        item_from_mapping(dict(zip(columns, row)), source=view_name)
        for row in rows
    ]


# --- 本地台账查询（任务 49）-----------------------------------------------
#
# 上面的只读视图函数保持原签名不动，避免破坏 test_adapters_conformance.py。
# 下面新增的查询走本地 SQLite 台账（ledger/db.py），用于「会前查上次」。

from dataclasses import dataclass  # noqa: E402 — 新增能力集中放在文件尾部

from .db import LedgerDB  # noqa: E402
from .states import LEDGER_STATUSES, STATUS_RECEIPTED, TERMINAL_STATUSES  # noqa: E402


@dataclass(frozen=True)
class OpenItem:
    """一条未销号事项：事项要点 + 回执号（回执号可能为空）。"""

    item_no: str
    meeting_id: str
    dept_code: str
    item_text: str
    owner_role: str
    due_date: str
    status: str
    receipt_no: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_no": self.item_no,
            "meeting_id": self.meeting_id,
            "dept_code": self.dept_code,
            "item_text": self.item_text,
            "owner_role": self.owner_role,
            "due_date": self.due_date,
            "status": self.status,
            "receipt_no": self.receipt_no,
        }


@dataclass(frozen=True)
class Reconciliation:
    """台账与只读视图对账结果：两边各自单列，匹配项只留编号。"""

    ledger_only: tuple[OpenItem, ...] = ()
    view_only: tuple[OpenItem, ...] = ()
    matched: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ledger_only": [item.to_dict() for item in self.ledger_only],
            "view_only": [item.to_dict() for item in self.view_only],
            "matched": list(self.matched),
        }


@dataclass(frozen=True)
class PreMeetingBrief:
    """会前简报一页可打印：未销号条数 / 岗位分布 / 最早最晚期限。"""

    open_count: int
    by_owner: dict[str, int]
    earliest_due: str
    latest_due: str

    def render(self, *, title: str = "会前督办简报") -> str:
        """渲染为一页纯文本（无颜色码，可直接打印）。"""

        lines = [
            title,
            "=" * 32,
            f"未销号条数：{self.open_count}",
            "按责任岗位分布：",
        ]
        if self.by_owner:
            for owner, count in sorted(self.by_owner.items(), key=lambda pair: (-pair[1], pair[0])):
                lines.append(f"  - {owner or '未指派'}：{count} 条")
        else:
            lines.append("  - 无")
        lines.append(f"最早期限：{self.earliest_due or '—'}")
        lines.append(f"最晚期限：{self.latest_due or '—'}")
        return "\n".join(lines) + "\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "open_count": self.open_count,
            "by_owner": dict(self.by_owner),
            "earliest_due": self.earliest_due,
            "latest_due": self.latest_due,
        }


_OPEN_ITEM_COLUMNS = (
    "item_no", "meeting_id", "dept_code", "item_text", "owner_role",
    "due_date", "status", "receipt_no",
)


def _open_item_from_row(row: Any) -> OpenItem:
    return OpenItem(
        item_no=str(row["item_no"] or ""),
        meeting_id=str(row["meeting_id"] or ""),
        dept_code=str(row["dept_code"] or ""),
        item_text=str(row["item_text"] or ""),
        owner_role=str(row["owner_role"] or ""),
        due_date=str(row["due_date"] or ""),
        status=str(row["status"] or ""),
        receipt_no=str(row["receipt_no"] or ""),
    )


def _ledger_items(
    db: LedgerDB,
    *,
    statuses: tuple[str, ...] | list[str] | None,
    meeting_id: str,
    dept_code: str,
    date_from: str,
    date_to: str,
) -> list[OpenItem]:
    """按条件查台账行，只读 SELECT，不改任何状态。"""

    clauses: list[str] = []
    params: list[Any] = []
    if statuses is not None:
        wanted = list(statuses)
        if not wanted:
            return []
        clauses.append("status IN (" + ",".join("?" for _ in wanted) + ")")
        params.extend(wanted)
    if meeting_id:
        clauses.append("meeting_id = ?")
        params.append(meeting_id)
    if dept_code:
        clauses.append("dept_code = ?")
        params.append(dept_code)
    if date_from:
        clauses.append("due_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("due_date <= ?")
        params.append(date_to)
    columns = ", ".join(_OPEN_ITEM_COLUMNS)
    sql = f"SELECT {columns} FROM ledger_items"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY due_date ASC, item_no ASC"
    rows = db.connection.execute(sql, params).fetchall()
    return [_open_item_from_row(row) for row in rows]


def query_open_items(
    db: LedgerDB | None = None,
    *,
    path: str | Path | None = None,
    meeting_id: str = "",
    dept_code: str = "",
    statuses: tuple[str, ...] | list[str] | None = None,
    date_from: str = "",
    date_to: str = "",
) -> list[OpenItem]:
    """查未销号事项并输出事项与回执号。

    默认「未销号」= 不在终态（``receipted``）中的全部状态；``statuses``
    可显式指定状态子集。支持按会议号、科室、期限范围过滤。``db`` 可注入
    已有台账，``path`` 可注入临时库路径。
    """

    own = db is None
    ledger = db if db is not None else LedgerDB(path)
    try:
        effective = tuple(statuses) if statuses is not None else tuple(
            status for status in LEDGER_STATUSES if status not in TERMINAL_STATUSES
        )
        return _ledger_items(
            ledger,
            statuses=effective,
            meeting_id=meeting_id,
            dept_code=dept_code,
            date_from=date_from,
            date_to=date_to,
        )
    finally:
        if own:
            ledger.close()


def reconcile_with_view(
    db: LedgerDB | None = None,
    *,
    path: str | Path | None = None,
    view_items: list[Item] | None = None,
    dsn: str | None = None,
) -> Reconciliation:
    """台账与只读视图对账：单列两边不一致的条目，供院办上会前核对。

    ``ledger_only`` = 台账 ``status=receipted`` 但视图没有对应单据；
    ``view_only`` = 视图有单据但台账没有对应 ``receipted`` 记录。
    ``view_items`` 可注入以复用测试夹具，缺省走 :func:`query_prior_items`。
    """

    own = db is None
    ledger = db if db is not None else LedgerDB(path)
    try:
        receipted = _ledger_items(
            ledger,
            statuses=(STATUS_RECEIPTED,),
            meeting_id="",
            dept_code="",
            date_from="",
            date_to="",
        )
    finally:
        if own:
            ledger.close()

    if view_items is None:
        view_items = query_prior_items(dsn)
    view_by_no = {item.item_no: item for item in view_items}
    ledger_by_no = {item.item_no: item for item in receipted}
    ledger_only = tuple(item for no, item in ledger_by_no.items() if no not in view_by_no)
    view_only = tuple(
        OpenItem(
            item_no=item.item_no,
            meeting_id="",
            dept_code="",
            item_text=item.item_text,
            owner_role=item.owner_role or "",
            due_date=item.due_date or "",
            status=item.status,
        )
        for no, item in view_by_no.items()
        if no not in ledger_by_no
    )
    matched = tuple(sorted(no for no in ledger_by_no if no in view_by_no))
    return Reconciliation(ledger_only=ledger_only, view_only=view_only, matched=matched)


def format_pre_meeting_brief(
    open_items: list[OpenItem],
    *,
    title: str = "会前督办简报",
) -> str:
    """由未销号清单生成一页可打印简报。"""

    by_owner: dict[str, int] = {}
    for item in open_items:
        owner = item.owner_role or "未指派"
        by_owner[owner] = by_owner.get(owner, 0) + 1
    due_dates = sorted(item.due_date for item in open_items if item.due_date)
    return PreMeetingBrief(
        open_count=len(open_items),
        by_owner=by_owner,
        earliest_due=due_dates[0] if due_dates else "",
        latest_due=due_dates[-1] if due_dates else "",
    ).render(title=title)


__all__ = [
    "LedgerQueryError",
    "OpenItem",
    "PreMeetingBrief",
    "Reconciliation",
    "format_pre_meeting_brief",
    "item_from_mapping",
    "map_columns",
    "query_open_items",
    "query_prior_items",
    "reconcile_with_view",
]
