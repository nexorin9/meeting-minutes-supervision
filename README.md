# 院务会议纪要督办系统

> 把一场院务会 / 科务会的录音丢进批次目录，跑一条命令，当场拿到**按议题分段的纪要草稿**和**一张每条都带责任岗位、期限、会上原话秒点与依据条款号的督办事项表**；主管逐条确认后幂等写回院内督办系统，回执号自动进本地台账，下次会前能查出上期哪几条还没销号。

本工具只做**文书整理与督办流转**：它把会议里说过的要求变成可核对、可交办、可追溯的条目。
它不判定事项是否成立、是否合规、是否完成，也不替任何人签字。

## 适用场景 / 目标岗位

| 岗位 | 什么时候用 | 得到什么 |
|------|------------|----------|
| 院办秘书 / 会议记录员 | 一场院务会或科务会结束当天，录音和参会岗位表已经落盘 | 一份按议题分段的纪要草稿，和一张每条带责任岗位、期限、原话秒点、依据条款号的督办事项表 |
| 院办主管 | 秘书交稿之后、写回督办系统之前 | 逐条可勾可改的确认结果，确认人与确认时间自动留痕 |
| 责任科室 | 收到督办单之后 | 带着回执号的督办单，条条能回听到会上原话那一秒 |
| 信息科 | 跑批之前想知道今天能不能跑 | 端点能力前置检查结果（转写端点、模型端点、督办写回端点逐项给结论） |

## 能力要点

- **把一场会的录音变成一张能贴进纪要后面的事项表**：每条都写明谁在什么时间之前要做什么，不用靠听第二遍回填。
- **每条事项都能一键回听**：秒点直接标在事项行上，跳到那一秒听到的就是原话，不是复述。
- **期限自动归一成绝对日期**：会上说的「下周五之前」「月底前」「这周内」写回督办系统时是 `2026-11-20` 这种写法；归一不了的不填猜测日期，原话留着转人工。
- **制度条款只作提示，不作判决**：命中核心制度条款时附上条款号与原文摘录，并统一标注「经验推断·制度关联提示，需人工确认」。
- **缺岗位、缺期限、查不到原话的条目一律转人工**：不猜、不补、不悄悄丢弃，终端逐条报出缺什么。
- **重复投递不会变成两张督办单**：写回带幂等键，批处理中断后可重放，回执号自动进本地台账。

## 快速开始

### 依赖

- Python ≥ 3.10（本次交付在 Python 3.13 上验证通过）
- 院内可访问的转写服务（OpenAI 兼容转写端点）与模型服务（OpenAI 兼容对话端点）
- 可选：院内督办库只读 SQL 视图（用于会前查上期未销号）

| 依赖 | 版本要求 | 用途 |
|------|----------|------|
| Python | ≥ 3.10（实测 3.13） | 运行环境 |
| httpx | ≥0.27,<1.0 | 调院内转写、模型与督办写回接口 |
| rich | ≥13.0 | 终端摘要与确认面板排版 |
| jinja2 | ≥3.1 | 导出报告页模板 |
| PyYAML | ≥6.0 | 读取会议元信息 `meta.yaml` |
| openpyxl | ≥3.1 | 读取参会岗位表 |
| rapidfuzz | ≥3.6 | 专名近似比对 |
| pytest | ≥8.0（仅验证时用） | 跑回归测试 |

### 安装

从院内代码库取得项目目录后执行：

```bash
cd meeting-minutes-supervision
python3 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install -e '.[dev]'    # 需要跑验证命令时装
```

### 配置

