"""``--confirm-file`` 批量确认（M11 / 任务 52）。

支持 xlsx / csv（含 tsv）两种输入，逐条映射到内部 Item 并校验：
``item_no`` 不存在、动作非法、期限格式非法的行进 ``rejected-confirm.tsv``
并计数，不影响合法行。确认人与确认时间取文件字段落审计链。

错误码显式定义；空文件不报错，返回零接受零拒绝。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from ..ledger.db import LedgerDB
from ..models import Item
from . import ACTIONS, ConfirmError, apply_confirmation
from .tty import ACTION_ALIASES, get_operator

BATCH_MISSING_COLUMN = "batch_missing_column"
BATCH_ITEM_NOT_FOUND = "confirm_item_not_found"
BATCH_ACTION_INVALID = "confirm_action_invalid"
BATCH_DUE_DATE_INVALID = "confirm_due_date_invalid"
BATCH_OWNER_MISSING = "confirm_change_missing_value"

ERROR_MESSAGES = {
    BATCH_MISSING_COLUMN: "批量确认文件缺少必填列",
    BATCH_ITEM_NOT_FOUND: "事项编号不存在",
    BATCH_ACTION_INVALID: "动作非法",
    BATCH_DUE_DATE_INVALID: "期限格式非法（应为 YYYY-MM-DD）",
    BATCH_OWNER_MISSING: "改派岗位缺少新岗位",
}

REJECTED_FILE = "rejected-confirm.tsv"
REJECTED_COLUMNS: tuple[str, ...] = ("line_no", "item_no", "action", "code", "detail")

#: 文件表头别名 → 内部字段。
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "item_no": ("item_no", "事项编号", "编号"),
    "action": ("action", "动作", "确认动作"),
    "operator": ("operator", "确认人", "经办人"),
    "due_date": ("due_date", "新期限", "期限"),
    "owner_role": ("owner_role", "新岗位", "责任岗位"),
    "confirm_time": ("confirm_time", "确认时间", "时间"),
    "reason": ("reason", "原因", "驳回原因"),
}

REQUIRED_HEADERS = ("item_no", "action")


class BatchConfirmError(Exception):
    """批量确认文件级错误（缺列 / 格式不支持）。``code`` 可核对。"""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {ERROR_MESSAGES.get(code, code)}" + (f"：{detail}" if detail else ""))


@dataclass(frozen=True)
class ConfirmRow:
    """批量确认文件的一行。"""

    line_no: int
    item_no: str
    action: str
    operator: str = ""
    due_date: str = ""
    owner_role: str = ""
    confirm_time: str = ""
    reason: str = ""


@dataclass(frozen=True)
class RejectedRow:
    """被拒行：带行号、原始值、错误码与原因。"""

    line_no: int
    item_no: str
    action: str
    code: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_no": self.line_no,
            "item_no": self.item_no,
            "action": self.action,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass
class BatchConfirmResult:
    """批量确认结果：合法行已落库，非法行单列报告。"""

    accepted: list[Item] = field(default_factory=list)
    rejected: list[RejectedRow] = field(default_factory=list)
    rejected_path: Path | None = None

    @property
    def counts(self) -> dict[str, int]:
        return {
            "total": len(self.accepted) + len(self.rejected),
            "accepted": len(self.accepted),
            "rejected": len(self.rejected),
        }


def _normalize_headers(headers: list[Any]) -> dict[str, str]:
    """表头归一，缺必填列立即报错。"""

    mapping: dict[str, str] = {}
    for header in headers:
        name = str(header).strip()
        lowered = name.lower()
        for field_name, aliases in HEADER_ALIASES.items():
            if field_name not in mapping and lowered in {alias.lower() for alias in aliases}:
                mapping[field_name] = name
                break
    missing = [name for name in REQUIRED_HEADERS if name not in mapping]
    if missing:
        raise BatchConfirmError(
            BATCH_MISSING_COLUMN,
            f"缺少 {', '.join(missing)}；可用列：{', '.join(str(h) for h in headers)}",
        )
    return mapping


def _row_from_mapping(mapping: dict[str, Any], line_no: int, headers: dict[str, str]) -> ConfirmRow:
    values = {name: str(mapping.get(header) or "").strip() for name, header in headers.items()}
    return ConfirmRow(
        line_no=line_no,
        item_no=values.get("item_no", ""),
        action=values.get("action", ""),
        operator=values.get("operator", ""),
        due_date=values.get("due_date", ""),
        owner_role=values.get("owner_role", ""),
        confirm_time=values.get("confirm_time", ""),
        reason=values.get("reason", ""),
    )


def read_confirm_file(path: str | Path) -> list[ConfirmRow]:
    """读 xlsx / csv / tsv 为 ``ConfirmRow``；空文件返回空列表。"""

    source = Path(path)
    if not source.exists():
        raise BatchConfirmError(BATCH_ITEM_NOT_FOUND, f"文件不存在：{source}")
    suffix = source.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        delimiter = "\t" if suffix in {".tsv", ".txt"} else ","
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=delimiter)
            headers = _normalize_headers(list(reader.fieldnames or []))
            return [
                _row_from_mapping(row, index, headers)
                for index, row in enumerate(reader, start=2)
            ]
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(source, read_only=True, data_only=True)
        try:
            sheet = workbook.active
            values = list(sheet.values)
            if not values:
                return []
            headers = _normalize_headers(list(values[0]))
            return [
                _row_from_mapping(
                    dict(zip(values[0], row)),
                    index,
                    headers,
                )
                for index, row in enumerate(values[1:], start=2)
            ]
        finally:
            workbook.close()
    raise BatchConfirmError(BATCH_MISSING_COLUMN, f"不支持的文件格式：{suffix}")


def _validated(row: ConfirmRow, items_by_no: dict[str, Item], db: LedgerDB) -> tuple[str, dict[str, Any]]:
    """逐行校验：不存在 / 动作非法 / 期限格式非法分别抛带码异常。"""

    item = items_by_no.get(row.item_no)
    if item is None or db.get_item(row.item_no) is None:
        raise ConfirmError(BATCH_ITEM_NOT_FOUND, row.item_no)
    action = ACTION_ALIASES.get(row.action.strip().lower(), row.action.strip().lower())
    if action not in ACTIONS:
        raise ConfirmError(BATCH_ACTION_INVALID, row.action)
    changes: dict[str, Any] = {}
    if action == "change_due":
        try:
            date.fromisoformat(row.due_date)
        except ValueError as exc:
            raise ConfirmError(BATCH_DUE_DATE_INVALID, row.due_date) from exc
        changes["due_date"] = row.due_date
    elif action == "change_owner":
        if not row.owner_role:
            raise ConfirmError(BATCH_OWNER_MISSING, row.item_no)
        changes["owner_role"] = row.owner_role
    if row.reason:
        changes["reason"] = row.reason
    return action, changes


def write_rejected(rejected: list[RejectedRow], path: Path) -> Path:
    """把非法行写成 TSV（含表头），供主管逐条修正后重投。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(REJECTED_COLUMNS)
        for row in rejected:
            writer.writerow([row.line_no, row.item_no, row.action, row.code, row.detail])
    return path


