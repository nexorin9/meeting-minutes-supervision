# CLI 约定：六子命令与退出码

入口：`python -m minutes_supervision <子命令> [参数]`。
与源产品 `funasr <audio>... --output-dir ./output` 同构，核心形态是
`python -m minutes_supervision batch --inbox <dir> --out <dir>`：一条命令、一个输出目录。

## 退出码语义（CI 与院办脚本按此判断）

| 码 | 常量 | 含义 | 典型情形 |
|---|---|---|---|
| 0 | `EXIT_OK` | 成功 | 导出包齐备；确认清单全部确认；doctor 全 ok |
| 1 | `EXIT_BUSINESS_FAILURE` | 业务失败 | 部分条目失败、存在未确认事项、bench 批次降级 |
| 2 | `EXIT_CONFIG_MISSING` | 参数或配置缺失 | 缺 `--inbox/--out/--items`、事项表不存在、DSN 未配置 |
| 3 | `EXIT_ENDPOINT_UNREACHABLE` | 端点不可达 | ASR / 模型 / 写回端点连不上；doctor 任一 `[fail]` |

退出码常量定义在 `minutes_supervision/cli.py`，`__main__.py` 直接透传 `main()` 的返回值。

## 六个子命令

| 子命令 | 职责 | 主要参数 |
|---|---|---|
| `batch` | 跑一批会议，产出纪要草稿 + 督办事项表 + 字幕 | `--inbox`（必填）`--out`（必填）`--json-out` |
| `confirm` | 人工确认：逐条 / 批量清单，未确认不进写回 | `--items`（必填）`--confirm-file` `--out` `--json-out` |
| `writeback` | 把已确认事项写回院内督办系统 | `--items`（必填）`--replay` `--failed-out` `--json-out` |
| `ledger` | 查台账 / 督办只读视图（会前查上次） | `--dsn` `--meeting-id` `--out` `--json-out` |
| `doctor` | 跑批前检查端点与凭据，任一 fail 退出码 3 | `--sample` `--json-out` |
| `bench` | 真实会议 + 人工基线对照基准 | `--inbox`（必填）`--out`（必填）`--reports-dir` `--json-out` |

每个子命令的 `--help` 都有一行短说明；不带子命令时打印总帮助并返回 2。

## 输出约定：表格 + 机器可读 JSON 双写

默认输出先打印给人看的表格，再打印一行 `JSON: {...}` 给脚本解析；
传 `--json-out <path>` 时把同一份 JSON 额外落盘（缩进格式）。
`doctor` 的表格即逐条 `[ok] / [warn] / [fail]`，其余子命令汇总表列随子命令不同。

示例：

```bash
python -m minutes_supervision batch \
  --inbox tests/samples/inbox \
  --out out \
  --json-out out/batch-summary.json

python -m minutes_supervision doctor --json-out out/doctor.json
python -m minutes_supervision bench --inbox tests/samples/inbox --out out/bench
```

## 容错导入

`confirm` / `writeback` / `ledger` / `doctor` / `bench` 的实现按子命令**延迟导入**；
并行任务模块尚未落盘时只打印 `[warn]` 占位提示，不影响其他子命令的 `--help`
与退出码判断。`batch` 的既有行为、`run_batch(inbox, out)` 签名和降级输出完全不变。
