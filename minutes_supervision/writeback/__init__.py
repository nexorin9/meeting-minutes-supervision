"""M9 幂等写回与回执（任务 13 / 45 / 46 / 47）。

四个模块各守一道边界：

* :mod:`idempotency` —— ``sha256(batch_id|meeting_id|item_text|owner_role|due_date)``
  幂等键 + 本地台账 stub（唯一约束，重投返回既有回执号）；
* :mod:`client` —— POST 写回与 PATCH 撤回的真实协议客户端，请求体逐字段按
  ``spec.md`` 构造、**无签字字段**，响应解析缺回执号即失败；
* :mod:`replay` —— 409 / 422 / 403 / 连接拒绝逐条分类，单条失败不中断整批，
  失败清单落 ``failed-items.tsv``，重放沿用同一幂等键。

工具不代签、不自动推进业务状态；写回只从 ``confirmed`` 出发。
"""

from __future__ import annotations
