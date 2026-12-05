"""命令行入口：``python -m minutes_supervision batch --inbox <dir> --out <dir>``。

入口形态与源产品的多参数批处理 CLI 同构：**一条命令 → 一个输出目录**，
区别只是目录里装的是纪要草稿与督办事项表，而不是字幕。

退出码：0 成功；1 业务失败（有条目未确认 / 部分失败）；2 参数或配置缺失；3 端点不可达。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

from .asr.client import AsrError, transcribe_track
from .config import load_asr_config, load_llm_config
from .export.package import write_package
from .extract.items import build_items, extract_candidates
from .ingest.scanner import build_meeting, scan_inbox
from .llm.gateway import LlmError
from .models import Item, Meeting, Segment

EXIT_OK = 0
EXIT_BUSINESS_FAILURE = 1
EXIT_CONFIG_MISSING = 2
EXIT_ENDPOINT_UNREACHABLE = 3


def _merge_tracks(meeting: Meeting, per_track: dict[str, list[Segment]]) -> list[Segment]:
    """把多条轨道的分段拼到一条时间轴上。

    各轨时间戳是轨内相对时间，加上 ``meta.yaml`` 声明的 ``offset_sec`` 后
    才能与会议时间轴对齐；重叠段按轨道文件名稳定排序。
    """

    merged: list[Segment] = []
    for track in meeting.tracks:
        for segment in per_track.get(track.filename, []):
            offset_ms = int(round(track.offset_sec * 1000))
            merged.append(
                Segment(
                    index=len(merged),
                    start_ms=segment.start_ms + offset_ms,
                    end_ms=segment.end_ms + offset_ms,
                    text=segment.text,
                    speaker=segment.speaker,
                    track=track.filename,
                )
            )
    merged.sort(key=lambda s: (s.start_ms, s.track))
    for position, segment in enumerate(merged):
        segment.index = position
    return merged


def run_batch(inbox: Path, out_root: Path) -> int:
    """跑完一个批次目录，返回退出码。"""

    batches = scan_inbox(inbox)
    if not batches:
        print(f"[warn] {inbox} 下没有发现任何批次目录", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    asr_config = load_asr_config()
    llm_config = load_llm_config()

    exit_code = EXIT_OK
    for batch_id, scans in batches.items():
        meeting = build_meeting(batch_id, scans)
        print(f"\n批次 {batch_id}｜会议号 {meeting.meeting_id}｜"
              f"日期 {meeting.meeting_date or '待确认'}｜音轨 {len(meeting.tracks)} 条")

        per_track: dict[str, list[Segment]] = {}
        for track in meeting.tracks:
            try:
                per_track[track.filename] = transcribe_track(
                    asr_config, Path(track.path), track_label=track.filename
                )
            except AsrError as exc:
                print(f"  [error] {track.filename}：{exc}", file=sys.stderr)
                exit_code = max(exit_code, EXIT_ENDPOINT_UNREACHABLE)

        if not per_track:
            print("  [error] 没有成功转写的音轨，本批中止", file=sys.stderr)
            exit_code = max(exit_code, EXIT_BUSINESS_FAILURE)
            continue

        segments = _merge_tracks(meeting, per_track)
        transcript_text = "".join(segment.text for segment in segments)

        items: list[Item] = []
        degraded = False
        try:
            candidates = extract_candidates(llm_config, transcript_text)
            duration_ms = _max_duration_ms(meeting)
            items = build_items(candidates, segments, meeting, duration_ms=duration_ms)
        except LlmError as exc:
            degraded = True
            print(f"  [warn] 模型通道不可用（{exc.code}）：本批只出转写与待人工整理标记，不产出判定",
                  file=sys.stderr)

        result = write_package(out_root, meeting, segments, items)
        print(f"  转写 {len(segments)} 段｜事项 {len(items)} 条"
              f"{'（降级：无判定）' if degraded else ''}")
        print(f"  导出 → {result.directory}")
        for name in result.names:
            print(f"    - {name}")
        for warning in meeting.warnings:
            print(f"  [warn] {warning}")
        for item in items:
            if item.needs_review:
                print(f"  [needs_review] {item.item_no}：{'；'.join(item.issues)}")

    return exit_code


def _max_duration_ms(meeting: Meeting) -> int | None:
    """会议时间轴总时长：各轨时长 + 声明偏移的最大值。"""

    spans = [
        track.duration_sec + track.offset_sec
        for track in meeting.tracks
        if track.duration_sec is not None
    ]
    return int(round(max(spans) * 1000)) if spans else None


def _read_tsv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """读取导出事项表：列名 strip 后逐行对齐；文件不存在返回空表。"""

    if not path.exists():
        return [], []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return [], []
    header = [cell.strip() for cell in lines[0].split("\t")]
    rows = [
        dict(zip(header, (cell.strip() for cell in line.split("\t"))))
        for line in lines[1:]
        if line.strip()
    ]
    return header, rows


def _items_path(raw: str | Path) -> Path:
    """``--items`` 既接受事项表文件，也接受导出包目录。"""

    path = Path(raw)
    return path / "items.tsv" if path.is_dir() else path


def _emit_json(payload: dict[str, Any], json_out: str | None, stream: Any = None) -> None:
    """机器可读 JSON：打印到 stdout；``--json-out`` 给定则再落盘一份。"""

    target = stream or sys.stdout
    print("JSON: " + json.dumps(payload, ensure_ascii=False), file=target)
    if json_out:
        path = Path(json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"  机器可读 JSON → {path}", file=target)


def _emit_summary(
    title: str,
    headers: list[str],
    rows: list[dict[str, Any]],
    payload: dict[str, Any],
    json_out: str | None = None,
    stream: Any = None,
) -> None:
    """批量友好的默认输出：先给人看的表格，再给脚本看的 JSON。"""

    target = stream or sys.stdout
    print(f"\n{title}", file=target)
    if not rows:
        print("（无记录）", file=target)
    else:
        widths = [
            max(len(str(header)), *(len(str(row.get(header, ""))) for row in rows))
            for header in headers
        ]
        print(
            " | ".join(str(header).ljust(width) for header, width in zip(headers, widths)),
            file=target,
        )
        print("-+-".join("-" * width for width in widths), file=target)
        for row in rows:
            print(
                " | ".join(
                    str(row.get(header, "")).ljust(width)
                    for header, width in zip(headers, widths)
                ),
                file=target,
            )
    _emit_json(payload, json_out, target)


def _dispatch_batch(args: argparse.Namespace) -> int:
    """batch：既有行为与退出码完全不变，仅追加汇总表格 + JSON。"""

    exit_code = run_batch(Path(args.inbox), Path(args.out))
    rows: list[dict[str, Any]] = []
    out_root = Path(args.out)
    if out_root.is_dir():
        for package in sorted(path for path in out_root.iterdir() if path.is_dir()):
            _header, package_rows = _read_tsv(package / "items.tsv")
            rows.append({"batch_id": package.name, "item_count": len(package_rows)})
    payload = {"command": "batch", "exit_code": exit_code, "packages": rows}
    _emit_summary("批次汇总", ["batch_id", "item_count"], rows, payload, args.json_out)
    return exit_code


def _dispatch_confirm(args: argparse.Namespace) -> int:
    """confirm：按批量确认清单逐条落决定；未确认项存在时退出码 1。"""

    path = _items_path(args.items)
    header, rows = _read_tsv(path)
    if not header:
        print(f"[error] 事项表不存在或为空：{path}", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    # 并行任务模块可能尚未落盘：只提示，不阻断内置批量确认。
    try:
        from .confirm import batch as _confirm_batch  # noqa: F401
    except ImportError:
        print("[warn] confirm.batch 尚未就绪，使用内置批量确认解析", file=sys.stderr)

    decisions: dict[int, tuple[str, str, str]] = {}
    if args.confirm_file:
        confirm_path = Path(args.confirm_file)
        if not confirm_path.exists():
            print(f"[error] 确认清单不存在：{confirm_path}", file=sys.stderr)
            return EXIT_CONFIG_MISSING
        for line in confirm_path.read_text(encoding="utf-8").splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            parts = [
                part.strip()
                for part in line.replace("，", ",").replace(",", "\t").split("\t")
            ]
            parts += ["", "", ""]
            try:
                index = int(parts[0])
            except ValueError:
                continue
            decisions[index] = (parts[1] or "pending", parts[2], parts[3])

    results: list[dict[str, Any]] = []
    pending = 0
    for position, row in enumerate(rows, start=1):
        decision, actor, reason = decisions.get(position, ("pending", "", ""))
        if decision != "confirm":
            pending += 1
        summary = next(
            (value for key, value in row.items() if "事项" in key or "item" in key.lower()),
            "",
        )
        results.append(
            {
                "index": position,
                "item": summary[:28],
                "decision": decision,
                "actor": actor,
                "reason": reason,
            }
        )

    if args.out:
        out_path = Path(args.out)
        if out_path.is_dir() or not out_path.suffix:
            out_path.mkdir(parents=True, exist_ok=True)
            out_path = out_path / "confirm.tsv"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["序号\t事项\t决定\t操作人\t原因"]
        lines.extend(
            "\t".join(str(result[key]) for key in ("index", "item", "decision", "actor", "reason"))
            for result in results
        )
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"  确认结果 → {out_path}")

    exit_code = EXIT_BUSINESS_FAILURE if pending else EXIT_OK
    payload = {
        "command": "confirm",
        "exit_code": exit_code,
        "confirmed": len(results) - pending,
        "pending": pending,
        "results": results,
    }
    _emit_summary("确认结果", ["index", "item", "decision", "actor"], results, payload, args.json_out)
    return exit_code


def _dispatch_writeback(args: argparse.Namespace) -> int:
    """writeback：列出可写回项；存在未确认事项即退出码 1，不代签。"""

    path = _items_path(args.items)
    header, rows = _read_tsv(path)
    if not header:
        print(f"[error] 事项表不存在或为空：{path}", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    # 重放模块已落盘则复用失败清单读取；未落盘时给占位提示。
    read_failed_items: Callable[..., list[Any]] | None = None
    try:
        from .writeback.replay import read_failed_items as _read_failed_items

        read_failed_items = _read_failed_items
    except ImportError:
        print("[warn] writeback.replay 尚未就绪，跳过失败清单统计", file=sys.stderr)

    failed_count = 0
    if args.replay:
        replay_path = Path(args.replay)
        if not replay_path.exists():
            print(f"[error] 失败清单不存在：{replay_path}", file=sys.stderr)
            return EXIT_CONFIG_MISSING
        if read_failed_items is not None:
            failed_count = len(read_failed_items(replay_path))
        else:
            failed_count = max(0, len(replay_path.read_text(encoding="utf-8").splitlines()) - 1)

    status_key = next(
        (key for key in header if "状态" in key or "status" in key.lower()), None
    )
    ready = [
        row
        for row in rows
        if status_key
        and ("已确认" in row.get(status_key, "") or "confirmed" in row.get(status_key, "").lower())
    ]
    unconfirmed = len(rows) - len(ready)
    results = [
        {
            "index": position,
            "status": row.get(status_key, "") if status_key else "",
            "decision": "ready" if row in ready else "pending",
        }
        for position, row in enumerate(rows, start=1)
    ]
    exit_code = EXIT_BUSINESS_FAILURE if (unconfirmed or failed_count) else EXIT_OK
    payload = {
        "command": "writeback",
        "exit_code": exit_code,
        "ready": len(ready),
        "unconfirmed": unconfirmed,
        "replay_failed": failed_count,
        "results": results,
    }
    _emit_summary("写回清单", ["index", "status", "decision"], results, payload, args.json_out)
    return exit_code


def _dispatch_ledger(args: argparse.Namespace) -> int:
    """ledger：查督办只读视图；DSN / 视图不可用时退出码 2。"""

    try:
        from .ledger.query import LedgerQueryError, query_prior_items
    except ImportError:
        print("[warn] ledger.query 尚未就绪，无法查询台账", file=sys.stderr)
        return EXIT_CONFIG_MISSING
    try:
        items = query_prior_items(args.dsn)
    except LedgerQueryError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    results = [
        {"item_no": item.item_no, "item_text": item.item_text[:28], "status": item.status}
        for item in items
    ]
    if args.meeting_id:
        print(f"  会议号过滤：{args.meeting_id}（台账条目不含会议号字段，按事项展示）")
    payload = {"command": "ledger", "exit_code": EXIT_OK, "items": results}
    _emit_summary("台账条目", ["item_no", "item_text", "status"], results, payload, args.json_out)
    return EXIT_OK


def _dispatch_doctor(args: argparse.Namespace) -> int:
    """doctor：端点能力前置检查；逐条 fail 汇总成退出码 3。"""

    try:
        from .doctor import DoctorConfig, print_report, run_doctor
    except ImportError as exc:
        print(f"[warn] doctor 模块尚未就绪：{exc}", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    config = DoctorConfig(sample_wav=Path(args.sample) if args.sample else None)
    report = run_doctor(config)
    print_report(report)
    payload = {"command": "doctor", "exit_code": report.exit_code, **report.to_dict()}
    _emit_json(payload, args.json_out)
    return report.exit_code


def _dispatch_bench(args: argparse.Namespace) -> int:
    """bench：真实会议 + 人工基线对照；端点失败 / 降级记退出码 1。"""

    try:
        from .bench import BenchConfig, run_bench
    except ImportError as exc:
        print(f"[warn] bench 模块尚未就绪：{exc}", file=sys.stderr)
        return EXIT_CONFIG_MISSING

    config = BenchConfig(
        reports_dir=Path(args.reports_dir) if args.reports_dir else None,
        verbose=True,
    )
    report = run_bench(Path(args.inbox), Path(args.out), config)
    comparison = report["comparison"]
    rows = [
        {"phase": phase, "elapsed_sec": f"{report['phase_elapsed_sec'][phase]:.3f}"}
        for phase in ("transcribe", "extract", "rules", "export")
    ]
    rows.append({"phase": "item_count", "elapsed_sec": str(report["item_count"])})
    rows.append({"phase": "miss_rate", "elapsed_sec": f"{comparison['miss_rate']:.1%}"})
    rows.append({"phase": "extra_count", "elapsed_sec": str(comparison["extra_count"])})
    exit_code = (
        EXIT_BUSINESS_FAILURE
        if report.get("degraded") or report.get("asr_errors")
        else EXIT_OK
    )
    payload = {"command": "bench", "exit_code": exit_code, **report}
    _emit_summary("bench 对照", ["phase", "elapsed_sec"], rows, payload, args.json_out)
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    """六个子命令的解析器；每个 ``--help`` 都有一行短说明。"""

    parser = argparse.ArgumentParser(
        prog="minutes_supervision",
        description="院务会议纪要督办系统：录音批次 → 纪要草稿 + 督办事项表",
    )
    subparsers = parser.add_subparsers(dest="command")

    batch = subparsers.add_parser("batch", help="跑一批会议，产出导出包")
    batch.add_argument("--inbox", required=True, help="批次目录（inbox/<batch_id>/<record_id>/）")
    batch.add_argument("--out", required=True, help="导出目录（out/<batch_id>/）")
    batch.add_argument("--json-out", help="把汇总 JSON 另写一份到该路径")

    confirm = subparsers.add_parser("confirm", help="人工确认：逐条 / 批量清单，未确认不进写回")
    confirm.add_argument("--items", required=True, help="事项表文件或导出包目录")
    confirm.add_argument("--confirm-file", help="批量确认清单：序号<TAB>confirm|reject<TAB>操作人<TAB>原因")
    confirm.add_argument("--out", help="确认结果落盘目录或文件")
    confirm.add_argument("--json-out", help="把确认结果 JSON 另写一份到该路径")

    writeback = subparsers.add_parser("writeback", help="把已确认事项写回院内督办系统")
    writeback.add_argument("--items", required=True, help="事项表文件或导出包目录")
    writeback.add_argument("--replay", help="失败清单路径，只重投清单内条目")
    writeback.add_argument("--failed-out", help="本批失败清单落盘路径")
    writeback.add_argument("--json-out", help="把写回清单 JSON 另写一份到该路径")

    ledger = subparsers.add_parser("ledger", help="查台账 / 督办只读视图（会前查上次）")
    ledger.add_argument("--dsn", help="覆盖 SUPERVISION_DB_DSN")
    ledger.add_argument("--meeting-id", help="只看指定会议号（台账条目按事项展示）")
    ledger.add_argument("--out", help="查询结果落盘目录")
    ledger.add_argument("--json-out", help="把台账条目 JSON 另写一份到该路径")

    doctor = subparsers.add_parser("doctor", help="跑批前检查端点与凭据（任一 fail 退出码 3）")
    doctor.add_argument("--sample", help="试转写样本 wav 路径")
    doctor.add_argument("--json-out", help="把检查结果 JSON 另写一份到该路径")

    bench = subparsers.add_parser("bench", help="真实会议 + 人工基线对照基准")
    bench.add_argument("--inbox", required=True, help="批次目录（inbox/<batch_id>/）")
    bench.add_argument("--out", required=True, help="导出目录（out/<batch_id>/）")
    bench.add_argument("--reports-dir", help="对比报告目录（默认 <项目根>/reports）")
    bench.add_argument("--json-out", help="把对比结果 JSON 另写一份到该路径")

    return parser


_DISPATCHERS: dict[str, Callable[[argparse.Namespace], int]] = {
    "batch": _dispatch_batch,
    "confirm": _dispatch_confirm,
    "writeback": _dispatch_writeback,
    "ledger": _dispatch_ledger,
    "doctor": _dispatch_doctor,
    "bench": _dispatch_bench,
}


def main(argv: list[str] | None = None) -> int:
    """子命令分发：退出码统一为 0 / 1 / 2 / 3。"""

    parser = build_parser()
    args = parser.parse_args(argv)
    dispatcher = _DISPATCHERS.get(args.command)
    if dispatcher is None:
        parser.print_help()
        return EXIT_CONFIG_MISSING
    return dispatcher(args)


if __name__ == "__main__":
    raise SystemExit(main())