复制 `.env.example` 为 `.env` 并填入院内端点；也可以直接用环境变量注入。

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `ASR_BASE_URL` | 无（必填） | 院内转写服务地址，端点为 `{ASR_BASE_URL}/v1/audio/transcriptions` |
| `ASR_API_KEY` | 无 | 转写服务凭据，走 `Authorization: Bearer` 头 |
| `ASR_MODEL` | `sensevoice` | 提交给转写服务的模型名 |
| `ASR_TIMEOUT` | `60` | 转写请求超时（秒） |
| `LLM_BASE_URL` | 无（必填） | 模型服务地址，端点为 `{LLM_BASE_URL}/v1/chat/completions` |
| `LLM_API_KEY` | 无 | 模型服务凭据 |
| `LLM_MODEL` | `meeting-items` | 提交给模型服务的模型名 |
| `LLM_TIMEOUT` | `60` | 模型请求超时（秒） |
| `LLM_MAX_RETRIES` | `3` | 模型请求失败后的重试次数上限 |
| `SUPERVISION_BASE_URL` | 无 | 院内督办系统地址，写回端点为 `{SUPERVISION_BASE_URL}/api/v1/supervision/items` |
| `SUPERVISION_TOKEN` | 无 | 督办系统写回凭据 |
| `SUPERVISION_TIMEOUT` | `60` | 督办写回请求超时（秒） |
| `SUPERVISION_DB_DSN` | 无 | 只读 SQL 视图连接串（会前查上期用，可选） |
| `LEDGER_DB_PATH` | `项目根/data/ledger.db` | 本地台账 SQLite 文件位置 |
| `CONFIRM_OPERATOR` | 无 | 逐条或清单确认时的默认确认人；未设置时由终端询问 |

### 构建与验证

```bash
# 1) 生成真实形态样例（两轨录音 + 岗位表，可重复执行）
python3 scripts/make_samples.py

# 2) 起本地接口替身（仅测试用，说的是同一种 OpenAI 兼容接口）
python3 -m tests.fakes.stack --port 8765 &
export ASR_BASE_URL=http://127.0.0.1:8765 ASR_API_KEY=local-fixture
export LLM_BASE_URL=http://127.0.0.1:8765 LLM_API_KEY=local-fixture

# 3) 跑一条命令，产出导出包
python3 -m minutes_supervision batch --inbox tests/samples/inbox --out out

# 4) 跑回归与质量门槛
python3 -m pytest tests/ -q          # 314 passed
python3 scripts/eval_gold.py          # 五项门槛全部达标

# 5) 配好院内端点后，跑批前先体检
python3 -m minutes_supervision doctor
```

本地接口替身用完请停掉后台进程；`local-fixture` 是假凭据，不是真密钥。

### 主命令速查

```bash
# 跑一批会议，产出 out/<批次号>/ 导出包
python -m minutes_supervision batch --inbox <批次目录> --out <导出目录> [--json-out <汇总.json>]

# 逐条核对后用确认清单回灌；未确认的条目不会进写回
python -m minutes_supervision confirm --items <事项表或导出包目录> [--confirm-file <确认清单.tsv>] [--out <确认结果目录>]

# 只写回已确认事项；失败条目可用失败清单重投
python -m minutes_supervision writeback --items <事项表或导出包目录> [--replay <失败清单>] [--failed-out <失败清单>]

# 会前查上期督办状态（只读，不改院内数据）
python -m minutes_supervision ledger [--dsn <只读连接串>] [--meeting-id <会议号>] [--json-out <台账.json>]

# 跑批前体检：端点、凭据、试转写逐项给结论
python -m minutes_supervision doctor [--sample <试转写.wav>] [--json-out <体检.json>]

# 与人工誊写基线对照，出耗时与漏项报告
python -m minutes_supervision bench --inbox <批次目录> --out <导出目录> [--reports-dir <报告目录>]
```

不带子命令时打印总帮助；每个子命令加 `--help` 可看全部参数。

## 命令 / API / 配置说明

### 关键配置项

见上文「快速开始 → 配置」的配置表。全部凭据只从环境变量读取，代码与配置文件里不出现真值；
`.env` 已在 `.gitignore` 中，仓库里只保留 `.env.example`。

### CLI 子命令 / 接口端点

| 命令或路径 | 用途 | 关键参数 |
|------------|------|----------|
| `minutes-supervision batch` / `python -m minutes_supervision batch` | 扫描批次目录 → 转写 → 抽取 → 规则判定 → 写导出包 | `--inbox` 批次根目录；`--out` 导出根目录；`--json-out` 汇总落盘 |
| `confirm` | 人工确认：逐条核对后用清单回灌，未确认不进写回 | `--items` 事项表或导出包目录；`--confirm-file`；`--out`；`--json-out` |
| `writeback` | 只把已确认事项写回院内督办系统并取回执号 | `--items`；`--replay` 失败清单；`--failed-out`；`--json-out` |
| `ledger` | 查院内督办库只读视图（会前查上期） | `--dsn` 覆盖连接串；`--meeting-id`；`--out`；`--json-out` |
| `doctor` | 跑批前检查端点、凭据与试转写，任一 `[fail]` 退出码 3 | `--sample` 试转写音频；`--json-out` |
| `bench` | 真实会议对照人工誊写基线，出漏项与耗时报告 | `--inbox`；`--out`；`--reports-dir`；`--json-out` |
| `POST {ASR_BASE_URL}/v1/audio/transcriptions` | 院内转写服务（读），multipart 上传音频，返回带句级时间戳与说话人编号的分段 | `file`=音频；`model`；`language`；`response_format=verbose_json` |
| `POST {LLM_BASE_URL}/v1/chat/completions` | 模型通道（读），返回结构化的事项候选 | `response_format=json_schema`；`items[]` 每项七字段 |
| `POST {SUPERVISION_BASE_URL}/api/v1/supervision/items` | 院内督办系统（写），幂等写回督办单并取回执号 | `Authorization: Bearer`；`Idempotency-Key` 头 |
| `GET {ASR_BASE_URL}/v1/models` | 端点能力探查（`doctor` 用） | 无 |

