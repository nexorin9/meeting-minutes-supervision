"""结构化校验失败的一次修复重试。

把 schema 校验错误作为附加指令回传给模型，最多重试 1 次；仍失败则该批转降级，
逐条记录失败原因，不产出半成品判定、不推进业务状态。传输层故障（不可达 / 超时 /
401）由网关抛 :class:`LlmError`，本模块原样透传，不做第二次重试。
"""

from __future__ import annotations

from typing import Any

import httpx

from ..config import LlmConfig
from .audit import mark_last_call_degraded
from .degrade import make_degrade_marker
from .gateway import LlmError, _complete_json
from .schema import ParsedItems, SchemaError, item_problems, parse_structured

LLM_REPAIR_FAILED = "llm_repair_failed"


def repair_instruction(user_content: str, error: SchemaError) -> str:
    """把校验错误拼成附加指令，原文与指令一起回传（只重试一次）。"""

    return (
        f"{user_content}\n\n"
        "【结构化契约校验失败，请修正后重发】"
        f"错误码：{error.code}；原因：{error.detail or error.message}。"
        "请严格按 response_format 的 json_schema 重新输出完整 JSON，"
        "只输出 JSON，不要解释、不要截断字段。"
    )


def _item_reasons(payload: Any, source_text: str) -> list[str]:
    """逐条收集修复后仍存在的问题，只记原因不猜判。"""

    reasons: list[str] = []
    if not isinstance(payload, dict):
        return ["响应顶层不是对象"]
    entries = payload.get("items")
    if not isinstance(entries, list):
        return ["items 不是数组"]
    for index, entry in enumerate(entries):
        problems = item_problems(entry, source_text)
        if problems:
            detail = "；".join(f"{code}: {text}" for code, text in problems)
            reasons.append(f"第 {index + 1} 条：{detail}")
    if not reasons and not entries:
        reasons.append("items 数组为空")
    return reasons


def repair_and_parse(
    config: LlmConfig,
    system_prompt: str,
    user_content: str,
    json_schema: dict[str, Any],
    source_text: str,
    *,
    error: SchemaError,
    client: httpx.Client | None = None,
) -> ParsedItems:
    """按校验错误做一次修复重试并解析；仍失败则抛带降级标记的 LlmError。"""

    payload = _complete_json(
        config,
        system_prompt,
        repair_instruction(user_content, error),
        json_schema,
        client=client,
        is_repair_retry=True,
    )
    try:
        return parse_structured(payload, source_text)
    except SchemaError as exc:
        mark_last_call_degraded(LLM_REPAIR_FAILED)
        reasons = _item_reasons(payload, source_text)
        marker = make_degrade_marker(
            LLM_REPAIR_FAILED,
            f"{exc.code}: {exc.detail}",
            item_reasons=reasons,
        )
        raise LlmError(
            LLM_REPAIR_FAILED,
            f"一次修复重试后仍失败：{exc.code} {exc.detail}",
            marker=marker,
        ) from exc
