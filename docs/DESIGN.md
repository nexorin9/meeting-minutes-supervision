# 院务会议纪要督办系统 · 设计令牌说明

本文件说明本产品的视觉口径与令牌来源。硬约束是 `uis/UI_BASELINE.md`；
本文按该基线逐条改写，与基线冲突时以基线为准。

## 一、适用范围与两套载体

本产品是**批处理 CLI**，没有常驻服务面板与 Web 界面。视觉输出落在两处：

| 载体 | 谁看 | 产出 |
|------|------|------|
| 终端会话 | 院办秘书跑批时、当场核对时 | 运行摘要、督办事项表、TTY 确认面板、错误与降级提示 |
| 导出报告页 | 打印、会议纪要归档、贴到督办单后 | `minutes.md`、`items.tsv`、`transcript.srt` 等导出物 |

两套载体**各有各的底色与取值**，不共用一套：终端是深色会话，导出页是白底打印件。
令牌层因此分成 `color.terminal` 与 `color.export` 两组，角色层 `role.terminal`
与 `role.export` 把同一语义映射到各自取值（`role` 层用 `{color.terminal.text}`
这样的引用实现，业务代码不感知分组）。

## 二、令牌来源与分层

唯一真源：`design-system/meeting-minutes-supervision/tokens.json`（W3C DTCG 格式）。

```
原始层  color / font / font-size / space / radius / shadow / duration / table / column-width / alignment
   ↓  引用 {color.terminal.text}
角色层  role.terminal / role.export   ← 同一语义在两套载体上的取值
   ↓  minutes_supervision/tokens.py 读取并解析引用
Python  tokens.TERMINAL_BG / tokens.EXPORT_ZEBRA / tokens.FONT_SIZE / tokens.EXPORT_COLUMNS …
```

改值只改令牌文件，代码不动。`tokens.py` 在导入时校验每个叶子都带 `$type`，
漏写类型或引用解析失败会直接抛 `TokenError`，不会带着半个令牌层跑起来。

## 三、色彩：语义色含义

主色只用于**关键数据与主操作**，不用作大面积底色；告警一律走语义四色，
不用主色代偿。

### 终端会话（深色）

| 角色 | 值 | 用在哪 |
|------|-----|--------|
| 终端底色 `TERMINAL_BG` | `#11161C` | 终端背景 |
| 正文色 `TERMINAL_TEXT` | `#D7DEE8` | 事项正文、标题 |
| 次要文字 `TERMINAL_TEXT_MUTED` | `#8B97A6` | 说明、来源、列头 |
| 占位文字 `TERMINAL_TEXT_FAINT` | `#5D6875` | 禁用态、占位 |
| 强调色 `TERMINAL_ACCENT` | `#7FB2FF` | 回听秒点、依据条款号、关键计数 |
| 警示色 `TERMINAL_WARNING` | `#E8B04B` | 待确认、待补全、临界 |
| 错误色 `TERMINAL_ERROR` | `#E06C6C` | 端点不可达、字段缺失、失败条目 |
| 通过色 `TERMINAL_SUCCESS` | `#7FCB9A` | 已确认、已写回、已回执 |
| 说明色 `TERMINAL_INFO` | `#7FC8D8` | 降级说明、批注 |

### 导出报告页（白底打印件）

| 角色 | 值 | 用在哪 |
|------|-----|--------|
| 页面底色 `EXPORT_BG` | `#FFFFFF` | 报告页背景 |
| 斑马纹 `EXPORT_ZEBRA` | `#F6F8FA` | 隔行底纹，便于横向扫读 |
| 正文色 `EXPORT_TEXT` | `#1A1F24` | 事项正文 |
| 次要文字 `EXPORT_TEXT_MUTED` | `#5B6670` | 列头说明、来源标注 |
| 占位文字 `EXPORT_TEXT_FAINT` | `#98A2AC` | 「待指认」「待确认」占位 |
| 强调色 `EXPORT_ACCENT` | `#175CD3` | 依据秒点列、依据条款号 |
| 警示色 `EXPORT_WARNING` | `#B54708` | 待确认状态 |
| 错误色 `EXPORT_ERROR` | `#B42318` | 需人工脱敏、失败条目 |
| 通过色 `EXPORT_SUCCESS` | `#067647` | 已回执状态 |
| 说明色 `EXPORT_INFO` | `#0E7090` | 「经验推断·需人工确认」标注 |

### 对比度

正文与语义色在各自底色上均达 WCAG AA 正文级（4.5:1）：终端正文 `#D7DEE8`
对 `#11161C` 约 13.5:1，强调色约 8.5:1，警示色约 9.4:1，错误色约 5.7:1；
导出页正文 `#1A1F24` 对 `#FFFFFF` 约 16:1，语义四色均在 5.5:1 以上。
占位文字 `#98A2AC` 属禁用/占位场景，不承载信息，按基线豁免。