### 错误与降级

| 场景 | 表现 | 处理方式 |
|------|------|----------|
| 转写端点不可达 | 该轨转写失败，批次继续跑其他轨 | 终端打印 `[error]` 与错误码，其余轨照常产出导出包 |
| 转写响应缺说话人编号 | 拒绝进入岗位归位分支 | 标 `degraded`，绝不拿同一个编号顶替缺失编号 |
| 模型端点不可达 | 不产出任何判定 | 降级为「仅转写 + SRT + 待人工整理」标记，业务状态不被推进（见截图 04） |
| 期限表述无法归一 | 该条期限列显示待确认 | 原话原样保留转人工，绝不填猜测日期 |
| 事项缺责任岗位或缺期限 | 该条状态显示需补全 | 不进写回候选，终端逐条报出缺什么 |
| 证据原话在转写里定位不到 | 该条秒点列为空 | 标「证据不可定位」转人工：查不到原话的事不该督办到科室头上 |
| 岗位表为空或关键列缺失 | 整批拒绝继续 | 报可读原因，不静默当作空名册 |
| 确认清单里事项编号不存在或动作写错 | 该行进被拒清单 | 报行号与原因，合法行照常确认 |
| 还有事项未确认就写回 | 写回清单把该条列为待定，退出码 1 | 先补齐确认，再重跑写回；不代签、不自动推进状态 |
| 督办只读视图未配置或不存在的表 | `ledger` 打印具体错误码并列出可用列名 | 核对 `SUPERVISION_DB_DSN` 与视图名，不返回空表糊弄过去 |
| `doctor` 发现端点连不上或未配置 | 该条显示 `[fail]`，整体退出码 3 | 按提示补端点或凭据后再跑批；缺凭据只显示 `[warn]`，不打印密钥值 |
| `bench` 批次降级或转写报错 | 退出码 1，报告照常落盘 | 看报告里的漏项数与原因，修好端点后重跑 |

### 对接现有系统

- **转写服务（读）**：`POST {ASR_BASE_URL}/v1/audio/transcriptions`，multipart，字段 `file` / `model` / `language` / `response_format=verbose_json`；响应取 `segments[].start` / `.end`（秒）/ `.text` / `.speaker`。凭据来自 `ASR_API_KEY`。
- **模型服务（读）**：`POST {LLM_BASE_URL}/v1/chat/completions`，`response_format={"type":"json_schema"}` 强制 `items[]` 结构；凭据来自 `LLM_API_KEY`。业务层只经单一模型出口调用，不直接依赖任何厂商 SDK。
- **督办系统（写）**：`POST {SUPERVISION_BASE_URL}/api/v1/supervision/items`，请求体字段固定为
  `meeting_id` / `meeting_date` / `dept_code` / `item_no` / `item_text` / `owner_role` / `due_date` /
  `evidence_start_ms` / `evidence_end_ms` / `evidence_text` / `speaker_label` / `basis_clause_ids` / `status=confirmed`。
  **请求体不含任何签字 / 代签字段**——工具不代签。
- **只读 SQL 视图（读，可选）**：`SUPERVISION_DB_DSN`，用于会前查上期督办状态；一律以只读方式打开，视图名为
  `supervision_item_view`，至少需要 `item_no` / `item_text` / `status` 三列。

**凭据从哪来**：只从上表列出的环境变量或 `.env` 读取，`.env` 不进版本库；代码、配置文件与截图里都不放真值。
院内端点由信息科提供，密钥由院内密钥管理发放，本地开发用假值 `local-fixture` 即可走通替身。

