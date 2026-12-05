"""待核表落盘：未命中与歧义项交院办补录。

待核表 ``named-terms-pending.tsv`` 是本环节唯一交给人的东西，六列固定：
原词 / 出现次数 / 首次出现秒点 / 所在轨 / 建议候选 / 处理状态。原词原样
保留（含 GB18030 解码出的生僻字），不改写、不合并到任一实体。

排序按「出现次数降序 → 首次出现位置升序 → 原词」，便于院办先补最常被
叫到的名字。``summary_counts()`` 供任务 43 的 run-summary.json 消费，
其中 ``pending_rows`` 是待核表行数，``pending_count`` 是待核出现次数
（同一原词多次出现合并为一行、次数累加）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..textutil import seconds_label
from .matcher import KIND_EXACT, KIND_FUZZY, KIND_MISS, MatchResult
from .roster import AMBIGUOUS, EMPTY_ROSTER, RESOLVED, Resolution

# --- 状态与错误码 --------------------------------------------------------

STATUS_MISS = "未命中待补录"
STATUS_AMBIGUOUS = "歧义待补录"
STATUS_EMPTY = "空名册待补录"

#: TSV 表头：六列，顺序即列序。
PENDING_COLUMNS: tuple[str, ...] = (
    "原词",
    "出现次数",
    "首次出现秒点",
    "所在轨",
    "建议候选",
    "处理状态",
)

ERR_EMPTY_WORD = "pending_empty_word"


class PendingError(ValueError):
    """待核表入参非法。``code`` 是可核对的机器可读错误码。"""

    def __init__(self, detail: str, code: str = ERR_EMPTY_WORD) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"[{code}] {detail}")


@dataclass
class PendingEntry:
    """待核表一行：原词 + 出现次数 + 首次出现秒点 + 所在轨 + 建议 + 状态。"""

    word: str
    count: int = 1
    first_ms: int = 0
    track: str = ""
    candidates: tuple[str, ...] = ()
    status: str = STATUS_MISS

    def to_tsv_row(self) -> list[str]:
        """按 PENDING_COLUMNS 顺序输出一行；秒点用 mm:ss。"""
        return [
            self.word,
            str(self.count),
            seconds_label(self.first_ms),
            self.track,
            " / ".join(self.candidates),
            self.status,
        ]


@dataclass
class PendingTable:
    """待核表：同一原词合并计数，命中数单独计。"""

    entries: dict[str, PendingEntry] = field(default_factory=dict)
    matched_count: int = 0
    total_count: int = 0
    roster_empty: bool = False
    warnings: list[str] = field(default_factory=list)

    def record_hit(self, word: str) -> None:
        """记一次命中（精确或近似）；命中不进待核表，但计入总数。"""

        _check_word(word)
        self.matched_count += 1
        self.total_count += 1

    def record_pending(
        self,
        word: str,
        *,
        first_ms: int = 0,
        track: str = "",
        candidates: tuple[str, ...] = (),
        status: str = STATUS_MISS,
    ) -> None:
        """记一次待核出现；同原词合并行数、累加次数、取最早秒点。"""

        _check_word(word)
        self.total_count += 1
        existing = self.entries.get(word)
        if existing is None:
            self.entries[word] = PendingEntry(
                word=word,
                count=1,
                first_ms=first_ms,
                track=track,
                candidates=tuple(dict.fromkeys(candidates)),
                status=status,
            )
            return
        existing.count += 1
        existing.first_ms = min(existing.first_ms, first_ms)
        if not existing.track and track:
            existing.track = track
        existing.candidates = tuple(
            dict.fromkeys(existing.candidates + tuple(candidates))
        )
        if status == STATUS_AMBIGUOUS:
            existing.status = status

    def sorted_entries(self) -> list[PendingEntry]:
        """次数降序 → 首现位置升序 → 原词升序。"""
        return sorted(
            self.entries.values(),
            key=lambda entry: (-entry.count, entry.first_ms, entry.word),
        )

    def render_tsv(self) -> str:
        """渲染六列待核表（UTF-8 文本）。"""
        lines = ["\t".join(PENDING_COLUMNS)]
        lines.extend("\t".join(entry.to_tsv_row()) for entry in self.sorted_entries())
        return "\n".join(lines) + "\n"

    def write(self, path: Path) -> int:
        """落盘 ``named-terms-pending.tsv``，返回待核行数（含表头之外的行）。"""

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render_tsv(), encoding="utf-8")
        return len(self.entries)

    def summary_counts(self) -> dict[str, int | bool]:
        """运行摘要计数：行数、待核/命中/总出现次数、空名册降级标记。"""

        pending_count = sum(entry.count for entry in self.entries.values())
        return {
            "pending_rows": len(self.entries),
            "pending_count": pending_count,
            "matched_count": self.matched_count,
            "total_count": self.total_count,
            "roster_empty": self.roster_empty,
        }

    def to_dict(self) -> dict[str, object]:
        """落 JSON 的完整结构（供 run-summary.json 消费）。"""
        return {
            **self.summary_counts(),
            "pending": [entry.to_tsv_row() for entry in self.sorted_entries()],
            "warnings": list(self.warnings),
        }


def _check_word(word: str) -> None:
    if not word or not word.strip():
        raise PendingError("专名原词不能为空")


def summary_counts(table: PendingTable) -> dict[str, int | bool]:
    """模块级入口：把待核表计数交给任务 43 的 run-summary.json。"""

    return table.summary_counts()


def record_match(
    table: PendingTable,
    word: str,
    match: MatchResult,
    *,
    first_ms: int = 0,
    track: str = "",
    status: str = STATUS_MISS,
) -> None:
    """把三态匹配结果记入待核表：近似命中算命中，未命中进待核。"""

    if match.kind in (KIND_FUZZY, KIND_EXACT):
        table.record_hit(word)
    elif match.kind == KIND_MISS:
        table.record_pending(
            word, first_ms=first_ms, track=track,
            candidates=tuple(filter(None, (match.matched,))), status=status,
        )
    else:
        raise PendingError(f"未知匹配态：{match.kind}", code="pending_unknown_kind")


def record_resolution(
    table: PendingTable,
    word: str,
    resolution: Resolution,
    *,
    first_ms: int = 0,
    track: str = "",
) -> None:
    """把名册解析结果记入待核表：歧义/未命中/空名册降级都进待核。"""

    if resolution.kind == RESOLVED:
        table.record_hit(word)
    elif resolution.kind == AMBIGUOUS:
        table.record_pending(
            word, first_ms=first_ms, track=track,
            candidates=resolution.candidates, status=STATUS_AMBIGUOUS,
        )
    elif resolution.kind == EMPTY_ROSTER:
        table.record_pending(
            word, first_ms=first_ms, track=track, status=STATUS_EMPTY,
        )
        table.roster_empty = True
        if not table.warnings:
            table.warnings.append("空名册：专名模块整体降级为全部进待核表")
    else:
        table.record_pending(
            word, first_ms=first_ms, track=track,
            candidates=resolution.candidates, status=STATUS_MISS,
        )