**颜色不单独承载含义**：状态必须同时有文字（「待确认」「需补全」「已回执」），
色盲用户只靠字面就能读懂。

## 四、字号阶梯

基数 14（不是 16），中文正文不小于 12。

| 令牌 | 值 | 用在哪 |
|------|-----|--------|
| `font-size.2xs` | 11px | 辅助标记、单位 |
| `font-size.xs` | 12px | 列头、辅助说明 |
| `font-size.sm` | 13px | 表格正文、紧凑列表 |
| `font-size.base` | 14px | 正文、表单、主操作 |
| `font-size.lg` | 16px | 区块标题、强调正文 |
| `font-size.xl` | 20px | 小节标题 |
| `font-size.2xl` | 26px | 页面主标题 |
| `font-size.3xl` | 32px | 概览数字 |

行高：标题 1.25、正文 1.5、表格 1.35、数字卡片 1.1。字重只用 400 / 500 / 600。

## 五、间距、圆角、阴影

间距以 4 为基数、8 为主格：`1=4px 2=8px 3=12px 4=16px 5=20px 6=24px 8=32px 10=40px`。

圆角三级：`sm=4px`（单元格）、`md=6px`（按钮）、`lg=10px`（卡片/弹层）。
阴影三级，`shadow-1/2/3` 对应卡片、浮层、模态，**不超过三级**。

## 六、字体

```
sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "HarmonyOS Sans SC",
      "Source Han Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", system-ui, sans-serif
mono: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace
```

中文落到苹方 / 微软雅黑 / Noto CJK，**不引入需要联网加载的中文字体**（院内网通常出不去）。
等宽字体只用于数字列、秒点、条款号与编码列，正文不用等宽。

## 七、表格度量与列宽

行高三档 `compact 32px / standard 36px / clickable 44px`，表头 `40px`。
单批事项超过 **200 行**（`table.max-rows-before-split`）提示分批导出，不静默截断。

列宽以**显示宽度**计（汉字占两列，见 `alignment.cjk-column-width = 2`）。

### 终端列宽（`column-width.terminal.items`，合计 100 列，不超一屏）

| 列 | 宽度 | 说明 |
|----|------|------|
| 事项 | 28 | 主体 |
| 责任岗位 | 10 | |
| 期限 | 12 | |
| 回听秒点 | 8 | 右对齐 |
| 会上原话 | 24 | 过长截断，原文进导出件 |
| 依据条款号 | 10 | |
| 状态 | 8 | |

运行摘要表：`label 16 / value 28`（批次号与会议号要放得下，不许截断成「…」）。

### 导出页列宽（`column-width.export.items`，合计 128 列，供打印）

| 列 | 宽度 | 说明 |
|----|------|------|
| 事项 | 30 | |
| 责任岗位 | 12 | |
| 期限 | 12 | |
| 回听秒点 | 10 | 右对齐 |
| 会上原话 | 38 | |
| 依据条款号 | 14 | |
| 状态 | 12 | |

导出表的列宽**就是令牌值**：`export/package.py` 的 `ITEM_COLUMNS` 从
`tokens.EXPORT_COLUMNS["items"]` 取宽，改版式只改令牌文件。

## 八、七态映射

每个交互元素都要有这七态，少一态等于没做完。

| 状态 | 终端会话 | 导出报告页 | 文案要求 |
|------|----------|------------|----------|
| 默认 | `role.terminal.primary-text` | `role.export.primary-text` | — |
| 悬停 | `tint.terminal.hover` | `tint.export.hover` | — |
| 按下 | `tint.terminal.pressed`（位移 1px 等价：终端用加粗/反显） | `tint.export.selected` | — |
| 焦点可见 | `tint.terminal.focus-ring` | `tint.export.focus-ring` | 焦点环与相邻色 ≥3:1 |
| 禁用 | `tint.terminal.disabled-bg` + `tint.terminal.disabled-text` | `tint.export.disabled-text` | 禁用项要说明为什么禁 |
| 加载 | `tint.terminal.loading-bar` 分段进度（转写/抽取/规则/导出） | `tint.export.loading-bar` | 超 400ms 给反馈，超 2s 给进度条 |
| 空与错 | 错：`role.terminal.failure`；空：次要文字 + 下一步动作 | 错：`role.export.failure`；空：`role.export.zebra` 区块 | 空态必须给下一步动作，不给空白页 |

错误态不显示堆栈，只给可读原因与处置建议（哪一项缺失、该找谁）。
降级态（模型不可达）走 `role.terminal.notice`，并明确写「只出转写与待人工整理标记」。

