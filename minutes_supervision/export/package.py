"""导出包写盘：一个批次落一套固定文件名的七件套。

七个文件名固定，顺序即清单顺序：``minutes.md`` / ``items.tsv`` /
``transcript.srt`` / ``speakers.csv`` / ``named-terms-pending.tsv`` /
``run-summary.json`` / ``package.json``。院办直接把整个目录带走即可。

单个文件写盘失败不中断：记显式错误码、继续写其余文件，批状态标 ``degraded``；
``package.json`` 记录批号、会议三元键、文件清单与各文件行数。

事项表用固定列宽，中文按显示宽度对齐（一个汉字占两列），数值列右对齐，
依据秒点列用纯文本强调前缀；列宽一律取自设计令牌（layout / tokens），
本模块不写裸色值与裸字号。依赖其他模块的可选数据（说话人、待核表）缺失时
按空但合规的默认内容落盘，不让导出包整个失败。
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import tokens
from ..layout import EXPORT_ITEM_COLUMNS, clause_labels, item_row
from ..models import Item, Meeting, Segment
from ..runsummary import RunSummaryData, build_run_summary
from ..textutil import pad, truncate
from .srt import format_srt, seconds_label

TEMPLATE_DIR = Path(__file__).parent / "templates"

#: 七件套固定文件名（顺序即 package.json 清单顺序）。
PACKAGE_FILENAMES: tuple[str, ...] = (
    "minutes.md",
    "items.tsv",
    "transcript.srt",
    "speakers.csv",
    "named-terms-pending.tsv",
    "run-summary.json",
    "package.json",
)

#: 单个文件写盘失败的显式错误码（记进 package.json / run-summary.json）。
ERR_EXPORT_FILE_WRITE = "export_file_write_failed"

#: 纪要中统一的「经验推断·需人工确认」提示，纪要分节与事项逐条都带。
REVIEW_NOTE = "经验推断·需人工确认"

#: 纯文本导出不用颜色，依据秒点列用前缀强调标记（ANSI 可选，不强依赖）。
EVIDENCE_MARK = "*"

#: 督办事项表列定义：(列名, 显示宽度, 对齐方式)
#: 显示宽度取自设计令牌（design-system/.../tokens.json → column-width.export.items），
#: 数值列右对齐，汉字按两列折算；列定义与终端表同源（layout.py）。
ITEM_COLUMNS: tuple[tuple[str, int, str], ...] = tuple(
    (column.name, column.width, column.align) for column in EXPORT_ITEM_COLUMNS
)

#: speakers.csv 列宽从导出事项表令牌派生，不写裸数字；数值列右对齐。
#: 列名与 transcript/speakers.py 的 SPEAKER_CSV_HEADER 一致。
SPEAKER_COLUMNS: tuple[tuple[str, int, str], ...] = (
    ("说话人编号", tokens.EXPORT_COLUMNS["items"]["owner-role"], tokens.TEXT_ALIGN),
    ("起始时间(ms)", tokens.EXPORT_COLUMNS["items"]["due-date"], tokens.NUMERIC_ALIGN),
    ("结束时间(ms)", tokens.EXPORT_COLUMNS["items"]["due-date"], tokens.NUMERIC_ALIGN),
    ("发言时长(ms)", tokens.EXPORT_COLUMNS["items"]["due-date"], tokens.NUMERIC_ALIGN),
    ("发言时长占比", tokens.EXPORT_COLUMNS["items"]["status"], tokens.NUMERIC_ALIGN),
    ("所在轨", tokens.EXPORT_COLUMNS["items"]["item-text"], tokens.TEXT_ALIGN),
    ("备注", tokens.EXPORT_COLUMNS["items"]["evidence-text"], tokens.TEXT_ALIGN),
)

#: named-terms-pending.tsv 列宽同样从令牌派生；出现次数与秒点是数值列。
#: 列名与 terms/pending.py 的 PENDING_COLUMNS 一致。
PENDING_COLUMNS: tuple[tuple[str, int, str], ...] = (
    ("原词", tokens.EXPORT_COLUMNS["items"]["item-text"], tokens.TEXT_ALIGN),
    ("出现次数", tokens.EXPORT_COLUMNS["items"]["status"], tokens.NUMERIC_ALIGN),
    ("首次出现秒点", tokens.EXPORT_COLUMNS["items"]["evidence-label"], tokens.NUMERIC_ALIGN),
    ("所在轨", tokens.EXPORT_COLUMNS["items"]["owner-role"], tokens.TEXT_ALIGN),
    ("建议候选", tokens.EXPORT_COLUMNS["items"]["due-date"], tokens.TEXT_ALIGN),
    ("处理状态", tokens.EXPORT_COLUMNS["items"]["basis"], tokens.TEXT_ALIGN),
)


def build_item_rows(items: list[Item]) -> list[list[str]]:
    """把内部事项转成事项表的数据行（与终端表同源）。"""

    return [[text for text, _tone in item_row(item)] for item in items]


def render_items_tsv(items: list[Item]) -> str:
    """渲染督办事项表（固定列宽，数值列右对齐，秒点列加强调前缀）。"""

    header = [pad(name, width, tokens.TEXT_ALIGN) for name, width, _ in ITEM_COLUMNS]
    lines = ["\t".join(header)]
    for row in build_item_rows(items):
        cells = []
        for value, (name, width, align) in zip(row, ITEM_COLUMNS):
            if name == "回听秒点":
                value = f"{EVIDENCE_MARK}{value}"
            cells.append(pad(truncate(value, width), width, align))
        lines.append("\t".join(cells))
    return "\n".join(lines) + "\n"


def _section_title(item: Item) -> str:
    return item.topic or "待归类议题"


def build_sections(items: list[Item]) -> list[dict[str, Any]]:
    """按议题把事项分节，节末标出该节由哪位岗位提出并附依据与人工确认提示。"""

    sections: list[dict[str, Any]] = []
    index: dict[str, dict[str, Any]] = {}
    for item in items:
        title = _section_title(item)
        if title not in index:
            section = {
                "title": title,
                "raised_by": "",
                "basis": "",
                "review_note": REVIEW_NOTE,
                "entries": [],
            }
            index[title] = section
            sections.append(section)
        section = index[title]
        section["entries"].append(
            {
                "item_no": item.item_no,
                "item_text": item.item_text,
                "owner_role": item.owner_role or "待指认",
                "due_date": item.due_date or "待确认",
                "evidence_label": seconds_label(item.evidence_start_ms),
                "evidence_text": item.evidence_text,
                "basis": clause_labels(item.basis_clause_ids),
                "review_note": REVIEW_NOTE,
                "status": "需补全" if item.needs_review else "待确认",
                "issues": list(item.issues),
            }
        )
        if not section["raised_by"] and item.owner_role:
            section["raised_by"] = item.owner_role

    for section in sections:
        labels: list[str] = []
        for entry in section["entries"]:
            for label in entry["basis"].split("、"):
                if label and label != "-" and label not in labels:
                    labels.append(label)
        section["basis"] = "、".join(labels) if labels else "无对应条款（需人工核对）"
    return sections


def render_minutes_md(meeting: Meeting, items: list[Item]) -> str:
    """渲染纪要草稿：按议题分节，节末标提出岗位、依据与人工确认提示。"""

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(default=False, default_for_string=False),
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    template = env.get_template("minutes.md.j2")
    header = (
        f"# {meeting.title or meeting.topic or '院务会议纪要（草稿）'}\n\n"
        f"- 会议号：{meeting.meeting_id}　会议日期：{meeting.meeting_date or '待确认'}"
        f"　科室：{meeting.dept_name or meeting.dept_code or '待确认'}\n"
        f"- 批次号：{meeting.batch_id}\n"
        f"- 本稿由录音转写后机器整理生成，**待人工逐条确认后方可交办**；"
        f"制度条款为提示，不是结论。\n\n"
    )
    body = template.render(sections=build_sections(items), review_note=REVIEW_NOTE)
    return header + body


def _render_aligned_csv(columns: tuple[tuple[str, int, str], ...], rows: list[list[Any]]) -> str:
    """按列定义渲染等宽 CSV：单元格按显示宽度补齐，数值列右对齐。"""

    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([pad(name, width) for name, width, _ in columns])
    for row in rows:
        writer.writerow(
            [
                pad(truncate(str(value), width), width, align)
                for value, (_name, width, align) in zip(row, columns)
            ]
        )
    return buffer.getvalue()


def _render_aligned_tsv(columns: tuple[tuple[str, int, str], ...], rows: list[list[Any]]) -> str:
    """按列定义渲染等宽 TSV：单元格按显示宽度补齐，数值列右对齐。"""

    lines = ["\t".join(pad(name, width) for name, width, _ in columns)]
    for row in rows:
        lines.append(
            "\t".join(
                pad(truncate(str(value), width), width, align)
                for value, (_name, width, align) in zip(row, columns)
            )
        )
    return "\n".join(lines) + "\n"


def build_speaker_rows(segments: list[Segment]) -> list[list[str]]:
    """借说话人模块的规范渲染结果取行；模块不可用时返回空行（只落表头）。"""

    try:
        from ..transcript.speakers import build_speakers, render_speakers_csv as _raw_csv
    except ImportError:
        return []
    try:
        raw = _raw_csv(build_speakers(segments))
        reader = csv.reader(io.StringIO(raw))
        next(reader, None)  # 跳过模块自带表头，表头由本模块按令牌补齐
        return [list(row) for row in reader if row]
    except Exception:  # noqa: BLE001 — 可选渲染失败只落空表，不拖垮导出
        return []


def render_speakers_csv(segments: list[Segment], rows: list[list[str]] | None = None) -> str:
    """渲染 speakers.csv（列宽与对齐走令牌）；无数据时仍落固定表头。"""

    speaker_rows = build_speaker_rows(segments) if rows is None else rows
    return _render_aligned_csv(SPEAKER_COLUMNS, speaker_rows)


def build_pending_rows(
    pending_table: Any | None = None,
    pending_rows: list[list[str]] | None = None,
) -> list[list[str]]:
    """把待核表取成数据行：优先显式行，其次待核表对象，都没有则空行。"""

    if pending_rows is not None:
        return [list(row) for row in pending_rows]
    if pending_table is None:
        return []
    entries = getattr(pending_table, "sorted_entries", None)
    if not callable(entries):
        return []
    return [list(entry.to_tsv_row()) for entry in entries()]


def render_pending_tsv(rows: list[list[str]]) -> str:
    """渲染 named-terms-pending.tsv（列宽与对齐走令牌）。"""

    return _render_aligned_tsv(PENDING_COLUMNS, rows)


@dataclass
class FileRecord:
    """一件导出物的落盘结果：行数、状态与错误码。"""

    name: str
    lines: int = 0
    status: str = "ok"
    error_code: str = ""


@dataclass
class PackageResult:
    """导出结果（对外兼容：``directory`` / ``files`` / ``names`` 不变）。"""

    directory: Path
    files: list[Path]
    line_counts: dict[str, int] = field(default_factory=dict)
    error_codes: list[dict[str, str]] = field(default_factory=list)
    degraded: bool = False
    summary: dict[str, Any] = field(default_factory=dict)

    @property
    def names(self) -> list[str]:
        return [path.name for path in self.files]


def _write_file(
    directory: Path,
    name: str,
    text: str,
    records: dict[str, FileRecord],
    written: list[Path],
    summary: RunSummaryData,
) -> None:
    """写一件导出物；失败记错误码并继续，不改其他文件。"""

    path = directory / name
    try:
        path.write_text(text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — 单件失败不中断整包
        detail = f"{type(exc).__name__}: {exc}"
        records[name] = FileRecord(name=name, lines=0, status="failed", error_code=ERR_EXPORT_FILE_WRITE)
        summary.add_error({"code": ERR_EXPORT_FILE_WRITE, "target": name, "detail": detail})
        return
    records[name] = FileRecord(name=name, lines=len(text.splitlines()), status="ok")
    written.append(path)


def write_package(
    out_root: Path,
    meeting: Meeting,
    segments: list[Segment],
    items: list[Item],
    *,
    pending_table: Any | None = None,
    pending_rows: list[list[str]] | None = None,
    drift_rows: list[dict[str, Any]] | None = None,
    error_codes: tuple[str | dict[str, Any], ...] = (),
    degraded: bool = False,
    model_calls: int | None = None,
    elapsed_ms: int = 0,
    summary: RunSummaryData | None = None,
) -> PackageResult:
    """把七件套写到 ``out_root/<batch_id>/``。

    前四个位置参数与原签名完全一致；新增数据全部走可选关键字参数，缺省时
    空但合规，cli.py 与竖切测试不受影响。
    """

    directory = out_root / meeting.batch_id
    directory.mkdir(parents=True, exist_ok=True)

    run_summary = summary or build_run_summary(
        meeting,
        segments,
        items,
        error_codes=error_codes,
        drift_rows=drift_rows,
        degraded=degraded,
        model_calls=model_calls,
        elapsed_ms=elapsed_ms,
    )

    pending = build_pending_rows(pending_table, pending_rows)
    contents: dict[str, str] = {
        "minutes.md": render_minutes_md(meeting, items),
        "items.tsv": render_items_tsv(items),
        "transcript.srt": format_srt(segments),
        "speakers.csv": render_speakers_csv(segments),
        "named-terms-pending.tsv": render_pending_tsv(pending),
    }

    records: dict[str, FileRecord] = {}
    written: list[Path] = []
    for name in PACKAGE_FILENAMES[:5]:
        _write_file(directory, name, contents[name], records, written, run_summary)

    # run-summary.json 与 package.json 需要等前置写盘结果落定后再生成。
    summary_text = json.dumps(run_summary.to_dict(), ensure_ascii=False, indent=2) + "\n"
    _write_file(directory, "run-summary.json", summary_text, records, written, run_summary)

    manifest: dict[str, Any] = {
        "batch_id": meeting.batch_id,
        "meeting_key": {
            "meeting_id": meeting.meeting_id,
            "meeting_date": meeting.meeting_date,
            "dept_code": meeting.dept_code,
        },
        "files": [
            {
                "name": name,
                "lines": records[name].lines if name in records else 0,
                "status": records[name].status if name in records else "ok",
                "error_code": records[name].error_code if name in records else "",
            }
            for name in PACKAGE_FILENAMES[:-1]
        ]
        + [{"name": PACKAGE_FILENAMES[-1], "lines": 0, "status": "ok", "error_code": ""}],
        "degraded": run_summary.degraded,
        "error_codes": run_summary.to_dict()["error_codes"],
        "split_hint": run_summary.split_hint,
    }
    # package.json 自报行数：先占位算一次，再回填（只改数字，不换行数）。
    package_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    manifest["files"][-1]["lines"] = len(package_text.splitlines())
    package_text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    _write_file(directory, "package.json", package_text, records, written, run_summary)

    summary_dict = run_summary.to_dict()
    return PackageResult(
        directory=directory,
        files=written,
        line_counts={name: record.lines for name, record in records.items()},
        error_codes=summary_dict["error_codes"],
        degraded=run_summary.degraded,
        summary=summary_dict,
    )
