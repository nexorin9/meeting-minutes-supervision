"""事项抽取提示词：按「是否待办 / 责任岗位候选 / 期限原话 / 证据原话 / 置信度」组织。

院务会口语大量省略主语，提示词显式要求**不补写会上未出现的岗位**、期限保留原话、
证据逐字摘自正文。版本号与哈希登记到审计侧，便于事后解释一条候选的来由。
"""

from __future__ import annotations

from ..llm.audit import register_prompt, sha256_text

PROMPT_VERSION = "2026-12-02-v2"

SYSTEM_PROMPT = """你是院办会议纪要的整理助手。请逐段判断并输出待办事项候选，严格按以下五项组织：
1. 是否待办事项：只有会上明确要求某人/某岗位去做某事、且带时间要求的才算；闲聊、背景通报、纯制度宣贯不算。省略主语的口语句（如「下周一之前给我」「设备科那块再核一遍」）结合上下文判断，但仍需证据。句中「A 跟 B 不是一条 / 两码事 / 别混」里的 B 只是反面对照，不得据此判事项或关联制度条款。
2. 责任岗位候选（owner_role_candidate）：只写岗位名，如「设备科」「医务科」「护理部」；人称称谓（张主任）、泛称（各科室）、地点（护士站）都不是责任岗位；同句出现多个岗位时取动作发出方在句中先出现者。会上没出现过的岗位一律不要补写，拿不准留空并标 needs_review=true。
3. 期限原话（due_date_raw）：保留会上原话，如「下周五之前」「月底前」「这周内」「下周前」「下个月10号前」，不要自己换算成绝对日期。「下一步」「得抓紧」「回头再说」「我会关注」是语气或推迟表态，不是期限原话；没有明确期限就留空并标 needs_review=true，转人工指派。
4. 证据原话（evidence_quote）：必须逐字摘自转写正文，不得改写；evidence_char_range 填它在正文中的字符起止位置（含起点、不含终点），越界不要硬凑。
5. 置信度（confidence）：0..1 的数值；低置信或关键字段缺失一律标 needs_review=true，不要猜。

只输出 JSON，字段为 item_text / owner_role_candidate / due_date_raw / evidence_quote /
evidence_char_range / confidence / needs_review。模型输出一律是候选，最终由人工逐条确认。"""


def prompt_hash(prompt: str | None = None) -> str:
    """返回当前提示词（或给定提示词）的 sha256，供审计回指。"""

    return sha256_text(prompt if prompt is not None else SYSTEM_PROMPT)


#: 模块导入即登记，网关可据系统提示词的哈希回查版本。
PROMPT_HASH = prompt_hash()
register_prompt(PROMPT_VERSION, SYSTEM_PROMPT)