## 九、数字对齐

- 所有数值列（秒点、期限、计数、金额）**右对齐**（`alignment.numeric = right`）；
- 数值列一律等宽数字（`alignment.font-variant-numeric = tabular-nums`），
  避免上下行数字左右跳；
- 汉字按两列折算（`alignment.cjk-column-width = 2`），列宽对齐按显示宽度算，
  不按字符个数算。

## 十、动效

四档时长 `120 / 180 / 240 / 320ms`（`duration.1..4`）与三档缓动 `in / out / in-out`。
本产品是批处理 CLI，终端无持续动效；动效只用于导出报告页的过渡与进度条。
**动效不超过三处**：按钮按下位移 1px、面板进出 240ms、路由/视图切换 320ms。
降级要求：需要动画的导出页必须提供 `prefers-reduced-motion` 降级块，
把时长降到 0 或只保留透明度变化。

## 十一、渲染层：四块界面与七态落点

渲染层在 `minutes_supervision/ui/`，只管版式不管业务判定；数据由批处理灌进来。

| 模块 | 屏幕 | 主角 |
|------|------|------|
| `summary.py` | 运行摘要 | 那一行计数（转写段数 / 事项条数 / 待判定条数 / 降级条数），强调色加粗 |
| `items_table.py` | 督办事项表 | 事项、责任岗位、期限、依据四列；会上原话是次级灰字 |
| `confirm_panel.py` | TTY 确认面板 | 当前这一条的事项、岗位、期限、秒点与原话，下面一行动作键位 |
| `export_page.py` | 导出报告页版式 | 白底打印件：纪要分节 + 分节提出岗位 + 事项表 |

**一屏一个主角**：运行摘要在最上，事项表在下，确认面板最后；任何一屏只有一个
主操作（逐条确认），不出现两个同权重按钮。

### 七态在终端上的落法

| 状态 | 落点 | 独立文案 |
|------|------|----------|
| 默认 | 常规配色 | 「一屏的主角是运行摘要那一行计数」 |
| 悬停 | 指针所在行底色换成 `tint.terminal.hover` | 「指针所在行底色加深」 |
| 按下 | 行反显加粗，底色 `tint.terminal.pressed` | 「行反显并加粗，表示当前选中的条目」 |
| 焦点可见 | 当前格用焦点环色 + 下划线 | 「键盘可达」 |
| 禁用 | 整块走 `disabled-bg` + `disabled-text` | 「只出转写与待人工整理标记，不产出任何判定」 |
| 加载 | 四段进度条，进度色 `tint.terminal.loading-bar` | 「按转写、抽取、规则、导出四段报进度」 |
| 空态 | 空区块 + 下一步动作命令 | 「先跑一次 batch」 |
| 错态 | 失败色区块 + 原因与处置建议，不给堆栈 | 「检查 LLM_BASE_URL 与 LLM_API_KEY 后重跑」 |

### 表格纪律

- 列宽取令牌（`column-width.terminal.items` 合计 100 列，不超一屏）；
- 数值列（回听秒点）右对齐，终端里靠固定列宽对齐，等宽数字；
- 行间距取行高令牌（紧凑行 0 空行，可点行 1 空行）；
- **超过 200 行提示分批导出，不静默截断**（导出物同样保留全部条目）。

### 骨架页

```bash
python -m minutes_supervision.ui.preview --state hover      # 逐态查看
python -m minutes_supervision.ui.preview --state default --rows 237  # 演示超阈值提示
```

骨架页只渲染静态假数据，不接业务逻辑；真实数据由批处理任务灌进来后，
由后续的界面任务接上真实批次结果。

## 十二、纪律与机检

1. 代码里除 `0`、`1px`、`100%` 外不得出现裸色值与裸字号；一律走 `tokens.py`。
2. 图标用图标库（Lucide / Material Symbols 的 SVG），**禁止 emoji 当图标**。
3. 一屏一个主角：终端一屏的主角是运行摘要那一行计数；导出页的主角是督办事项表的
   四列（事项 / 责任岗位 / 期限 / 依据），原话摘录为次级灰字。
4. 焦点可见不许省，禁用 `outline: none` 了事。

机检：

```bash
python3 cf_ui_ref.py --audit meeting-minutes-supervision
```

令牌层自身的单测（语义键齐全、tint 取值来自令牌文件、代码里没有裸色值与裸字号）：

```bash
python3 -m pytest meeting-minutes-supervision/tests/test_tokens.py -q
```

渲染层版式单测（列宽走令牌、七态各有独立文案、超阈值提示分批导出、渲染色值
就是令牌色值）：

```bash
python3 -m pytest meeting-minutes-supervision/tests/test_ui_skeleton.py -q
```