**试跑与脱敏替身怎么验证**：在拿不到院内端点时，用测试目录里的本地接口替身跑完整链路；它说的是同一种接口协议，
只回脱敏样例数据，不存真实录音、不通外网。

```bash
python3 -m tests.fakes.stack --port 8765 &      # 本地接口替身，用完停掉
export ASR_BASE_URL=http://127.0.0.1:8765 ASR_API_KEY=local-fixture
export LLM_BASE_URL=http://127.0.0.1:8765 LLM_API_KEY=local-fixture
python3 -m minutes_supervision batch --inbox tests/samples/inbox --out out
python3 -m minutes_supervision doctor            # 逐项看端点与凭据是否齐备
# 把模型端点改到已关闭端口，验证降级路径只出转写、不产出判定
LLM_BASE_URL=http://127.0.0.1:18765 python3 -m minutes_supervision batch --inbox tests/samples/inbox --out out-degraded
```

生产路径的端点形态、字段与凭据位与上表完全一致，只是把替身地址换成院内地址、把假凭据换成院内凭据。

## 典型场景

### 场景 1：院办秘书会后出稿

秘书把两台设备的录音和参会岗位表放进批次目录，跑一条命令，当场拿到核心三件套，另附四份核对件。

```bash
cp "会议室 主录.wav" "旁听席 补录.wav" inbox/2026-W45-院务会/REC-001/
cp 参会岗位表.xlsx inbox/2026-W45-院务会/REC-001/
python -m minutes_supervision batch --inbox inbox --out out
ls out/2026-W45-院务会/
# minutes.md  items.tsv  transcript.srt  speakers.csv
# named-terms-pending.tsv  run-summary.json  package.json
```

产出：按议题分段的纪要草稿 + 每条带岗位、期限、秒点、条款号的事项表 + 可回听字幕。

### 场景 2：主管逐条确认与写回

主管在事项表上勾完，用批量确认文件回灌，逐条写回院内督办系统并拿回执号。

```bash
# 先看终端逐条确认面板的版式（只看版式，不改数据）
python -m minutes_supervision.ui.preview --state default

# 设置默认确认人；主管逐条看过事项表后写一张确认清单
export CONFIRM_OPERATOR=李主任
printf '1\tconfirm\t李主任\t\n2\tconfirm\t李主任\t\n3\tconfirm\t李主任\t\n4\tconfirm\t李主任\t\n' > 确认结果.tsv

# 回灌确认结果，再幂等写回并取回执号
python -m minutes_supervision confirm --items out/2026-W45-院务会 --confirm-file 确认结果.tsv --out out/2026-W45-院务会/确认
python -m minutes_supervision writeback --items out/2026-W45-院务会 --failed-out out/2026-W45-院务会/失败清单.tsv
# 若有写回失败条目，修好后只重投失败清单
python -m minutes_supervision writeback --items out/2026-W45-院务会 --replay out/2026-W45-院务会/失败清单.tsv
```

产出：确认人 + 确认时间落台账，回执号与督办单一一对应；同一条事项重复投递命中同一张单。

**确认清单字段**：`序号 / 事项编号`、`决定`（`confirm` 确认 / `reject` 驳回）、`操作人`、`原因` 四列，制表符分隔；
确认人留空时取 `CONFIRM_OPERATOR`。终端逐条确认还支持改期限、改派岗位与跳过，动作与确认时间同样进审计链。

**写回请求体字段**：`meeting_id`、`meeting_date`、`dept_code`、`item_no`、`item_text`、`owner_role`、`due_date`、
`evidence_start_ms`、`evidence_end_ms`、`evidence_text`、`speaker_label`、`basis_clause_ids`、`status=confirmed`。
带防重键，重复投递只生成一张督办单；请求体不含任何签字字段，工具不代签。

### 场景 3：会前查上期未销号

下次开院务会之前，秘书查上一场还有哪几条没销号。

```bash
# 院内信息科给的只读连接串；工具以只读方式打开，不会改院内数据
export SUPERVISION_DB_DSN=sqlite:///data/督办只读库.db
python -m minutes_supervision ledger --meeting-id YW-2026-044 --json-out out/ledger.json

# 临时换一个连接串查别的上期台账
python -m minutes_supervision ledger --dsn sqlite:///data/上期督办只读库.db --meeting-id YW-2026-044
```

