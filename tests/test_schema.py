"""结构化契约五条路径：合法 / 字段缺失 / 类型不符 / 越界引用 / 空数组。"""

from __future__ import annotations

import copy
from typing import Any

import pytest

from minutes_supervision.llm.schema import (
    SCHEMA_EMPTY_ITEMS,
    SCHEMA_FIELD_MISSING,
    SCHEMA_PARSE_FAILED,
    SCHEMA_RANGE_OUT_OF_BOUNDS,
    SCHEMA_TYPE_MISMATCH,
    SchemaError,
    parse_structured,
)

SOURCE = "设备科这边下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。"


def valid_payload() -> dict[str, Any]:
    return {
        "items": [
            {
                "item_text": "补齐全院急诊设备巡检记录",
                "owner_role_candidate": "设备科",
                "due_date_raw": "下周五之前",
                "evidence_quote": "下周五之前把全院急诊设备的巡检记录补齐",
                "evidence_char_range": [3, 20],
                "confidence": 0.93,
                "needs_review": False,
                "topic": "设备巡检",
            }
        ]
    }


def test_valid_payload_parses_all_seven_fields() -> None:
    """合法响应：七字段解析为 ParsedItem，整数对转 tuple。"""

    parsed = parse_structured(valid_payload(), SOURCE)
    assert len(parsed.items) == 1
    assert parsed.items[0].owner_role_candidate == "设备科"
    assert parsed.items[0].evidence_char_range == (3, 20)
    assert parsed.items[0].confidence == pytest.approx(0.93)
    assert parsed.items[0].needs_review is False
    assert parsed.rejected == []


def test_missing_field_raises_explicit_code() -> None:
    """字段缺失：明确协议错误码 schema_field_missing 并指出条目序号。"""

    payload = valid_payload()
    payload["items"][0].pop("confidence")
    with pytest.raises(SchemaError) as caught:
        parse_structured(payload, SOURCE)
    assert caught.value.code == SCHEMA_FIELD_MISSING
    assert caught.value.index == 0


def test_wrong_type_raises_explicit_code() -> None:
    """类型不符：evidence_char_range 不是整数对时报 schema_type_mismatch。"""

    payload = valid_payload()
    payload["items"][0]["evidence_char_range"] = ["3", "20"]
    with pytest.raises(SchemaError) as caught:
        parse_structured(payload, SOURCE)
    assert caught.value.code == SCHEMA_TYPE_MISMATCH


def test_out_of_bounds_range_rejects_item_without_truncation() -> None:
    """越界引用：该条判无效、不截断，其它合法条目照常返回。"""

    payload = valid_payload()
    bad = copy.deepcopy(payload["items"][0])
    bad["evidence_char_range"] = [2, len(SOURCE) + 50]
    payload["items"] = [bad] + payload["items"]

    parsed = parse_structured(payload, SOURCE)
    assert len(parsed.items) == 1
    assert parsed.items[0].evidence_char_range == (3, 20)
    assert len(parsed.rejected) == 1
    assert SCHEMA_RANGE_OUT_OF_BOUNDS in parsed.rejected[0]


def test_empty_items_raises_explicit_code() -> None:
    """空数组：明确协议错误码 schema_empty_items。"""

    with pytest.raises(SchemaError) as caught:
        parse_structured({"items": []}, SOURCE)
    assert caught.value.code == SCHEMA_EMPTY_ITEMS


def test_non_object_payload_raises_parse_failed() -> None:
    """解析失败：顶层不是对象时报 schema_parse_failed。"""

    with pytest.raises(SchemaError) as caught:
        parse_structured(["items"], SOURCE)
    assert caught.value.code == SCHEMA_PARSE_FAILED
