"""结构化输出契约：``response_format=json_schema`` 强制 ``items[]``。

模型输出一旦是自由文本，规则层就无从判定。本模块把「合法结构化响应」收敛成一个
可核对的契约：每条必须带七字段，``evidence_char_range`` 是落在原文长度内的整数对，
``confidence`` 落在 0..1。解析失败 / 字段缺失 / 类型不符 / 空数组各有明确协议错误码，
供网关的一次修复重试把错误回传给模型；引用越界判该条无效，**不截断、不猜位置**。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# --- 协议错误码 ---------------------------------------------------------

SCHEMA_PARSE_FAILED = "schema_parse_failed"
SCHEMA_FIELD_MISSING = "schema_field_missing"
SCHEMA_TYPE_MISMATCH = "schema_type_mismatch"
SCHEMA_EMPTY_ITEMS = "schema_empty_items"
SCHEMA_RANGE_OUT_OF_BOUNDS = "schema_range_out_of_bounds"

ERROR_MESSAGES = {
    SCHEMA_PARSE_FAILED: "响应不是可解析的结构化对象",
    SCHEMA_FIELD_MISSING: "条目缺少必填字段",
    SCHEMA_TYPE_MISMATCH: "条目字段类型不符",
    SCHEMA_EMPTY_ITEMS: "items 数组为空",
    SCHEMA_RANGE_OUT_OF_BOUNDS: "引用字符区间越界",
}

REQUIRED_FIELDS = (
    "item_text",
    "owner_role_candidate",
    "due_date_raw",
    "evidence_quote",
    "evidence_char_range",
    "confidence",
    "needs_review",
)

#: OpenAI-compatible ``json_schema`` 契约；业务层只经网关发出，不接触 SDK。
ITEMS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_text": {"type": "string"},
                    "owner_role_candidate": {"type": "string"},
                    "due_date_raw": {"type": "string"},
                    "evidence_quote": {"type": "string"},
                    "evidence_char_range": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "needs_review": {"type": "boolean"},
                },
                "required": list(REQUIRED_FIELDS),
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
}


class SchemaError(Exception):
    """结构化契约校验失败。``code`` 为机器可读错误码，``index`` 为条目序号。"""

    def __init__(self, code: str, detail: str = "", *, index: int | None = None) -> None:
        self.code = code
        self.message = ERROR_MESSAGES.get(code, code)
        self.detail = detail
        self.index = index
        text = f"[{code}] {self.message}"
        if index is not None:
            text += f"（第 {index + 1} 条）"
        if detail:
            text += f"：{detail}"
        super().__init__(text)


@dataclass(frozen=True)
class ParsedItem:
    """通过契约校验的一条候选。"""

    item_text: str
    owner_role_candidate: str
    due_date_raw: str
    evidence_quote: str
    evidence_char_range: tuple[int, int]
    confidence: float
    needs_review: bool
    topic: str = ""


@dataclass
class ParsedItems:
    """一次结构化调用的解析结果。``rejected`` 逐条记录被判无效的条目原因。"""

    items: list[ParsedItem] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def item_problems(entry: Any, source_text: str) -> list[tuple[str, str]]:
    """返回一条响应的 ``(错误码, 原因)`` 列表；空列表表示完全合法。

    越界引用以 :data:`SCHEMA_RANGE_OUT_OF_BOUNDS` 返回，由调用方逐条判无效，
    不会在此处被裁切到文本边界内。
    """

    if not isinstance(entry, dict):
        return [(SCHEMA_TYPE_MISMATCH, "条目不是对象")]

    problems: list[tuple[str, str]] = []
    for name in REQUIRED_FIELDS:
        if name not in entry:
            problems.append((SCHEMA_FIELD_MISSING, f"缺少字段 {name}"))

    for name in ("item_text", "owner_role_candidate", "due_date_raw", "evidence_quote"):
        if name in entry and not isinstance(entry[name], str):
            problems.append((SCHEMA_TYPE_MISMATCH, f"{name} 应为字符串"))

    if "evidence_char_range" in entry:
        raw_range = entry["evidence_char_range"]
        if (
            not isinstance(raw_range, (list, tuple))
            or len(raw_range) != 2
            or not all(_is_int(value) for value in raw_range)
        ):
            problems.append((SCHEMA_TYPE_MISMATCH, "evidence_char_range 应为整数对"))
        else:
            start, end = int(raw_range[0]), int(raw_range[1])
            if start < 0 or end < start or end > len(source_text):
                problems.append(
                    (
                        SCHEMA_RANGE_OUT_OF_BOUNDS,
                        f"区间 [{start}, {end}] 超出原文长度 {len(source_text)}",
                    )
                )

    if "confidence" in entry:
        value = entry["confidence"]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append((SCHEMA_TYPE_MISMATCH, "confidence 应为数值"))
        elif not 0 <= float(value) <= 1:
            problems.append((SCHEMA_TYPE_MISMATCH, "confidence 应落在 0..1"))

    if "needs_review" in entry and not isinstance(entry["needs_review"], bool):
        problems.append((SCHEMA_TYPE_MISMATCH, "needs_review 应为布尔值"))

    return problems


def parse_structured(payload: Any, source_text: str) -> ParsedItems:
    """把网关返回的 JSON 对象解析为 :class:`ParsedItems`。

    四类协议错误（解析失败 / 字段缺失 / 类型不符 / 空数组）抛 :class:`SchemaError`
    供一次修复重试；引用越界只把该条列入 ``rejected``，其余条目照常返回。
    """

    if not isinstance(payload, dict):
        raise SchemaError(SCHEMA_PARSE_FAILED, "顶层不是对象")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        raise SchemaError(SCHEMA_PARSE_FAILED, "items 不是数组")
    if not raw_items:
        raise SchemaError(SCHEMA_EMPTY_ITEMS)

    parsed = ParsedItems()
    for index, entry in enumerate(raw_items):
        problems = item_problems(entry, source_text)
        fatal = [problem for problem in problems if problem[0] != SCHEMA_RANGE_OUT_OF_BOUNDS]
        if fatal:
            code, detail = fatal[0]
            raise SchemaError(code, detail, index=index)
        out_of_bounds = [detail for code, detail in problems if code == SCHEMA_RANGE_OUT_OF_BOUNDS]
        if out_of_bounds:
            parsed.rejected.append(
                f"第 {index + 1} 条：{SCHEMA_RANGE_OUT_OF_BOUNDS}: {out_of_bounds[0]}"
            )
            continue

        char_range = entry["evidence_char_range"]
        parsed.items.append(
            ParsedItem(
                item_text=str(entry["item_text"]),
                owner_role_candidate=str(entry["owner_role_candidate"]),
                due_date_raw=str(entry["due_date_raw"]),
                evidence_quote=str(entry["evidence_quote"]),
                evidence_char_range=(int(char_range[0]), int(char_range[1])),
                confidence=float(entry["confidence"]),
                needs_review=bool(entry["needs_review"]),
                topic=str(entry.get("topic") or ""),
            )
        )
    return parsed