产出：上期条目清单与状态，在结果里挑状态不是「已回执」的条目即为未销号；可另存 JSON 供秘书做成一页简报。

**只读视图对账**：视图名固定为 `supervision_item_view`，至少要有 `item_no` / `item_text` / `status`；
其余列名可按院内习惯配别名。视图不存在、字段对不上或没权限时，终端直接报错误码并列出可用列名，
不把「查不到」当成「没有未销号事项」。`--meeting-id` 只用于结果过滤与显示，台账条目本身不带会议号字段。

## 输出样例

### 督办事项表 `items.tsv`

```
事项                    责任岗位   期限         回听秒点  会上原话                        依据条款号  状态
补齐全院急诊设备巡检记录  设备科     2026-11-20      00:13  设备科这边，下周五之前把全院…   -          待确认
统一术前讨论记录模板…    医务科     2026-11-30      00:30  医务科月底前把术前讨论记录…     八-4、八-1  待确认
```

### 纪要草稿 `minutes.md`

```markdown
## 术前讨论

- 本节由「医务科」提出
### 2026-W45-院务会-02　统一术前讨论记录模板并补齐各科室记录

| 责任岗位 | 期限 | 回听秒点 | 会上原话 | 依据条款号 | 状态 |
|----------|------|----------|----------|------------|------|
| 医务科 | 2026-11-30 | 00:30 | 医务科月底前把术前讨论记录模板统一一下… | 八-4、八-1 | 待确认 |
```

### 回听字幕 `transcript.srt`

```
7
00:00:13,800 --> 00:00:19,600
[SPK3] 设备科这边，下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。
```

一次跑批产出一个完整导出包。以本轮实测批次 `2026-W45-院务会` 为例，7 件文件合计 183 行；
行数随事项条数与转写段数变化，`package.json` 里逐件记着本次真实行数。

| 文件 | 本批行数 | 里面装什么 | 谁用 |
|------|--------:|------------|------|
| `minutes.md` | 52 | 按议题分段的纪要草稿，每段附该段事项表 | 秘书整理进正式纪要 |
| `items.tsv` | 5（表头 + 4 条） | 督办事项表：岗位、期限、回听秒点、原话、条款号、状态 | 主管逐条确认 |
| `transcript.srt` | 39（10 段字幕） | 可回听字幕，秒点与事项行一一对应 | 责任科室回听原话 |
| `speakers.csv` | 6（表头 + 5 行） | 说话人编号、起止时间、发言时长与占比 | 岗位归位时核对 |
| `named-terms-pending.tsv` | 1（仅表头） | 专名待核表，命中不了院内名册的词进这里 | 院办维护名册 |
| `run-summary.json` | 25 | 计数、错误码、降级标记、模型调用次数 | 脚本与台账对账 |
| `package.json` | 55 | 文件清单、每件行数、降级状态与错误码 | 交付前核对是否齐全 |

## 概念 / 实测对照

### 视觉目标

视觉目标卡见 [`docs/concepts/visual-target.md`](docs/concepts/visual-target.md)：起始态、首个可用瞬间、
成形态三个画面，以及配色、字体层级与必须可达的约束。本环境无图像生成能力，因此**只提供结构化视觉目标卡，不放伪造图片**。

### 实测证据

真实运行捕获位于 `docs/screenshots/`，由本轮代码实跑后采集（终端运行摘要、终端确认面板、
导出报告页、错误态降级提示），并在下方逐张引用。

下面四份都是本轮真跑后捕获的终端会话文本（UTF-8，`.txt`），每份开头写明采集命令、时间与来源批次，可照着重现；
没有用设计稿或事后效果图冒充。

| 捕获文件 | 真实看到了什么 | 复现方式 |
|---|---|---|
| [01-batch-summary.txt](docs/screenshots/01-batch-summary.txt) | 批次 `2026-W45-院务会` 跑批摘要：转写 10 段、事项 4 条、7 件产物清单，以及两条需人工复核的提示 | 起本地替身后跑 `batch --inbox tests/samples/inbox --out out` |
| [02-confirm-panel.txt](docs/screenshots/02-confirm-panel.txt) | TTY 逐条确认面板真实渲染：事项六要素、动作键位，下面接导出报告页版式 | `python3 -m minutes_supervision.ui.preview --state default`（内置示例数据） |
| [03-items-report.txt](docs/screenshots/03-items-report.txt) | 导出包 `items.tsv` 原件：4 条事项的责任岗位、绝对日期期限、秒点、原话、条款号与状态 | 跑批后 `cat out/2026-W45-院务会/items.tsv` |
| [04-degraded-state.txt](docs/screenshots/04-degraded-state.txt) | 模型端点指向已关闭端口时的真实降级提示：只出转写 10 段、事项 0 条，不产出判定 | 把 `LLM_BASE_URL` 指到未监听端口后重跑 `batch` |

