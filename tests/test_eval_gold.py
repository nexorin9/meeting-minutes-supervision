"""任务 40：评测脚本结构、指标字段与门槛比对逻辑的回归断言。

不重复跑夹具的全部对拍细节，只保证 ``scripts/eval_gold.py`` 产出的报告结构
稳定、五个门槛逐项可比，且未达标时会被判为不通过（脚本据此以非零码退出）。
"""

from __future__ import annotations

import json

from scripts.eval_gold import (
    THRESHOLDS,
    build_report,
    check_thresholds,
    format_markdown,
    write_reports,
)


def test_report_has_required_structure_and_metric_fields():
    """报告含两层混淆矩阵、合计指标、逐条误判与五项门槛比对。"""

    report = build_report()
    for layer in ("layer1", "layer2"):
        confusion = report[layer]["confusion"]
        assert {"tp", "fp", "fn", "tn", "precision", "recall"} <= confusion.keys()
        assert report[layer]["cases"]
    overall = report["overall"]
    assert {"tp", "fp", "fn", "tn"} <= overall["confusion"].keys()
    assert set(overall["metrics"]) == {
        "precision",
        "recall",
        "reject_rate",
        "evidence_error_max_s",
        "attribution_accuracy",
    }
    assert isinstance(report["mistakes"], list)
    assert [check["key"] for check in report["threshold_checks"]] == [
        key for key, _, _, _ in THRESHOLDS
    ]
    assert report["passed"] is True


def test_frozen_fixture_check_is_part_of_report_build():
    """夹具 sha256 与 MANIFEST 冻结值一致时 build_report 不抛错。"""

    report = build_report()
    assert report["fixtures"]["layer1"]["total"] == 65
    assert report["fixtures"]["layer2"]["total"] == 60


def test_check_thresholds_marks_gap_and_direction():
    """门槛按 >= / <= 方向比对，差值不足即未达标。"""

    passing = {
        "overall": {
            "metrics": {
                "precision": 0.90,
                "recall": 0.85,
                "reject_rate": 0.10,
                "evidence_error_max_s": 1.5,
                "attribution_accuracy": 0.85,
            }
        }
    }
    assert all(check["passed"] for check in check_thresholds(passing))

    failing = {
        "overall": {
            "metrics": {
                "precision": 0.89,
                "recall": 0.84,
                "reject_rate": 0.09,
                "evidence_error_max_s": 1.6,
                "attribution_accuracy": 0.84,
            }
        }
    }
    checks = check_thresholds(failing)
    assert not any(check["passed"] for check in checks)
    assert all(check["gap"] < 0 for check in checks)


def test_reports_are_written_and_markdown_lists_mistakes(tmp_path):
    """写盘两份报告；Markdown 含误判表与门槛差距段。"""

    report = build_report()
    json_path, md_path = write_reports(report, tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["overall"]["metrics"] == report["overall"]["metrics"]
    text = md_path.read_text(encoding="utf-8")
    assert "混淆矩阵" in text and "未达标差距" in text
    assert "误判清单" in text
    assert format_markdown(report) == text
