# 金标准夹具清单（人工标注，冻结）

冻结时间：**2026-12-02T00:00:26Z**。冻结后本目录只读；判定内核实现与提示词**禁止读取** `tests/gold/`，夹具只用于对拍评测，不进入产品运行时。

## 总览

| 层 | 夹具文件 | 样本总数 | 正样本 | 负样本 | 负样本占比 |
|---|---|---:|---:|---:|---:|
| 层 1 · 制度关联判定 | `layer1_clause.jsonl` | 65 | 25 | 40 | 61.54% |
| 层 2 · 事项抽取判定 | `layer2_items.jsonl` | 60 | 20 | 40 | 66.67% |

校验入口：`python tests/gold/check_fixture.py`，输出两层统计行；失败时打印显式错误码并退出 2。

## 层 1 · 制度关联判定集

- **规模**：65 例。正样本 25 例；负样本 40 例（61.54%，≥50%）。
- **负样本构成**：
  - `similar_topic_wrong_clause` 20 例：相似主题不同条款，**应判错**。`expected_clause_id` 是正确条款，`trap_clause_id` 是容易被误关联的相似条款；对拍时若关联到 `trap_clause_id` 即计误判。
  - `no_clause` 20 例：纯制度宣贯 / 闲聊 / 背景通报，**应判不出**。`expected_clause_id` 为空，`expected_basis` 记为「经验推断·需人工确认」。
- **来源**：条款正文逐字取自 `domain/corpus/records/core_systems_18_医疗质量安全核心制度要点18项全文.txt`（《医疗质量安全核心制度要点》，国卫医发〔2018〕8号），人工挑取 **34 条**不同条款；院内会议话语由院办秘书人工撰写，非规则生成器产出。全部 `expected_basis` 均可在语料中原样检索到（判不出样本除外）。
- **许可**：政府公开文件条款原文引用，仅作判定依据，不随产品分发语料文件；会议话语为本项目人工撰写。
- **标注字段**：`case_id / input / expected_clause_id / expected_basis / is_negative / negative_kind / source / license / annotator_role / note`；`note` 统一为「经验推断·制度关联提示，需人工确认」，关联只作提示不作结论。

## 层 2 · 事项抽取判定集

- **规模**：60 例段落级样本。正样本 20 例；负样本 40 例（66.67%，≥50%）。
- **负样本构成**：`chitchat` 闲聊 10 例、`background_briefing` 背景通报 10 例、`policy_slogan` 纯制度宣贯 10 例、`no_owner_no_deadline` 无责任人与时限的表态句 10 例（后者记 `拒判·需人工指派`）。负样本 `expected_verdict` 均不为「事项」，`expected_owner_role` 与 `expected_due_date_raw` 为空。
- **正样本判定口径**：责任岗位、期限原话、证据句三要素齐备才判为待办事项；输出一律为候选，未经人工确认不写回。产品不判定事项是否成立、合规或完成。
- **标注人角色**：院办秘书口径（逐例 `annotator_role` 字段）；判定口径逐例写入 `criterion` 字段，`expected_basis` 写明判为事项 / 判不出的依据。
- **来源标记**：`source` 逐例标注为「公开语料 AliMeeting CC BY-SA 4.0（人工匿名化改写，非原句逐字复制）」或「院内匿名化脚本」。其中公开语料派生 19 例，院内匿名化 41 例。
- **许可与署名**：AliMeeting（中文会议语音数据集，OpenSLR 119，**CC BY-SA 4.0**），须署名且衍生数据同方式共享；本项目仅用于测试与回归，音频/转写原文件不随产品分发。署名清单见同目录 `ATTRIBUTION.txt`，供任务 15 写入 README 致谢段落。
- **离线降级说明**：本轮取数脚本断网降级（见 `tests/corpus/MANIFEST.md`，`degraded=true`），未下载 AliMeeting 原音频与原转写；标注为公开语料派生的样本是参照公开会议话语风格**人工匿名化改写**的院务会场景文本，不复制原语料句子，也不声称逐字转写。`tests/stress/` 的合成数据不参与本夹具通过判定。

## sha256 冻结值（对夹具文件整体计算）

```
sha256(layer1_clause.jsonl)=f940f8a716882b8c7a844f6209bde9de3037fe56c071810a67f5f041554f8feb
sha256(layer2_items.jsonl)=43d0f7cd9ca798fdb5008e5316c4a93dcdd807971f435d888bb9d5b2651aa510
```

夹具内容一旦变更必须重新人工标注、更新冻结时间与 sha256；`check_fixture.py` 会对上述值逐条校验，不一致即拒绝通过。