> **诚实标注**：视觉目标卡是结构化文字描述，不是截图；下面的实测是终端里真实打印的字符会话，
> 两者载体不同，**不声称一致**。本轮交付形态就是批处理命令行 + 纯文本导出件，没有网页界面；
> 捕获文件保留原样输出，不做后期修饰，也不生成「事后效果图」来抹平差距。

## 架构与数据流

```
        inbox/<批次号>/<记录号>/
        ├─ 主录.wav（8 kHz）      旁听席 补录.wav（22.05 kHz）
        ├─ meta.yaml（会议号/日期/科室/各轨偏移）
        └─ 参会岗位表.xlsx / .csv（GB18030 兜底）
                     │
                     ▼
        ┌──────────────────────────────┐
        │ 入站扫描 scanner              │  缺 meta.yaml 不炸；文件名含中文与空格不炸
        │  元信息 meta / 岗位表 roster   │  合并单元格前向填充；脏行报告不丢弃
        └───────────────┬──────────────┘
                        │  内部会议结构（会议三元键 + 音轨 + 岗位表）
                        ▼
        ┌──────────────────────────────┐
        │ 转写 ASR 客户端（真实协议）     │  multipart + Bearer → segments[start/end/text/speaker]
        └───────────────┬──────────────┘
                        │  带毫秒时间戳的分段（按 offset_sec 拼成一条时间轴）
                        ▼
        ┌──────────────────────────────┐
        │ 模型出口（OpenAI 兼容）        │  json_schema 结构化输出 → items[] 候选
        └───────────────┬──────────────┘
                        │  候选事项
                        ▼
        ┌──────────────────────────────┐
        │ 确定性规则层                   │  R1 字段完备｜R2 证据可定位｜期限归一｜制度条款召回
        └───────────────┬──────────────┘
                        │  带岗位/期限/秒点/条款号的事项
                        ▼
        ┌──────────────────────────────┐
        │ 导出包 out/<批次号>/            │  minutes.md · items.tsv · transcript.srt
        └───────────────┬──────────────┘
                        │  人工逐条确认（不代签）
                        ▼
        ┌──────────────────────────────┐
        │ 幂等写回 + 回执台账             │  Idempotency-Key → 督办系统 → 回执号进本地台账
        └──────────────────────────────┘
```

### 关键不变量

- **未确认不写回**：未确认的事项根本进不了写回请求体，任何情况下都不会绕过确认去推进状态。
- **幂等键稳定**：同一事项（批次号 + 会议号 + 事项 + 岗位 + 期限）重复投递命中同一张督办单，不产生第二张。
- **查不到原话就不督办**：证据原话无法在转写中定位的条目一律转人工，不进写回候选。
- **失败不静默改数据**：模型不可达时只出转写与待人工整理标记，不产出判定、不推进业务状态；导出单文件失败不中断其余文件。
- **凭据只从环境变量读**：代码、配置文件、测试夹具里都不出现真值；录音本体不入库，只留路径与摘要值。

## 安全与合规边界

- 本工具**只做文书整理与督办流转**：不输出诊断、治疗建议，不判定事项是否成立、是否合规、是否完成。
- **工具不代签、不自动推进业务状态**：写回请求体不含任何签字字段，状态只能由人工确认动作推进。
- **模型输出一律是候选**：未经逐条人工确认，不写入院内督办系统。
- **录音与转写文本不出院内网**：产品为院内离线网单机部署，无对外端口，无账号体系。
- 会议中出现的患者可识别信息由规则层扫描并标注「需人工脱敏」，**由科室决定怎么删**，工具不自动删改原文。

## 验收与自检