def process_confirm_file(
    path: str | Path,
    *,
    db: LedgerDB,
    items: list[Item],
    output_dir: str | Path | None = None,
) -> BatchConfirmResult:
    """批量确认入口：合法行落库，非法行进 rejected 清单并计数。"""

    rows = read_confirm_file(path)
    items_by_no = {item.item_no: item for item in items}
    result = BatchConfirmResult()
    for row in rows:
        try:
            action, changes = _validated(row, items_by_no, db)
        except ConfirmError as exc:
            result.rejected.append(
                RejectedRow(row.line_no, row.item_no, row.action, exc.code, exc.detail)
            )
            continue
        accepted = apply_confirmation(
            db,
            items_by_no[row.item_no],
            action,
            get_operator(row.operator),
            reason=row.reason,
            changes=changes,
            acted_at=row.confirm_time,
        )
        result.accepted.append(accepted)
    destination = Path(output_dir) / REJECTED_FILE if output_dir is not None else Path(REJECTED_FILE)
    result.rejected_path = write_rejected(result.rejected, destination)
    return result


__all__ = [
    "BATCH_ACTION_INVALID",
    "BATCH_DUE_DATE_INVALID",
    "BATCH_ITEM_NOT_FOUND",
    "BATCH_MISSING_COLUMN",
    "BATCH_OWNER_MISSING",
    "HEADER_ALIASES",
    "REJECTED_COLUMNS",
    "REJECTED_FILE",
    "BatchConfirmError",
    "BatchConfirmResult",
    "ConfirmRow",
    "RejectedRow",
    "process_confirm_file",
    "read_confirm_file",
    "write_rejected",
]
