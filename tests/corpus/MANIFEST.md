# 公开会议语料取数清单

- 来源：AliMeeting（中文会议语音数据集）
- 来源 URL：https://www.openslr.org/119/
- 许可：CC BY-SA 4.0（署名与同方式共享义务见 tests/gold/ATTRIBUTION.txt）
- 下载时间：2026-12-02T00:03:59+00:00
- degraded=true
- 降级原因：FetchUnavailable: 下载超过样例体积上限，跳过
- 会议数：0（门槛 ≥20）
- 人工转写行数：0（门槛 ≥2000）
- 音频累计时长：0.0s（门槛 ≥20.0s）
- 缺项清单：会议数 0 < 20；人工转写行数 0 < 2000；音频累计时长 0.0s < 20.0s
- 已下载文件：无

## 降级声明

取数失败时脚本在 `tests/stress/synthetic/` 生成合成会议脚本，只用于压力与流程回归；**合成数据禁止参与金标准通过判定**（金标准只读取 `tests/gold/`）。`degraded=true` 表示未取回真实公开语料。
