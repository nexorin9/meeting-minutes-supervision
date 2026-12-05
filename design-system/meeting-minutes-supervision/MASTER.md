# Design System Master File

> **LOGIC:** 本项目是批处理 CLI，无常驻界面。视觉规则以本文件与 `docs/DESIGN.md` 为准，
> 令牌以 `design-system/meeting-minutes-supervision/tokens.json` 为唯一真源。
> 若某个页面另有 `design-system/pages/<name>.md`，以该文件为准；否则严格遵循本文件。

---

**Project:** 院务会议纪要督办系统（Meeting Minutes Supervision）
**Generated:** 2026-11-19（`cf_ui_ref.py --design-system`，随后按 `uis/UI_BASELINE.md` 改写）
**Category:** 终端会话 + 导出报告页
**Token files:** `tokens.json`（W3C Design Tokens Community Group JSON）
**Design Dials:** Variance 5/10（Balanced） | Motion 4/10（Standard） | Density 7/10（Standard）

---

## Global Rules

### 载体与分层

```
原始层  color / font / font-size / space / radius / shadow / duration / table / column-width / alignment
   ↓  {color.terminal.text} 引用
角色层  role.terminal / role.export
   ↓  minutes_supervision/tokens.py 读取并解析引用
Python  tokens.TERMINAL_BG / tokens.EXPORT_COLUMNS / tokens.FONT_SIZE …
```

改值只改 `tokens.json`，代码不动。改写口径见 `docs/DESIGN.md`。

### Color Palette

终端会话（深色）：

| Role | Hex | 用途 |
|------|-----|------|
| 终端底色 | `#11161C` | 会话背景 |
| 次级底色 | `#161C24` | 卡片 / 分组块 |
| 正文色 | `#D7DEE8` | 事项正文、标题 |
| 次要文字 | `#8B97A6` | 说明、来源、列头 |
| 占位文字 | `#5D6875` | 禁用态、占位 |
| 分隔线 | `#2E3947` | 表头横线、分节线 |
| 强调色 | `#7FB2FF` | 回听秒点、依据条款号、关键计数 |
| 警示色 | `#E8B04B` | 待确认、待补全、临界 |
| 错误色 | `#E06C6C` | 端点不可达、字段缺失、失败条目 |
| 通过色 | `#7FCB9A` | 已确认、已写回、已回执 |
| 说明色 | `#7FC8D8` | 降级说明、批注 |

导出报告页（白底打印件）：

| Role | Hex | 用途 |
|------|-----|------|
| 页面底色 | `#FFFFFF` | 报告页背景 |
| 斑马纹 | `#F6F8FA` | 隔行底纹 |
| 表头底色 | `#F1F4F7` | 表头 |
| 正文色 | `#1A1F24` | 事项正文 |
| 次要文字 | `#5B6670` | 列头说明、来源标注 |
| 占位文字 | `#98A2AC` | 「待指认」「待确认」 |
| 分隔线 | `#E3E7EA` | 发丝线 |
| 强调色 | `#175CD3` | 依据秒点列、依据条款号 |
| 警示色 | `#B54708` | 待确认状态 |
| 错误色 | `#B42318` | 需人工脱敏、失败条目 |
| 通过色 | `#067647` | 已回执状态 |
| 说明色 | `#0E7090` | 「经验推断·需人工确认」标注 |

**Color Notes:** 主色只用于关键数据与主操作，不用作大面积底色；告警一律走语义四色。
颜色不单独承载含义，状态必须同时带文字（「待确认」「需补全」「已回执」）。

### Typography

- **中文栈:** PingFang SC / HarmonyOS Sans SC / Source Han Sans SC / Noto Sans CJK SC / Microsoft YaHei
- **等宽栈:** JetBrains Mono / Menlo / SF Mono / Consolas（只给数字列、秒点、条款号与编码列）
- **不引联网字体:** 院内网通常出不去。
- **字号阶梯:** 11 / 12 / 13 / 14 / 16 / 20 / 26 / 32（基数 14，正文不小于 12）
- **行高:** 标题 1.25、正文 1.5、表格 1.35、数字卡片 1.1
- **字重:** 只用 400 / 500 / 600

### Spacing Variables

*4 为基数，8 为主格。*

| Token | Value | Usage |
|-------|-------|-------|
| `--space-1` | `4px` | 图标与文字间距 |
| `--space-2` | `8px` | 相邻控件、紧凑单元格 |
| `--space-3` | `12px` | 表单行内间距 |
| `--space-4` | `16px` | 卡片内边距、常规区块间距 |
| `--space-5` | `20px` | 宽松内边距、页面边距 |
| `--space-6` | `24px` | 区块之间 |
| `--space-8` | `32px` | 大区块之间 |
| `--space-10` | `40px` | 页面顶部留白 |

### Radius & Shadow

| Token | Value | Usage |
|-------|-------|-------|
| `--radius-sm` | `4px` | 单元格 |
| `--radius-md` | `6px` | 按钮 |
| `--radius-lg` | `10px` | 卡片、弹层 |
| `--shadow-1` | `0 1px 2px rgba(17, 22, 28, 0.06)` | 卡片 |
| `--shadow-2` | `0 4px 12px rgba(17, 22, 28, 0.10)` | 浮层 |
| `--shadow-3` | `0 12px 32px rgba(17, 22, 28, 0.14)` | 模态 |

阴影不超过三级。

---

## Component Specs

### 终端表格（核查类产品的主界面）