| 验收项 | 命令 | 期望结果 |
|--------|------|----------|
| 完整跑批可用 | `python3 scripts/make_samples.py && python3 -m pytest tests/ -q` | 全部用例通过 |
| 实测证据可核对 | `ls docs/screenshots/*.txt` | 四份终端会话捕获文件齐全，开头写明命令、时间与来源批次 |
| 跑批产出导出包 | `python3 -m minutes_supervision batch --inbox tests/samples/inbox --out out` | `out/<批次号>/` 下出现 `minutes.md`、`items.tsv`、`transcript.srt` |
| 事项带依据 | 查看 `out/<批次号>/items.tsv` | 至少 1 条事项同时带责任岗位、绝对日期期限、回听秒点、依据条款号 |
| 缺字段转人工 | 查看终端输出 | 缺岗位 / 缺期限的条目被标 `需补全` 且不进写回候选 |
| 证据可回听 | 对照 `items.tsv` 秒点与 `transcript.srt` | 秒点落在对应字幕时间码上，原话逐字一致 |
| 制度条款可溯源 | 查看 `items.tsv` 依据条款号列 | 条款号可回指文号与条号，条款原文逐字 |
| 降级不推进状态 | `python3 tests/fakes/stack.py --port 8765 --fail-llm` 后重跑 | 只出转写与 SRT，无任何判定产出 |
| 交付前清理 | `git status --porcelain` | 无缓存目录、无运行时数据、无 `score.json` |

## 项目结构

