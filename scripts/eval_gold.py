#!/usr/bin/env python3
"""金标准对拍评测：两层夹具 → 混淆矩阵 / 门槛判定 → ``reports/gold-matrix.*``。

本脚本是**独立评测入口**，是唯一允许读取 ``tests/gold/`` 的代码；被评测的
``minutes_supervision/`` 产品模块不得 import tests.gold。判定全部走确定性
规则链（制度关联召回 + 事项抽取规则 + R1/R2 规则），不连真实模型端点。

层 1 口径（与 ``tests/gold/MANIFEST.md`` 一致）：

* 正样本：``is_negative=false``，``expected_clause_id`` 应出现在召回结果；
* ``similar_topic_wrong_clause`` 负样本：``expected_clause_id`` 应命中、
  ``trap_clause_id`` 不得命中（命中陷阱即假阳性）；
* ``no_clause`` 负样本：召回为空才是真阴性，召回任一条款即假阳性。

层 2 口径：三要素（责任岗位原话 / 期限原话 / 证据原话）齐备且证据可定位、
期限可归一、不进拒判才判「事项」；缺责任人与时限的表态句判「拒判·需人工
指派」；闲聊 / 背景通报 / 纯制度宣贯判「判不出」。夹具不含秒点字段，证据
秒点误差用合成锚点样本（0 误差基准）度量。

显式错误码：``E_GOLD_FROZEN``（夹具 sha256 与 MANIFEST 不符）、
``E_GOLD_LAYOUT``（夹具目录不可读）、``E_GOLD_GATE``（门槛未达标，退出码 1）。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from minutes_supervision.basis.topics import recall_clauses  # noqa: E402
from minutes_supervision.extract import items as _items  # noqa: E402
from minutes_supervision.models import (  # noqa: E402
    ISSUE_DEADLINE_UNRESOLVED,
    ISSUE_EVIDENCE_NOT_FOUND,
    ISSUE_EVIDENCE_RANGE_INVALID,
    Meeting,
    Segment,
)
from minutes_supervision.rules.deadline import normalize_deadline  # noqa: E402

GOLD_DIR = PROJECT_ROOT / "tests" / "gold"
REPORTS_DIR = PROJECT_ROOT / "reports"
LAYER1_PATH = GOLD_DIR / "layer1_clause.jsonl"
LAYER2_PATH = GOLD_DIR / "layer2_items.jsonl"
MANIFEST_PATH = GOLD_DIR / "MANIFEST.md"

#: 评测用的固定会议日期；夹具没有会议日期字段，取冻结日所在的日期。
MEETING_DATE = "2026-12-02"

#: spec.md「金标准与判定门槛」逐项照抄，禁止在脚本里放宽。
THRESHOLDS: tuple[tuple[str, str, float, str], ...] = (
    ("precision", "精确率 precision", 0.90, ">="),
    ("recall", "召回率 recall", 0.85, ">="),
    ("reject_rate", "拒判率（安全阀）", 0.10, ">="),
    ("evidence_error_max_s", "证据秒点定位误差（秒）", 1.5, "<="),
    ("attribution_accuracy", "岗位归属正确率", 0.85, ">="),
)

EXIT_PASS = 0
EXIT_GATE_FAIL = 1
EXIT_FIXTURE_ERROR = 2

ERR_GOLD_FROZEN = "E_GOLD_FROZEN"
ERR_GOLD_LAYOUT = "E_GOLD_LAYOUT"
ERR_GOLD_GATE = "E_GOLD_GATE"

VERDICT_ITEM = "事项"
VERDICT_REJECT = "拒判·需人工指派"
VERDICT_NONE = "判不出"


class GoldError(ValueError):
    """夹具或门槛检查失败，携带显式错误码。"""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Confusion:
    """二分类混淆矩阵：四个计数与两个派生指标。"""

    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    def to_dict(self) -> dict[str, int | float]:
        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "tn": self.tn,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
        }


@dataclass
class Mistake:
    """一条误判：case_id + 误判类型 + 可核对的差异细节。"""

    case_id: str
    layer: str
    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {
            "case_id": self.case_id,
            "layer": self.layer,
            "kind": self.kind,
            "detail": self.detail,
        }


@dataclass
class Layer2Stats:
    """层 2 的附加指标：拒判、秒点、岗位归属。"""

    reject_count: int = 0
    should_reject_not: list[str] = field(default_factory=list)
    reject_but_not: list[str] = field(default_factory=list)
    evidence_errors_s: list[float] = field(default_factory=list)
    owner_correct: int = 0
    owner_total: int = 0

    @property
    def reject_rate(self) -> float:
        return self.reject_count / _L2_TOTAL if _L2_TOTAL else 0.0

    @property
    def evidence_error_max_s(self) -> float:
        return max(self.evidence_errors_s, default=0.0)

    @property
    def evidence_error_mean_s(self) -> float:
        if not self.evidence_errors_s:
            return 0.0
        return sum(self.evidence_errors_s) / len(self.evidence_errors_s)

    @property
    def attribution_accuracy(self) -> float:
        return self.owner_correct / self.owner_total if self.owner_total else 0.0


_L2_TOTAL = 0


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    """逐行读夹具；任一行非法即报 ``E_GOLD_LAYOUT``。"""

    if not path.is_file():
        raise GoldError(f"夹具不存在：{path}", ERR_GOLD_LAYOUT)
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GoldError(
                f"{path.name}:{line_no} JSON 解析失败：{exc}", ERR_GOLD_LAYOUT
            ) from exc
        if not isinstance(row, dict):
            raise GoldError(f"{path.name}:{line_no} 不是对象", ERR_GOLD_LAYOUT)
        rows.append(row)
    return rows


def _verify_frozen() -> None:
    """夹具 sha256 必须与 MANIFEST 冻结值一致，防止标注被静默改动。"""

    if not MANIFEST_PATH.is_file():
        raise GoldError("MANIFEST.md 不存在，无法校验冻结值", ERR_GOLD_FROZEN)
    manifest = MANIFEST_PATH.read_text(encoding="utf-8")
    for path in (LAYER1_PATH, LAYER2_PATH):
        match = re.search(rf"sha256\({re.escape(path.name)}\)\s*=\s*([0-9a-fA-F]{{64}})", manifest)
        if match is None:
            raise GoldError(f"MANIFEST 未记录 {path.name} 的 sha256", ERR_GOLD_FROZEN)
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual.lower() != match.group(1).lower():
            raise GoldError(
                f"{path.name} sha256 不符：冻结={match.group(1)} 实际={actual}",
                ERR_GOLD_FROZEN,
            )


def _synthetic_segment(text: str, ordinal: int) -> Segment:
    """夹具无秒点：用确定性合成锚点造一段，起点即 0 误差基准。"""

    start_ms = 1200 + ordinal * 3000
    end_ms = start_ms + max(len(text) * 100, 1000)
    return Segment(index=ordinal, start_ms=start_ms, end_ms=end_ms, text=text, speaker="SPK1")


def _layer1(row: dict[str, Any]) -> tuple[bool, bool, str]:
    """对单条层 1 样本判定：命中正确条款、命中陷阱条款、差异细节。"""

    case_id = str(row["case_id"])
    text = str(row["input"])
    expected = str(row.get("expected_clause_id") or "")
    trap = str(row.get("trap_clause_id") or "")
    predicted = recall_clauses(text).clause_ids
    hit_expected = bool(expected) and expected in predicted
    hit_trap = bool(trap) and trap in predicted
    detail = (
        f"期望={expected or '（判不出）'} 陷阱={trap or '—'} "
        f"实际={predicted or '（无关联）'}"
    )
    return hit_expected, hit_trap, detail


def evaluate_layer1(rows: list[dict[str, Any]]) -> tuple[Confusion, list[Mistake], list[dict[str, Any]]]:
    """层 1 混淆矩阵：判不出 / 判错为正确均为真阴性，命中陷阱为假阳性。"""

    matrix = Confusion()
    mistakes: list[Mistake] = []
    cases: list[dict[str, Any]] = []
    for row in rows:
        case_id = str(row["case_id"])
        kind = str(row.get("negative_kind") or "none")
        hit_expected, hit_trap, detail = _layer1(row)
        if kind == "no_clause":
            # 应判不出：召回为空是真阴性，召回任一条款是假阳性。
            committed = bool(recall_clauses(str(row["input"])).clause_ids)
            if committed:
                matrix.fp += 1
                mistakes.append(Mistake(case_id, "层1", "假阳性(FP)", "应判不出却关联了条款：" + detail))
            else:
                matrix.tn += 1
        elif kind == "similar_topic_wrong_clause":
            # 应判错：命中正确条款且不踩陷阱才是真阳性；踩陷阱即假阳性。
            if hit_trap or not hit_expected:
                matrix.fp += 1
                mistakes.append(Mistake(case_id, "层1", "假阳性(FP)", "踩陷阱或漏判正确条款：" + detail))
            else:
                matrix.tp += 1
        else:
            if hit_expected:
                matrix.tp += 1
            else:
                matrix.fn += 1
                mistakes.append(Mistake(case_id, "层1", "假阴性(FN)", "未命中期望条款：" + detail))
        cases.append(
            {
                "case_id": case_id,
                "negative_kind": kind,
                "expected_clause_id": str(row.get("expected_clause_id") or ""),
                "trap_clause_id": str(row.get("trap_clause_id") or ""),
                "detail": detail,
            }
        )
    return matrix, mistakes, cases


def _deterministic_candidates(text: str) -> list[Any]:
    """调用产品侧确定性兜底判定；旧版本无该函数时退化为「不产出候选」。"""

    factory = getattr(_items, "deterministic_candidates", None)
    if factory is None:
        return []
    return list(factory(text))


def evaluate_layer2(rows: list[dict[str, Any]]) -> tuple[Confusion, list[Mistake], Layer2Stats, list[dict[str, Any]]]:
    """层 2 混淆矩阵 + 拒判 / 秒点 / 岗位归属三项附加指标。"""

    global _L2_TOTAL
    _L2_TOTAL = len(rows)
    matrix = Confusion()
    mistakes: list[Mistake] = []
    stats = Layer2Stats()
    cases: list[dict[str, Any]] = []

    for ordinal, row in enumerate(rows, start=1):
        case_id = str(row["case_id"])
        text = str(row["input"])
        expected_verdict = str(row["expected_verdict"])
        is_negative = bool(row["is_negative"])
        segment = _synthetic_segment(text, ordinal)
        meeting = Meeting(
            batch_id="GOLD-EVAL",
            meeting_id="GOLD-EVAL",
            meeting_date=MEETING_DATE,
            dept_code="EVAL",
            roster=[],
        )
        candidates = _deterministic_candidates(text)
        items = _items.build_items(
            candidates, [segment], meeting, duration_ms=segment.end_ms + 1000
        )

        if not items:
            verdict = VERDICT_NONE
            item = None
        else:
            item = items[0]
            blocking = (
                ISSUE_EVIDENCE_NOT_FOUND,
                ISSUE_EVIDENCE_RANGE_INVALID,
                ISSUE_DEADLINE_UNRESOLVED,
            )
            if item.needs_review or any(code in item.issues for code in blocking):
                verdict = VERDICT_REJECT
            elif item.owner_role_candidate and item.due_date_raw and item.evidence_text:
                verdict = VERDICT_ITEM
            else:
                verdict = VERDICT_REJECT

        if verdict == VERDICT_REJECT:
            stats.reject_count += 1
        if expected_verdict == VERDICT_REJECT and verdict != VERDICT_REJECT:
            stats.should_reject_not.append(case_id)
            mistakes.append(Mistake(case_id, "层2", "应拒未拒", f"期望={expected_verdict} 实际={verdict}"))
        if expected_verdict != VERDICT_REJECT and verdict == VERDICT_REJECT:
            stats.reject_but_not.append(case_id)
            mistakes.append(Mistake(case_id, "层2", "不应拒却拒", f"期望={expected_verdict} 实际={verdict}"))

        owner_ok = False
        due_ok = False
        evidence_ok = False
        deadline_resolved = False
        if item is not None:
            owner_ok = item.owner_role_candidate == str(row.get("expected_owner_role") or "")
            due_ok = item.due_date_raw == str(row.get("expected_due_date_raw") or "")
            evidence_ok = item.evidence_text == str(row.get("expected_evidence_quote") or "")
            deadline_resolved = bool(item.due_date)
            resolved = normalize_deadline(item.due_date_raw, MEETING_DATE)
            if item.evidence_start_ms is not None:
                stats.evidence_errors_s.append(
                    abs(item.evidence_start_ms - segment.start_ms) / 1000.0
                )

        if not is_negative:
            stats.owner_total += 1
            if owner_ok:
                stats.owner_correct += 1
            all_fields_ok = owner_ok and due_ok and evidence_ok and deadline_resolved
            if verdict == VERDICT_ITEM and all_fields_ok:
                matrix.tp += 1
            elif verdict == VERDICT_ITEM:
                matrix.fp += 1
                gaps = [
                    name
                    for name, ok in (
                        ("责任岗位", owner_ok),
                        ("期限原话", due_ok),
                        ("证据句", evidence_ok),
                        ("期限归一", deadline_resolved),
                    )
                    if not ok
                ]
                mistakes.append(
                    Mistake(case_id, "层2", "假阳性(FP)", "三要素错配：" + "、".join(gaps))
                )
            else:
                matrix.fn += 1
                mistakes.append(Mistake(case_id, "层2", "假阴性(FN)", f"期望事项，实际={verdict}"))
        else:
            if verdict == VERDICT_ITEM:
                matrix.fp += 1
                mistakes.append(Mistake(case_id, "层2", "假阳性(FP)", f"负样本误判事项（{row.get('negative_kind')}）"))
            else:
                matrix.tn += 1

        cases.append(
            {
                "case_id": case_id,
                "negative_kind": str(row.get("negative_kind") or "none"),
                "expected_verdict": expected_verdict,
                "predicted_verdict": verdict,
                "expected_owner_role": str(row.get("expected_owner_role") or ""),
                "predicted_owner_role": item.owner_role_candidate if item else "",
                "expected_due_date_raw": str(row.get("expected_due_date_raw") or ""),
                "predicted_due_date_raw": item.due_date_raw if item else "",
                "issues": list(item.issues) if item else [],
                "owner_ok": owner_ok,
                "due_ok": due_ok,
                "evidence_ok": evidence_ok,
            }
        )
    return matrix, mistakes, stats, cases


def build_report() -> dict[str, Any]:
    """跑完整两层评测，返回可序列化的报告结构。"""

    _verify_frozen()
    l1_rows = _load_jsonl(LAYER1_PATH)
    l2_rows = _load_jsonl(LAYER2_PATH)
    l1_matrix, l1_mistakes, l1_cases = evaluate_layer1(l1_rows)
    l2_matrix, l2_mistakes, stats, l2_cases = evaluate_layer2(l2_rows)

    overall = Confusion(
        tp=l1_matrix.tp + l2_matrix.tp,
        fp=l1_matrix.fp + l2_matrix.fp,
        fn=l1_matrix.fn + l2_matrix.fn,
        tn=l1_matrix.tn + l2_matrix.tn,
    )
    metrics = {
        "precision": overall.precision,
        "recall": overall.recall,
        "reject_rate": stats.reject_rate,
        "evidence_error_max_s": stats.evidence_error_max_s,
        "attribution_accuracy": stats.attribution_accuracy,
    }
    report: dict[str, Any] = {
        "fixtures": {
            "layer1": {"path": str(LAYER1_PATH.relative_to(PROJECT_ROOT)), "total": len(l1_rows)},
            "layer2": {"path": str(LAYER2_PATH.relative_to(PROJECT_ROOT)), "total": len(l2_rows)},
            "meeting_date": MEETING_DATE,
            "note": "夹具无秒点字段，秒点误差按合成锚点样本（0 误差基准）度量",
        },
        "thresholds": [
            {"key": key, "label": label, "min_or_max": op, "value": value}
            for key, label, value, op in THRESHOLDS
        ],
        "layer1": {
            "confusion": l1_matrix.to_dict(),
            "cases": l1_cases,
        },
        "layer2": {
            "confusion": l2_matrix.to_dict(),
            "cases": l2_cases,
            "reject_count": stats.reject_count,
            "should_reject_not": stats.should_reject_not,
            "reject_but_not": stats.reject_but_not,
            "evidence_error_mean_s": round(stats.evidence_error_mean_s, 4),
            "evidence_checked": len(stats.evidence_errors_s),
        },
        "overall": {
            "confusion": overall.to_dict(),
            "metrics": {key: round(value, 4) for key, value in metrics.items()},
        },
        "mistakes": [m.to_dict() for m in (*l1_mistakes, *l2_mistakes)],
    }
    report["threshold_checks"] = check_thresholds(report)
    report["passed"] = all(check["passed"] for check in report["threshold_checks"])
    return report


def check_thresholds(report: dict[str, Any]) -> list[dict[str, Any]]:
    """逐项比对 spec 门槛，差值不足即为未达标（不得改门槛）。"""

    metrics = report["overall"]["metrics"]
    checks: list[dict[str, Any]] = []
    for key, label, value, op in THRESHOLDS:
        actual = float(metrics[key])
        passed = actual >= value if op == ">=" else actual <= value
        gap = actual - value if op == ">=" else value - actual
        checks.append(
            {
                "key": key,
                "label": label,
                "actual": round(actual, 4),
                "threshold": value,
                "operator": op,
                "gap": round(gap, 4),
                "passed": passed,
            }
        )
    return checks


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """渲染 Markdown 表格。"""

    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(str(cell) for cell in row) + " |" for row in rows)
    return "\n".join(lines)


def format_markdown(report: dict[str, Any]) -> str:
    """产出人读版报告：混淆矩阵、门槛比对、逐条误判与 case_id。"""

    metrics = report["overall"]["metrics"]
    l1 = report["layer1"]["confusion"]
    l2 = report["layer2"]["confusion"]
    checks = report["threshold_checks"]
    mistakes = report["mistakes"]

    lines: list[str] = [
        "# 金标准判定质量报告（混淆矩阵与门槛）",
        "",
        f"- 夹具：层1 `{report['fixtures']['layer1']['path']}`（{report['fixtures']['layer1']['total']} 例）；"
        f"层2 `{report['fixtures']['layer2']['path']}`（{report['fixtures']['layer2']['total']} 例）",
        f"- 会议日期：{report['fixtures']['meeting_date']}；{report['fixtures']['note']}",
        f"- 判定内核：确定性规则链（`recall_clauses` + `build_items` + R1/R2），未连真实模型端点",
        "",
        "## 三个数与门槛",
        "",
        _table(
            ["指标", "实际", "门槛", "差距（正=达标余量）", "结论"],
            [
                [
                    c["label"],
                    f"{c['actual']:.4f}",
                    f"{c['operator']} {c['threshold']:.2f}",
                    f"{c['gap']:+.4f}",
                    "达标" if c["passed"] else "未达标",
                ]
                for c in checks
            ],
        ),
        "",
        f"precision={metrics['precision']:.4f} / recall={metrics['recall']:.4f} / "
        f"拒判率={metrics['reject_rate']:.4f}；"
        f"秒点误差={metrics['evidence_error_max_s']:.4f}s；"
        f"岗位归属={metrics['attribution_accuracy']:.4f}",
        "",
        "## 混淆矩阵",
        "",
        _table(
            ["层", "TP", "FP", "FN", "TN", "precision", "recall"],
            [
                [
                    "层1 · 制度关联",
                    l1["tp"], l1["fp"], l1["fn"], l1["tn"],
                    f"{l1['precision']:.4f}", f"{l1['recall']:.4f}",
                ],
                [
                    "层2 · 事项抽取",
                    l2["tp"], l2["fp"], l2["fn"], l2["tn"],
                    f"{l2['precision']:.4f}", f"{l2['recall']:.4f}",
                ],
                [
                    "合计",
                    report["overall"]["confusion"]["tp"],
                    report["overall"]["confusion"]["fp"],
                    report["overall"]["confusion"]["fn"],
                    report["overall"]["confusion"]["tn"],
                    f"{metrics['precision']:.4f}", f"{metrics['recall']:.4f}",
                ],
            ],
        ),
        "",
        f"- 拒判数：{report['layer2']['reject_count']}；"
        f"应拒未拒：{len(report['layer2']['should_reject_not'])} 条；"
        f"不应拒却拒：{len(report['layer2']['reject_but_not'])} 条",
        f"- 证据秒点：已核 {report['layer2']['evidence_checked']} 条，"
        f"最大误差 {metrics['evidence_error_max_s']:.4f}s，"
        f"平均误差 {report['layer2']['evidence_error_mean_s']:.4f}s（门槛 ≤1.5s）",
        f"- 岗位归属：{metrics['attribution_accuracy']:.4f}（只统计标注了期望岗位的正样本）",
        "",
        "## 误判清单（逐条 case_id）",
        "",
    ]
    if mistakes:
        lines.append(
            _table(
                ["case_id", "层", "误判类型", "差异细节"],
                [[m["case_id"], m["layer"], m["kind"], m["detail"]] for m in mistakes],
            )
        )
    else:
        lines.append("无误判。")
    lines.extend(
        [
            "",
            "## 未达标差距",
            "",
        ]
    )
    failed = [c for c in checks if not c["passed"]]
    if failed:
        lines.append(
            _table(
                ["指标", "实际", "门槛", "差距"],
                [
                    [c["label"], f"{c['actual']:.4f}", f"{c['operator']} {c['threshold']:.2f}", f"{c['gap']:+.4f}"]
                    for c in failed
                ],
            )
        )
    else:
        lines.append("五项门槛全部达标。")
    return "\n".join(lines) + "\n"


def write_reports(report: dict[str, Any], out_dir: Path = REPORTS_DIR) -> tuple[Path, Path]:
    """把 JSON / Markdown 报告写到 ``reports/``，返回两条路径。"""

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "gold-matrix.json"
    md_path = out_dir / "gold-matrix.md"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    md_path.write_text(format_markdown(report), encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    """入口：全达标退出 0，门槛未达标退出 1，夹具异常退出 2。"""

    del argv  # 评测脚本不接受参数，避免误改门槛
    try:
        report = build_report()
    except GoldError as exc:
        print(f"夹具校验失败（{exc.code}）：{exc}", file=sys.stderr)
        return EXIT_FIXTURE_ERROR
    json_path, md_path = write_reports(report)
    metrics = report["overall"]["metrics"]
    print(
        "precision={precision:.4f} recall={recall:.4f} 拒判率={reject_rate:.4f} "
        "秒点误差={evidence_error_max_s:.4f}s 岗位归属={attribution_accuracy:.4f}".format(**metrics)
    )
    print(f"报告：{json_path}；{md_path}")
    if report["passed"]:
        print("五项门槛全部达标（spec.md「金标准与判定门槛」）。")
        return EXIT_PASS
    for check in report["threshold_checks"]:
        if not check["passed"]:
            print(
                f"门槛未达标（{ERR_GOLD_GATE}）：{check['label']} "
                f"{check['actual']:.4f} {check['operator']} {check['threshold']:.2f}，"
                f"差距 {check['gap']:+.4f}",
                file=sys.stderr,
            )
    return EXIT_GATE_FAIL


if __name__ == "__main__":
    sys.exit(main())
