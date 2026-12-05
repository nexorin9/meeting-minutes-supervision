"""参会岗位表 / 别名表装载（xlsx 投递为主，csv 兜底）。

现场坑集中在四处：合并单元格、一表多行头、列名别名、编码不统一。
本模块的处理原则是**脏数据不静默丢弃**：读不出来的行进入 rejected-rows.tsv，
而不是悄悄消失。

xlsx 内部是 UTF-8 的 XML，生僻字天然安全；csv / tsv 走 UTF-8 → GB18030 兜底解码，
院办从 Windows 另存的表格常常是 GB18030。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..models import RosterEntry

# 列名别名：院办各科室叫法不一
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "role": ("岗位", "角色", "职务", "参会岗位", "会议角色"),
    "participant": ("参会人", "姓名", "与会人", "参会人员", "讲话人"),
    "seat": ("设备位", "座位", "座次", "麦克风", "话筒位"),
    "dept": ("科室", "部门", "单位", "归口科室"),
}

REQUIRED_COLUMNS = ("role",)
SUMMARY_ROLES = {"合计", "小计", "备注", "说明"}


class RosterError(Exception):
    """岗位表无法使用（空表 / 关键列缺失）。"""

    def __init__(self, detail: str, code: str = "roster_unusable") -> None:
        self.code = code
        self.detail = detail
        super().__init__(detail)


@dataclass
class RejectedRow:
    """读不出来的行：原样保留，计数上报。"""

    line_no: int
    reason: str
    raw: str

    def to_tsv(self) -> str:
        return f"{self.line_no}\t{self.reason}\t{self.raw}"


@dataclass
class RosterLoadResult:
    entries: list[RosterEntry]
    rejected: list[RejectedRow] = field(default_factory=list)
    header_rows: tuple[int, ...] = ()
    encoding: str = ""


def _read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise RosterError(f"{path.name}：无法用 UTF-8 / GB18030 解码", code="roster_encoding_unsupported")


def _normalize_cell(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("　", " ").strip()


def _match_column(header: str) -> str | None:
    header = header.strip()
    for key, aliases in COLUMN_ALIASES.items():
        if header in aliases:
            return key
    # 宽松匹配：表头带说明文字时按包含关系再试一次
    for key, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias and alias in header:
                return key
    return None


def _is_exact_alias(cell: str) -> bool:
    cell = cell.strip()
    return any(cell in aliases for aliases in COLUMN_ALIASES.values())


def _header_mapping(row: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for col_index, cell in enumerate(row):
        key = _match_column(cell)
        if key and key not in mapping:
            mapping[key] = col_index
    return mapping


def _header_quality_ok(row: list[str], *, combined: bool = False) -> bool:
    non_empty = [cell for cell in row if cell]
    if not non_empty or any(len(cell) > 12 for cell in non_empty):
        return False
    exact = 0
    for cell in non_empty:
        # 多行头拼接后字段名在最后一段；单行头直接比对整格
        token = cell.rsplit(" ", 1)[-1] if combined else cell
        if token in {alias for aliases in COLUMN_ALIASES.values() for alias in aliases}:
            exact += 1
    return exact >= 2


def _combine_header_rows(top: list[str], bottom: list[str]) -> list[str]:
    """把多行头的分组标题与字段名按列拼成一行。"""

    combined: list[str] = []
    for col_index in range(max(len(top), len(bottom))):
        upper = top[col_index] if col_index < len(top) else ""
        lower = bottom[col_index] if col_index < len(bottom) else ""
        combined.append(f"{upper} {lower}" if upper and lower else (lower or upper))
    return combined


def _looks_like_group_row(row: list[str]) -> bool:
    """上一行是否为多行头的分组标题（短文本、且不含精确列名）。"""

    non_empty = [cell for cell in row if cell]
    if not non_empty or any(len(cell) > 12 for cell in non_empty):
        return False
    return not any(_is_exact_alias(cell) for cell in non_empty)


def _detect_header(rows: list[list[str]]) -> tuple[int, dict[str, int], tuple[int, ...]]:
    """在前若干行里找出真正的表头行，返回 ``(数据起始行, 列名→列号, 表头行)``。

    支持一表多行头：分组标题在上、字段名在下时，把相邻两行同名列拼接后再识别。
    标题行往往含「参会岗位表」这类字样，因此表头行还须满足：单元格都很短、
    至少两列被认出、且至少两个列名是精确别名。
    """

    limit = min(len(rows), 10)
    for row_index in range(limit):
        row = rows[row_index]
        if not _header_quality_ok(row):
            continue
        mapping = _header_mapping(row)
        if not (all(column in mapping for column in REQUIRED_COLUMNS) and len(mapping) >= 2):
            continue
        if row_index > 0 and _looks_like_group_row(rows[row_index - 1]):
            combined = _combine_header_rows(rows[row_index - 1], row)
            if _header_quality_ok(combined, combined=True):
                combined_mapping = _header_mapping(combined)
                if all(column in combined_mapping for column in REQUIRED_COLUMNS):
                    return row_index + 1, combined_mapping, (row_index - 1, row_index)
        return row_index + 1, mapping, (row_index,)

    for row_index in range(limit - 1):
        combined = _combine_header_rows(rows[row_index], rows[row_index + 1])
        if not _header_quality_ok(combined, combined=True):
            continue
        mapping = _header_mapping(combined)
        if all(column in mapping for column in REQUIRED_COLUMNS) and len(mapping) >= 2:
            return row_index + 2, mapping, (row_index, row_index + 1)
    return -1, {}, ()


def _forward_fill(rows: list[list[str]]) -> list[list[str]]:
    """合并单元格前向填充：上一行非空且当前行为空时继承。"""

    filled: list[list[str]] = []
    previous: list[str] = []
    for row in rows:
        current = list(row)
        for index, cell in enumerate(current):
            if not cell and index < len(previous) and previous[index]:
                current[index] = previous[index]
        filled.append(current)
        previous = current
    return filled


def _rows_from_xlsx(path: Path) -> list[list[str]]:
    from openpyxl import load_workbook

    workbook = load_workbook(filename=str(path), data_only=True, read_only=False)
    sheet = workbook.active
    rows = [[_normalize_cell(cell) for cell in row] for row in sheet.iter_rows(values_only=True)]
    workbook.close()
    return rows


def _rows_from_delimited(path: Path) -> tuple[list[list[str]], str]:
    text, encoding = _read_text(path)
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    rows = [
        [_normalize_cell(cell) for cell in line.split(delimiter)]
        for line in text.splitlines()
        if line.strip()
    ]
    return rows, encoding


def _dirty_reason(row: list[str], role: str) -> str | None:
    """脏行判定：返回原因；正常行返回 None。"""

    if not role:
        return "岗位为空"
    if role in SUMMARY_ROLES:
        return "汇总或说明行"
    if len(role) > 40:
        return "岗位字段异常"
    if any("\ufffd" in cell for cell in row):
        return "编码替换字符"
    return None


def write_rejected_rows(path: Path, rejected: list[RejectedRow]) -> int:
    """把脏行写入 ``rejected-rows.tsv``，返回行数供核对（一行一条，无表头）。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [row.to_tsv() for row in rejected]
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return len(lines)