- 固定表头；数值列右对齐 + `tabular-nums`；列宽取自 `column-width.terminal.items`（合计 100 列，不超一屏）。
- 过长文本截断并给出提示，原文进导出件，不静默丢弃。
- 空态给下一步动作（例如「先跑一次 batch」），不给空白页。
- 超过 200 行提示分批导出，不静默截断。

### 导出报告页

- `minutes.md` 按议题分节，节末标出该节由哪位岗位提出，附依据条款号与「需人工确认」提示。
- `items.tsv` 固定列宽（取自 `column-width.export.items`，合计 128 列），依据秒点列用强调色，数字列右对齐。
- 斑马纹 `#F6F8FA` 隔行，便于横向扫读；发丝线用 `#E3E7EA`。

### 状态与反馈

- 一屏一个主角：终端主角是运行摘要那一行计数；导出页主角是事项表的四列（事项 / 责任岗位 / 期限 / 依据）。
- 错误态给可读原因与处置建议，不显示堆栈。
- 确认成功、写回成功、单条失败各有可读反馈；失败条目给定位提示。

---

## Style Guidelines

**Style:** 克制、可核查、不装饰

**Key Effects:** 层级靠字重与色阶拉开，不靠阴影与色块。

### Page Pattern

**Pattern Name:** 运行摘要 → 事项表 → 逐条确认 → 导出

- **主操作:** 一屏一个主操作（跑批 / 确认 / 写回），不并排两个同权重按钮。
- **章节顺序:** 运行摘要 → 督办事项表 → 待确认面板 → 导出物清单。

---

## Motion

*四档时长 `120 / 180 / 240 / 320ms`，三档缓动 `in / out / in-out`。*

- 终端为批处理会话，无持续动效；只有进度条与加载指示。
- 导出报告页若引入过渡，只用于三处：按钮按下位移 1px、面板进出 240ms、视图切换 320ms。
- 导出页必须提供 `prefers-reduced-motion` 降级块，把时长降到 0 或只保留透明度变化。

---

## Anti-Patterns (Do NOT Use)

- ❌ **Emojis as icons** — Use SVG icons (Lucide / Material Symbols)
- ❌ **Missing cursor:pointer** — All clickable elements must have cursor:pointer
- ❌ **Layout-shifting hovers** — Avoid scale transforms that shift layout
- ❌ **Low contrast text** — Maintain 4.5:1 minimum contrast ratio
- ❌ **Instant state changes** — Always use transitions (150-300ms)
- ❌ **Invisible focus states** — Focus states must be visible for a11y
- ❌ **裸色值与裸字号** — 代码里除 `0`、`1px`、`100%` 外一律走令牌

---

## Pre-Delivery Checklist

Before delivering any UI code, verify:

- [ ] No emojis used as icons (use SVG instead)
- [ ] All icons from consistent icon set (Lucide / Material Symbols)
- [ ] Focus states visible for keyboard navigation
- [ ] Terminal 正文与语义色对各自底色 ≥ 4.5:1
- [ ] `prefers-reduced-motion` respected on the export report page
- [ ] 表格数值列 `tabular-nums` 且右对齐
- [ ] 七态齐备（默认 / 悬停 / 按下 / 焦点可见 / 禁用 / 加载 / 空与错）
- [ ] 无裸色值与裸字号

---

## 医院场景覆盖（`uis/UI_BASELINE.md` 优先）

| 项 | 通用生成 | 本项目取值 |
|---|---|---|
| 主色 | 常为 `#2563EB` 这类通用蓝 | 终端 `#7FB2FF`、导出页 `#175CD3`；饱和度受控；只用于关键数据与主操作 |
| 强调色 | 常为亮橙 `#EA580C` | 至多保留一个；告警一律走语义四色 |
| 背景 | `#F8FAFC` 冷白 | 终端 `#11161C`；导出页 `#FFFFFF` + 斑马纹 `#F6F8FA` |
| 正文色 | `#1E293B` | 终端 `#D7DEE8`；导出页 `#1A1F24`；次要 `#8B97A6` / `#5B6670`；占位 `#5D6875` / `#98A2AC` |
| 字体 | 常见 Fira Code 等技术感字体 | 中文落到 PingFang SC / HarmonyOS Sans / Source Han Sans / Noto Sans CJK / Microsoft YaHei；等宽只给数字列 |
| 语义色 | 单一 destructive | 四色齐全：终端 success `#7FCB9A` / warning `#E8B04B` / error `#E06C6C` / info `#7FC8D8`；导出页 `#067647` / `#B54708` / `#B42318` / `#0E7090` |
| 字号 | 常见 16px 起 | 阶梯 11/12/13/14/16/20/26/32；正文不小于 12px |
| 间距 | 4/8/16/24 | 4 为基数 8 为主格；表格行高 32/36/44 三档 |

### 必须补齐的令牌（通用生成常为空）

- `--font-mono`：表格数字列与编码列 ✅
- `--radius-sm/md/lg`：4 / 6 / 10 ✅
- `--shadow-1/2/3`：卡片、弹层、模态三级 ✅
- `--dur-1..4` 与 `--ease-in/out/inout`：120/180/240/320ms ✅
- `--ring`：焦点环颜色，与主色一致但独立成键 ✅

### 三条红线

1. 代码里除 `0`、`1px`、`100%` 外不得出现裸值，一律走令牌。
2. 每个可交互元素必须有焦点可见样式，`outline: none` 后必须补替代方案。
3. 终端无 `prefers-reduced-motion` 需求；导出报告页必须有降级块。

### 验收

```bash
python3 cf_ui_ref.py --audit <项目根>
```

未通过项逐条修，不通过的交付视为未完成。
