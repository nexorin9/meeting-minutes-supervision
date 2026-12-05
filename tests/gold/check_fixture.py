"""金标准夹具冻结校验：层 1 制度关联 + 层 2 事项抽取。

只读 ``tests/gold/`` 下的人工标注夹具，不读取 ``tests/stress/`` 的合成数据。
校验项：样本数 ≥50、负样本 ≥50%、字段齐全、case_id 唯一、证据句可回指输入、
条款原文逐字可回指语料（源文件不可达时跳过并提示）、夹具 sha256 与 MANIFEST 冻结值一致。

显式错误码：``E_GOLD_COUNT`` / ``E_GOLD_NEG_RATIO`` / ``E_GOLD_FIELD`` /
``E_GOLD_JSON`` / ``E_GOLD_DUP_ID`` / ``E_GOLD_VERDICT`` / ``E_GOLD_EVIDENCE`` /
``E_GOLD_BASIS_VERBATIM`` / ``E_GOLD_SHA256``。

用法：``python tests/gold/check_fixture.py``（退出码 0 为通过）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

GOLD_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = GOLD_DIR.parents[1]
MANIFEST_PATH = GOLD_DIR / "MANIFEST.md"
LAYER1_PATH = GOLD_DIR / "layer1_clause.jsonl"
LAYER2_PATH = GOLD_DIR / "layer2_items.jsonl"

MIN_CASES = 50
MIN_NEG_RATIO = 0.5
NO_CLAUSE_BASIS = "经验推断·需人工确认"
ASSOCIATION_NOTE = "经验推断·制度关联提示，需人工确认"
VALID_VERDICTS = ("事项", "非事项", "拒判·需人工指派")

L1_FIELDS = (
    "case_id",
    "input",
    "expected_clause_id",
    "expected_basis",
    "is_negative",
    "negative_kind",
    "source",
    "license",
    "annotator_role",
    "note",
)
L2_FIELDS = (
    "case_id",
    "input",
    "expected_verdict",
    "expected_owner_role",
    "expected_due_date_raw",
    "expected_evidence_quote",
    "expected_basis",
    "is_negative",
    "negative_kind",
    "source",
    "annotator_role",
    "criterion",
)

ERR_COUNT = "E_GOLD_COUNT"
ERR_NEG_RATIO = "E_GOLD_NEG_RATIO"
ERR_FIELD = "E_GOLD_FIELD"
ERR_JSON = "E_GOLD_JSON"
ERR_DUP_ID = "E_GOLD_DUP_ID"
ERR_VERDICT = "E_GOLD_VERDICT"
ERR_EVIDENCE = "E_GOLD_EVIDENCE"
ERR_BASIS_VERBATIM = "E_GOLD_BASIS_VERBATIM"
ERR_SHA256 = "E_GOLD_SHA256"

EXIT_OK = 0
EXIT_FIXTURE_ERROR = 2


class FixtureError(ValueError):
    """夹具校验失败，携带显式错误码。"""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


def sha256_file(path: Path) -> str:
    """对夹具文件整体算 sha256（冻结校验用）。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """逐行读 JSONL；任一行非法即抛 ``E_GOLD_JSON``。"""
    if not path.is_file():
        raise FixtureError(f"夹具文件不存在：{path}", ERR_JSON)
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise FixtureError(
                f"{path.name}:{line_no} JSON 解析失败：{exc}", ERR_JSON
            ) from exc
        if not isinstance(row, dict):
            raise FixtureError(f"{path.name}:{line_no} 不是对象", ERR_JSON)
        rows.append(row)
    return rows


def frozen_sha256(filename: str) -> str | None:
    """从 MANIFEST.md 读取 ``sha256(filename)=<hex>`` 冻结值。"""
    if not MANIFEST_PATH.is_file():
        return None
    pattern = rf"sha256\({re.escape(filename)}\)\s*=\s*([0-9a-fA-F]{{64}})"
    match = re.search(pattern, MANIFEST_PATH.read_text(encoding="utf-8"))
    return match.group(1).lower() if match else None


