"""任务 20：岗位表 / 别名表 xlsx 装载的六条断言。"""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook

from minutes_supervision.ingest.roster import (
    RosterError,
    load_roster,
    write_rejected_rows,
)


def _write_csv(path: Path, body: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(body.encode(encoding))
    return path


def test_standard_xlsx_loading(project_root: Path) -> None:
    """标准 xlsx：标题行后识别表头，岗位与参会人逐行落地。"""

    path = project_root / "tests" / "samples" / "inbox" / "2026-W45-院务会" / "REC-001" / "参会岗位表.xlsx"
    result = load_roster(path)
    roles = {entry.role for entry in result.entries}
    assert {"院办秘书", "医疗质量管理科", "医务科"} <= roles
    assert result.header_rows == (2,)  # 第 3 行才是字段名


def test_merged_cells_forward_fill(project_root: Path) -> None:
    """合并单元格：医务科行的科室由上一行前向填充而来。"""

    path = project_root / "tests" / "samples" / "inbox" / "2026-W45-院务会" / "REC-001" / "参会岗位表.xlsx"
    result = load_roster(path)
    medical = next(entry for entry in result.entries if entry.role == "医务科")
    assert medical.dept == "医务科"


def test_multi_row_header(tmp_path: Path) -> None:
    """一表多行头：第一行分组标题 + 第二行字段名，字段名行不被当数据。"""

    path = tmp_path / "多行头.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["2026年院务会参会岗位表", None, None, None])
    sheet.append(["岗位信息", "人员信息", "设备信息", "科室信息"])
    sheet.append(["岗位", "参会人", "设备位", "科室"])
    sheet.append(["设备科", "陆则民", "主录", "设备科"])
    workbook.save(path)
    workbook.close()

    result = load_roster(path)
    assert result.header_rows == (1, 2)
    assert [(entry.role, entry.participant, entry.seat, entry.dept) for entry in result.entries] == [
        ("设备科", "陆则民", "主录", "设备科")
    ]


def test_column_aliases(tmp_path: Path) -> None:
    """列名别名：角色/姓名/座位/部门 映射到内部字段。"""

    path = _write_csv(
        tmp_path / "别名.csv",
        "角色,姓名,座位,部门\n护理部,蔺玥,补录,护理部\n",
    )
    result = load_roster(path)
    assert (result.entries[0].role, result.entries[0].participant) == ("护理部", "蔺玥")
    assert (result.entries[0].seat, result.entries[0].dept) == ("补录", "护理部")


def test_gb18030_rare_characters(tmp_path: Path) -> None:
    """GB18030 兜底解码：生僻字不丢。"""

    path = _write_csv(
        tmp_path / "gb18030.csv",
        "岗位,参会人,设备位,科室\n设备科,邵彧,补录,设备科\n护理部,蔺玥,补录,护理部\n",
        encoding="gb18030",
    )
    result = load_roster(path)
    assert result.encoding == "gb18030"
    assert {entry.participant for entry in result.entries} == {"邵彧", "蔺玥"}


def test_dirty_rows_go_to_rejected_tsv_and_empty_roster_rejected(tmp_path: Path) -> None:
    """脏行不静默丢弃：rejected-rows.tsv 行数与 rejected 计数逐行可核。"""

    long_role = "这是一个明显超长的岗位字段".ljust(50, "x")
    body = "\n".join(
        [
            "岗位,参会人,设备位,科室",
            "设备科,邵彧,补录,设备科",
            f"{long_role},无名,补录,设备科",
            "合计,,, ",
            "\ufffd乱码,占位,补录,护理部",
            "护理部,蔺玥,补录,护理部",
            "",
        ]
    )
    path = _write_csv(tmp_path / "脏行.csv", body)
    result = load_roster(path)
    assert [entry.role for entry in result.entries] == ["设备科", "护理部"]
    assert len(result.rejected) == 3
    assert [row.reason for row in result.rejected] == ["岗位字段异常", "汇总或说明行", "编码替换字符"]

    rejected_path = tmp_path / "rejected-rows.tsv"
    written = write_rejected_rows(rejected_path, result.rejected)
    assert written == len(result.rejected)
    assert len(rejected_path.read_text(encoding="utf-8").splitlines()) == written

    empty = _write_csv(tmp_path / "空.csv", "岗位,参会人\n")
    with pytest.raises(RosterError) as excinfo:
        load_roster(empty)
    assert excinfo.value.code == "roster_empty"
