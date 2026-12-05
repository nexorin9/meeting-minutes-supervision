"""任务 26：待核表落盘的六类边界断言 + 守恒等式。"""

from __future__ import annotations

from pathlib import Path

from minutes_supervision.ingest.roster import load_roster
from minutes_supervision.models import RosterEntry
from minutes_supervision.terms.matcher import match_term
from minutes_supervision.terms.pending import (
    PENDING_COLUMNS,
    STATUS_AMBIGUOUS,
    STATUS_EMPTY,
    PendingTable,
    record_match,
    record_resolution,
    summary_counts,
)
from minutes_supervision.terms.roster import AMBIGUOUS, build_index, resolve


def _assert_conservation(table: PendingTable, expected_total: int) -> None:
    """命中数 + 待核出现次数 = 专名总出现次数。"""

    counts = summary_counts(table)
    assert counts["matched_count"] + counts["pending_count"] == counts["total_count"]
    assert counts["total_count"] == expected_total


def test_exact_hit_goes_nowhere_near_pending() -> None:
    """精确命中：只计入命中数，待核表没有这一行。"""

    table = PendingTable()
    record_match(table, "王明", match_term("王明", ["王明"]), first_ms=1000)
    assert summary_counts(table)["matched_count"] == 1
    assert table.entries == {}
    _assert_conservation(table, 1)


def test_fuzzy_hit_counts_as_hit() -> None:
    """近似命中：按命中计（带分值供人工核对），不进待核表。"""

    table = PendingTable()
    match = match_term("医疗质量管路科", ["医疗质量管理科"])
    assert match.score >= 0.85
    record_match(table, "医疗质量管路科", match, first_ms=2000)
    assert summary_counts(table)["matched_count"] == 1
    assert table.entries == {}
    _assert_conservation(table, 1)


def test_miss_writes_six_column_tsv_with_sorting(tmp_path: Path) -> None:
    """未命中：落六列 TSV，按次数降序、首现位置升序，秒点可回听。"""

    table = PendingTable()
    miss = match_term("邵彧", ["医务科"])
    record_match(table, "邵彧", miss, first_ms=90_000, track="主录.wav")
    record_match(table, "邵彧", miss, first_ms=120_000, track="补录.wav")
    record_match(table, "蔺玥", miss, first_ms=30_000, track="主录.wav")

    counts = summary_counts(table)
    assert counts["pending_rows"] == 2
    assert counts["pending_count"] == 3  # 同一原词出现两次，合并一行但计两次
    assert [entry.word for entry in table.sorted_entries()] == ["邵彧", "蔺玥"]

    path = tmp_path / "named-terms-pending.tsv"
    assert table.write(path) == 2
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == list(PENDING_COLUMNS)
    first = lines[1].split("\t")
    assert first[0] == "邵彧" and first[1] == "2" and first[2] == "01:30"
    assert first[3] == "主录.wav"
    _assert_conservation(table, 3)


def test_same_name_different_person_is_pending() -> None:
    """同名不同人：歧义进待核表，建议候选列并列两人，不自动归一。"""

    index = build_index(
        [
            RosterEntry(role="医务科", participant="王明"),
            RosterEntry(role="医务科", participant="李明"),
        ]
    )
    resolution = resolve("医务科", index)
    assert resolution.kind == AMBIGUOUS

    table = PendingTable()
    record_resolution(table, "医务科", resolution, first_ms=5_000, track="主录.wav")
    entry = table.entries["医务科"]
    assert entry.status == STATUS_AMBIGUOUS
    assert len(entry.candidates) == 2
    assert summary_counts(table)["pending_rows"] == 1
    _assert_conservation(table, 1)


def test_conflicting_alias_is_pending() -> None:
    """别名冲突：同一别名指向两个实体，只进待核表并列出两个候选。"""

    index = build_index(
        [
            RosterEntry(role="医务科", participant="王明"),
            RosterEntry(role="医疗质量管理科", participant="李明"),
        ],
        {"医务科": ["王主任"], "医疗质量管理科": ["王主任"]},
    )
    table = PendingTable()
    record_resolution(table, "王主任", resolve("王主任", index), first_ms=7_000, track="主录.wav")
    entry = table.entries["王主任"]
    assert entry.status == STATUS_AMBIGUOUS
    assert set(entry.candidates) == {"医务科·王明", "医疗质量管理科·李明"}
    _assert_conservation(table, 1)


def test_gb18030_rare_characters_survive_roundtrip(tmp_path: Path) -> None:
    """GB18030 生僻字：从名册解码出的原词原样落盘，UTF-8 读回不丢字。"""

    source = tmp_path / "gb18030.csv"
    source.write_bytes("岗位,参会人,设备位,科室\n设备科,邵彧,补录,设备科\n".encode("gb18030"))
    loaded = load_roster(source)
    assert loaded.encoding == "gb18030"
    rare_word = loaded.entries[0].participant

    # 名册只登记岗位、未登记姓名时，罕见字人名应作为未命中原样进待核表。
    index = build_index([RosterEntry(role=entry.role) for entry in loaded.entries])
    table = PendingTable()
    record_resolution(table, rare_word, resolve(rare_word, index), first_ms=61_000, track="主录.wav")

    path = tmp_path / "named-terms-pending.tsv"
    table.write(path)
    assert "邵彧" in path.read_text(encoding="utf-8")
    assert table.entries["邵彧"].word == rare_word
    _assert_conservation(table, 1)


def test_empty_roster_flag_reaches_summary() -> None:
    """空名册降级：标记进入 summary_counts，供 run-summary 报出。"""

    table = PendingTable()
    record_resolution(
        table, "王明", resolve("王明", build_index([], None)), first_ms=0, track="主录.wav"
    )
    counts = summary_counts(table)
    assert counts["roster_empty"] is True
    assert table.entries["王明"].status == STATUS_EMPTY
    assert any("空名册" in warning for warning in table.warnings)
    _assert_conservation(table, 1)