def find_corpus_txt() -> Path | None:
    """定位核心制度语料 txt；不可达返回 ``None``（不阻断夹具统计）。"""
    env_path = os.environ.get("MMS_CORPUS_TXT")
    if env_path:
        candidate = Path(env_path).expanduser()
        if candidate.is_file():
            return candidate
    relative = (
        Path("domain")
        / "corpus"
        / "records"
        / "core_systems_18_医疗质量安全核心制度要点18项全文.txt"
    )
    for parent in [PROJECT_ROOT, *PROJECT_ROOT.parents][:6]:
        candidate = parent / relative
        if candidate.is_file():
            return candidate
    return None


def _assert_fields(row: dict[str, Any], fields: tuple[str, ...], label: str) -> None:
    """字段齐全且关键字符串非空。"""
    for name in fields:
        if name not in row:
            raise FixtureError(f"{label} 缺少字段 {name}", ERR_FIELD)
        value = row[name]
        if name == "is_negative":
            if not isinstance(value, bool):
                raise FixtureError(f"{label}.is_negative 必须是布尔值", ERR_FIELD)
        elif not isinstance(value, str):
            raise FixtureError(f"{label}.{name} 必须是字符串", ERR_FIELD)
    if not str(row["case_id"]).strip() or not str(row["input"]).strip():
        raise FixtureError(f"{label} case_id/input 不得为空", ERR_FIELD)
    if not str(row.get("expected_basis", "")).strip():
        raise FixtureError(f"{label}.expected_basis 不得为空", ERR_FIELD)