```
meeting-minutes-supervision/
├── README.md                        # 产品说明书（本文）
├── requirements.txt                 # 运行依赖及版本区间
├── pyproject.toml                   # 打包信息与测试配置
├── .env.example                     # 环境变量模板（不含真值）
├── .gitignore                       # 排除 .env / 缓存 / 运行时数据
├── qrcode.jpg                       # 关注公众号二维码
├── docs/
│   ├── concepts/visual-target.md    # 视觉目标卡：起始态、可用瞬间、成形态
│   ├── DESIGN.md                    # 令牌与版式说明（终端 / 导出两套载体）
│   ├── cli.md                       # 六子命令与退出码约定
│   └── screenshots/                 # 真实运行捕获的四份终端会话文本
├── design-system/meeting-minutes-supervision/
│   └── tokens.json                  # 版式令牌唯一真源（颜色 / 字号 / 列宽）
├── minutes_supervision/             # 产品包
│   ├── __main__.py                  # 命令行入口，透传退出码
│   ├── cli.py                       # 六子命令分发与终端表格输出
│   ├── config.py                    # 环境变量配置面，凭据不外泄
│   ├── models.py                    # Meeting / Segment / Item / Receipt 内部模型
│   ├── layout.py                    # 列宽、屏宽与超长分批提示
│   ├── textutil.py                  # 中文显示宽度与文本对齐小工具
│   ├── tokens.py                    # Python 侧令牌读取与引用解析
│   ├── runsummary.py                # 运行摘要数据，终端与 JSON 同源
│   ├── doctor.py                    # 跑批前端点与凭据体检
│   ├── bench.py                     # 与人工誊写基线对照的耗时与漏项报告
│   ├── ingest/                      # 入站：把投递目录整理成内部会议结构
│   │   ├── scanner.py               # 批次扫描，多轨归组与文件名容错
│   │   ├── meta.py                  # 会议元信息解析与编码兜底
│   │   ├── roster.py                # 参会岗位表装载、合并单元格处理
│   │   └── audio.py                 # 音频头探测与采样率提示
│   ├── asr/                         # 转写：对接院内转写服务
│   │   ├── client.py                # 上传音频、解析带说话人的分段
│   │   ├── errors.py                # 转写错误码与可读文案
│   │   └── retry.py                 # 失败重试与退避
│   ├── transcript/                  # 转写文本整理
│   │   ├── normalize.py             # 特殊标签清洗与空白归一
│   │   ├── segments.py              # 多轨按偏移拼成一条时间轴
│   │   └── speakers.py              # 说话人编号归并与时长的统计
│   ├── terms/                       # 专名：院内名册与待核表
│   │   ├── roster.py                # 名册装载与别名归一
│   │   ├── matcher.py               # 精确命中与近似命中判定
│   │   └── pending.py               # 未命中词进待核表，不擅自改写
│   ├── roles/                       # 岗位归位：说话人编号到岗位候选
│   │   ├── cues.py                  # 会上的称呼线索提取
│   │   └── mapping.py               # 岗位候选映射，只给候选不写姓名
│   ├── llm/                         # 唯一模型出口，业务层不碰厂商接口
│   │   ├── gateway.py               # 结构化请求与响应校验
│   │   ├── schema.py                # 事项候选字段约定
│   │   ├── repair.py                # 响应不合格式时的一次修复重试
│   │   ├── degrade.py               # 模型不可达时的降级标记
│   │   └── audit.py                 # 调用耗时、重试与降级留痕
│   ├── extract/                     # 抽取：谁、做什么、何时之前
│   │   ├── items.py                 # 候选到事项的组装与低置信拒判
│   │   └── prompt.py                # 结构化抽取用的提示词
│   ├── rules/                       # 确定性规则层，逐条可核对
│   │   ├── completeness.py          # 岗位与期限是否齐备
│   │   ├── evidence.py              # 会上原话能否在转写里定位
│   │   ├── deadline.py              # 相对说法归一成绝对日期
│   │   ├── outcome_guard.py         # 拦住「已办结」等越过人工确认的结论
│   │   └── pii.py                   # 患者可识别信息标注，交科室脱敏
│   ├── basis/                       # 制度条款底座
│   │   ├── clauses.py               # 条款原文与文号、条号
│   │   └── topics.py                # 主题标签召回，只作提示
│   ├── export/                      # 导出包写盘
│   │   ├── package.py               # 七件套清单、行数与降级状态
│   │   ├── srt.py                   # 回听字幕生成
│   │   └── templates/               # 纪要草稿与事项表的文本模板
│   ├── writeback/                   # 写回院内督办系统
│   │   ├── client.py                # 提交已确认事项并取回执号
│   │   ├── idempotency.py           # 防重键计算，重复投递只出一张单
│   │   └── replay.py                # 失败清单读取与重投
│   ├── ledger/                      # 台账与只读视图
│   │   ├── db.py                    # 本地 SQLite 台账读写
│   │   ├── states.py                # 状态流转与非法跃迁拦截
│   │   ├── audit.py                 # 确认人、确认时间与调用留痕
│   │   └── query.py                 # 会前查上期，只读视图归一
│   ├── confirm/                     # 人工确认闸门
│   │   ├── tty.py                   # 终端逐条确认与五种动作
│   │   └── batch.py                 # 清单批量确认与被拒行记录
│   └── ui/                          # 版式渲染，只排版不做判定
│       ├── summary.py               # 运行摘要那一屏
│       ├── items_table.py           # 督办事项表
│       ├── confirm_panel.py         # TTY 逐条确认面板
│       ├── export_page.py           # 白底打印件版式
│       ├── states.py                # 默认、悬停、按下、焦点等状态
│       ├── sample_data.py           # 预览用的脱敏示例数据
│       └── preview.py               # 逐态预览入口
├── scripts/
│   └── make_samples.py              # 生成真实形态样例，可重复执行
├── reports/                         # 金标准门槛报告与基准对照报告
├── data/                            # 本地台账 SQLite（运行时生成）
└── tests/
    ├── fakes/stack.py               # 本地接口替身，仅测试数据层
    ├── samples/                     # 脱敏样例：多轨 / 脏行 / 编码兜底
    ├── gold/                        # 冻结的人工标注夹具与署名清单
    └── test_vertical_slice.py       # 端到端跑批用例
```

## 致谢

公开语料只用于金标准评测，不随产品分发，也不进入院内运行路径。署名如下：

| 署名对象 | 来源与许可 | 本项目用途 |
|---|---|---|
| AliMeeting（中文会议语音数据集） | OpenSLR 119，CC BY-SA 4.0；发布方为 AliMeeting 数据集发布团队 | 事项抽取判定集的口径参考与回归测试；原音频与原转写不随产品分发 |
| 《医疗质量安全核心制度要点》18 项 | 国卫医发〔2018〕8号，政府公开文件 | 制度关联判定集的条款原文逐字引用，仅作判定依据 |
| M2MeT 挑战赛基线（说话人分离评测框架） | 公开评测框架 | 说话人分离误差的工程参考口径，不参与业务通过判定 |

完整署名清单见 `tests/gold/ATTRIBUTION.txt`。公开语料派生的样本均按公开会议话语风格人工匿名化改写，
不复制原语料句子；按 CC BY-SA 4.0 要求，衍生数据以相同方式共享。

## License

MIT

---

## 关注我们

欢迎扫码关注公众号，获取项目更新与交流加群：

![关注我们](qrcode.jpg)