def load_roster(path: Path) -> RosterLoadResult:
    """装载岗位表。

    返回 ``RosterLoadResult``，其中 ``rejected`` 是读不出来的行（不丢弃）。
    岗位表为空或关键列缺失时抛 :class:`RosterError`。
    """

    suffix = path.suffix.lower()
    encoding = ""
    if suffix == ".xlsx":
        rows = _rows_from_xlsx(path)
    elif suffix in {".csv", ".tsv"}:
        rows, encoding = _rows_from_delimited(path)
    else:
        raise RosterError(
            f"{path.name}：不支持的岗位表格式（{suffix or '无扩展名'}）",
            code="roster_unsupported_format",
        )

    # 先在原始行上识别表头，避免合并单元格填充把标题行误认成字段名
    data_start, mapping, header_rows = _detect_header(rows)
    if data_start < 0:
        raise RosterError(f"{path.name}：找不到表头行（需要至少含「岗位」列）", code="roster_missing_header")

    # 合并单元格只出现在数据区，从表头末行开始向下前向填充
    data_rows = _forward_fill(rows[header_rows[-1] :])
    entries: list[RosterEntry] = []
    rejected: list[RejectedRow] = []
    for offset, row in enumerate(data_rows[1:], start=data_start + 1):
        if not any(row):
            continue

        def cell(key: str) -> str:
            index = mapping.get(key)
            if index is None or index >= len(row):
                return ""
            return row[index]

        role = cell("role")
        reason = _dirty_reason(row, role)
        if reason is not None:
            rejected.append(RejectedRow(offset, reason, "\t".join(row)))
            continue
        entries.append(
            RosterEntry(
                role=role,
                participant=cell("participant"),
                seat=cell("seat"),
                dept=cell("dept"),
            )
        )

    if not entries:
        raise RosterError(f"{path.name}：岗位表解析后为空", code="roster_empty")
    return RosterLoadResult(
        entries=entries,
        rejected=rejected,
        header_rows=header_rows,
        encoding=encoding,
    )