def _assert_unique_ids(rows: list[dict[str, Any]], label: str) -> None:
    """case_id 不得重复，否则冻结后无法逐例对拍。"""
    ids = [row["case_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise FixtureError(f"{label} 存在重复 case_id", ERR_DUP_ID)


def _assert_scale(rows: list[dict[str, Any]], label: str) -> tuple[int, int]:
    """样本数与负样本比例门槛。"""
    total = len(rows)
    negatives = sum(1 for row in rows if row["is_negative"])
    if total < MIN_CASES:
        raise FixtureError(
            f"{label} 样本数 {total} < {MIN_CASES}", ERR_COUNT
        )
    if negatives * 2 < total:
        raise FixtureError(
            f"{label} 负样本 {negatives}/{total} 未达 50%", ERR_NEG_RATIO
        )
    return total, negatives


def _ratio(negatives: int, total: int) -> str:
    return f"{negatives / total * 100:.2f}%" if total else "0.00%"


def check_layer1(rows: list[dict[str, Any]], source_text: str | None) -> dict[str, Any]:
    """校验层 1 制度关联判定集，返回统计信息。"""
    for row in rows:
        label = str(row.get("case_id", "<未知>"))
        _assert_fields(row, L1_FIELDS, label)
        if row["note"] != ASSOCIATION_NOTE:
            raise FixtureError(f"{label}.note 与统一标注语不符", ERR_FIELD)
        clause_id = row["expected_clause_id"]
        basis = row["expected_basis"]
        if basis == NO_CLAUSE_BASIS:
            if not row["is_negative"] or clause_id or row["negative_kind"] != "no_clause":
                raise FixtureError(
                    f"{label} 判不出样本须 is_negative=true / clause_id 为空 / no_clause",
                    ERR_FIELD,
                )
        else:
            if not clause_id:
                raise FixtureError(f"{label} 有条款依据时 clause_id 不得为空", ERR_FIELD)
            if not row["is_negative"] and row["negative_kind"] != "none":
                raise FixtureError(f"{label} 正样本 negative_kind 应为 none", ERR_FIELD)
            if row["is_negative"] and row["negative_kind"] != "similar_topic_wrong_clause":
                raise FixtureError(f"{label} 应判错样本 negative_kind 不符", ERR_FIELD)
            if source_text is not None and basis not in source_text:
                raise FixtureError(
                    f"{label}.expected_basis 不是语料逐字原文", ERR_BASIS_VERBATIM
                )
    _assert_unique_ids(rows, "层1")
    total, negatives = _assert_scale(rows, "层1")
    clause_count = len({row["expected_clause_id"] for row in rows if row["expected_clause_id"]})
    verbatim_count = sum(
        1
        for row in rows
        if row["expected_basis"] != NO_CLAUSE_BASIS
        and source_text is not None
        and row["expected_basis"] in source_text
    )
    expected_verbatim = sum(
        1 for row in rows if row["expected_basis"] != NO_CLAUSE_BASIS
    )
    return {
        "total": total,
        "positives": total - negatives,
        "negatives": negatives,
        "ratio": _ratio(negatives, total),
        "clause_count": clause_count,
        "verbatim": f"{verbatim_count}/{expected_verbatim}" if source_text else "源文件不可达(跳过)",
    }


def check_layer2(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """校验层 2 事项抽取集，返回统计信息。"""
    for row in rows:
        label = str(row.get("case_id", "<未知>"))
        _assert_fields(row, L2_FIELDS, label)
        verdict = row["expected_verdict"]
        if verdict not in VALID_VERDICTS:
            raise FixtureError(f"{label} 未知判定 {verdict!r}", ERR_VERDICT)
        quote = row["expected_evidence_quote"]
        if quote not in row["input"]:
            raise FixtureError(f"{label}.expected_evidence_quote 不是输入原句", ERR_EVIDENCE)
        source = row["source"]
        if "AliMeeting" not in source and "院内匿名化脚本" not in source:
            raise FixtureError(f"{label}.source 未标来源", ERR_FIELD)
        if "院办秘书" not in row["annotator_role"]:
            raise FixtureError(f"{label}.annotator_role 未标院办秘书口径", ERR_FIELD)
        if not row["is_negative"]:
            if verdict != "事项":
                raise FixtureError(f"{label} 正样本 verdict 应为事项", ERR_VERDICT)
            for name in ("expected_owner_role", "expected_due_date_raw"):
                if not row[name] or row[name] not in row["input"]:
                    raise FixtureError(f"{label}.{name} 不是输入原话", ERR_FIELD)
        else:
            if verdict == "事项":
                raise FixtureError(f"{label} 负样本不得判为事项", ERR_VERDICT)
            if row["expected_owner_role"] or row["expected_due_date_raw"]:
                raise FixtureError(f"{label} 负样本不应有责任人与期限", ERR_FIELD)
            if row["negative_kind"] == "no_owner_no_deadline" and verdict != "拒判·需人工指派":
                raise FixtureError(f"{label} 无责任人表态须标拒判", ERR_VERDICT)
    _assert_unique_ids(rows, "层2")
    total, negatives = _assert_scale(rows, "层2")
    return {
        "total": total,
        "positives": total - negatives,
        "negatives": negatives,
        "ratio": _ratio(negatives, total),
        "public": sum(1 for row in rows if "AliMeeting" in row["source"]),
        "local": sum(1 for row in rows if "院内匿名化脚本" in row["source"]),
    }


def check_sha256() -> tuple[str, str]:
    """两份夹具的 sha256 必须与 MANIFEST.md 冻结值一致。"""
    values: list[str] = []
    for path in (LAYER1_PATH, LAYER2_PATH):
        frozen = frozen_sha256(path.name)
        actual = sha256_file(path)
        if frozen is None:
            raise FixtureError(f"MANIFEST 未记录 {path.name} 的 sha256", ERR_SHA256)
        if frozen != actual:
            raise FixtureError(
                f"{path.name} sha256 不符：冻结={frozen} 实际={actual}", ERR_SHA256
            )
        values.append(actual[:12])
    return values[0], values[1]


def main() -> int:
    """入口：通过打印两行统计并退出 0；失败打印显式错误码并退出 2。"""
    try:
        source_text_path = find_corpus_txt()
        source_text = (
            source_text_path.read_text(encoding="utf-8") if source_text_path else None
        )
        layer1 = check_layer1(load_jsonl(LAYER1_PATH), source_text)
        layer2 = check_layer2(load_jsonl(LAYER2_PATH))
        sha1, sha2 = check_sha256()
    except FixtureError as exc:
        print(f"夹具校验失败（{exc.code}）：{exc}", file=sys.stderr)
        return EXIT_FIXTURE_ERROR

    print(
        "[L1 制度关联] "
        f"样本={layer1['total']} 正={layer1['positives']} 负={layer1['negatives']} "
        f"负样本占比={layer1['ratio']} 条款数={layer1['clause_count']} "
        f"原文逐字={layer1['verbatim']} sha256={sha1}…"
    )
    print(
        "[L2 事项抽取] "
        f"样本={layer2['total']} 正={layer2['positives']} 负={layer2['negatives']} "
        f"负样本占比={layer2['ratio']} 来源:公开语料={layer2['public']} "
        f"院内匿名化={layer2['local']} sha256={sha2}…"
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
