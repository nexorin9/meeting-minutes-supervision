"""生成 tests/samples/ 下的真实形态样例（可重复执行）。

生成内容：

* ``inbox/2026-W45-院务会/REC-001/``
  - ``第一会议室 主录.wav``：8 kHz 单声道（非 16 kHz，文件名含中文与空格）
  - ``meta.yaml``：会议号 / 日期 / 科室 / 各轨偏移
  - ``参会岗位表.xlsx``：一表多行头 + 合并单元格 + 生僻字
* ``inbox/2026-W45-院务会/REC-002/``
  - ``旁听席 补录.wav``：22.05 kHz 单声道
  - ``参会岗位表.csv``：**GB18030** 编码 + 生僻字（另一路报送的岗位表）
  - **没有 meta.yaml**（用来验证「缺元信息」不炸）

音频是合成占位音（低幅正弦），只保证时长、采样率与文件名的现场形态；
真实语料另行按 scripts/fetch_meeting_corpus.py 取回。

用法：``python scripts/make_samples.py``（在项目子目录下执行）
"""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path

from openpyxl import Workbook

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLES = PROJECT_ROOT / "tests" / "samples"
INBOX = SAMPLES / "inbox"
BATCH_ID = "2026-W45-院务会"
REC_A = "REC-001"
REC_B = "REC-002"

MAIN_WAV = "第一会议室 主录.wav"
SIDE_WAV = "旁听席 补录.wav"

MEETING_ID = "YW-2026-044"
MEETING_DATE = "2026-11-12"
DEPT_CODE = "YW"

# --- 转写内容（两条轨道的句级时间戳，单位秒，轨内相对时间） -------------

MAIN_SEGMENTS = [
    (0.0, 4.6, "SPK1", "各位领导好，今天是十一月十二号，我们开院务会，先过一下上周的值班交接情况。"),
    (4.8, 9.2, "SPK2", "值班表已经贴到院内网公告栏上了，各科室按表执行。"),
    (9.4, 13.5, "SPK1", "好，第一件事是急诊科的设备巡检。"),
    (13.8, 19.6, "SPK3", "设备科这边，下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。"),
    (19.8, 24.0, "SPK1", "记下来，设备科负责，下周五之前完成。"),
    (24.2, 30.5, "SPK2", "第二件事，术前讨论记录。外科的术前讨论结论有几例没有记入病历。"),
    (30.7, 36.2, "SPK3", "医务科月底前把术前讨论记录模板统一一下，各科室按新模板补齐记录。"),
]

SIDE_SEGMENTS = [
    (0.0, 5.4, "SPK4", "护理部这边提一句，夜班交接班本有几页没有签字。"),
    (5.6, 10.2, "SPK1", "交接班签字这个事，护理部要按制度补签，这周内完成。"),
    (10.4, 15.8, "SPK4", "另外，各科室要高度重视院区秩序管理，抓紧整改。"),
]

SIDE_OFFSET_SEC = 2.5

# --- 模型抽取结果（结构化输出契约的样例） -------------------------------

MODEL_ITEMS = {
    "items": [
        {
            "item_text": "补齐全院急诊设备巡检记录",
            "owner_role_candidate": "设备科",
            "due_date_raw": "下周五之前",
            "evidence_quote": "设备科这边，下周五之前把全院急诊设备的巡检记录补齐，上次漏了三台呼吸机。",
            "evidence_char_range": [0, 0],
            "confidence": 0.93,
            "needs_review": False,
            "topic": "设备巡检",
        },
        {
            "item_text": "统一术前讨论记录模板并补齐各科室记录",
            "owner_role_candidate": "医务科",
            "due_date_raw": "月底前",
            "evidence_quote": "医务科月底前把术前讨论记录模板统一一下，各科室按新模板补齐记录。",
            "evidence_char_range": [0, 0],
            "confidence": 0.9,
            "needs_review": False,
            "topic": "术前讨论",
        },
        {
            "item_text": "补签夜班交接班本缺页",
            "owner_role_candidate": "护理部",
            "due_date_raw": "这周内",
            "evidence_quote": "交接班签字这个事，护理部要按制度补签，这周内完成。",
            "evidence_char_range": [0, 0],
            "confidence": 0.86,
            "needs_review": False,
            "topic": "交接班",
        },
        {
            "item_text": "规范院区秩序管理",
            "owner_role_candidate": "",
            "due_date_raw": "",
            "evidence_quote": "另外，各科室要高度重视院区秩序管理，抓紧整改。",
            "evidence_char_range": [0, 0],
            "confidence": 0.42,
            "needs_review": True,
            "topic": "",
        },
    ]
}

# --- 岗位表 ---------------------------------------------------------------

XLSX_ROWS = [
    ("院办秘书", "沈亦然", "主录", "院办"),
    ("医疗质量管理科", "傅昶", "主录", "医务科"),
    ("医务科", "陆则民", "主录", None),  # 科室列与上一行合并
]

CSV_ROWS = [
    ("设备科", "邵彧", "补录", "设备科"),
    ("护理部", "蔺玥", "补录", "护理部"),
]


def write_tone_wav(path: Path, seconds: float, sample_rate: int) -> None:
    """写一段低幅正弦占位音，保证时长与采样率符合现场形态。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    frame_count = int(seconds * sample_rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        frames = bytearray()
        for index in range(frame_count):
            value = 0.06 * math.sin(2 * math.pi * 220 * index / sample_rate)
            frames += struct.pack("<h", int(value * 32767))
        handle.writeframes(bytes(frames))


def write_meta(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                f"meeting_id: {MEETING_ID}",
                f"meeting_date: {MEETING_DATE}",
                f"dept_code: {DEPT_CODE}",
                "dept_name: 院办",
                "title: 2026年11月12日院务会",
                "topic: 值班交接 · 设备巡检 · 术前讨论记录",
                "offset_sec: 0",
                "offsets:",
                f"  {MAIN_WAV[:-4]}: 0",
                f"  {SIDE_WAV[:-4]}: {SIDE_OFFSET_SEC}",
                "",
            ]
        ),
        encoding="utf-8",
    )


def write_roster_xlsx(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "参会岗位表"
    sheet["A1"] = "2026年11月12日院务会 参会岗位表"
    sheet.merge_cells("A1:D1")
    sheet.append([])
    sheet.append(["岗位", "参会人", "设备位", "科室"])
    for row in XLSX_ROWS:
        sheet.append(list(row))
    sheet.merge_cells("D5:D6")
    workbook.save(str(path))


def write_roster_csv(path: Path) -> None:
    lines = ["岗位,参会人,设备位,科室"]
    for row in CSV_ROWS:
        lines.append(",".join(row))
    path.write_bytes(("\n".join(lines) + "\n").encode("gb18030"))


def verbose_json(segments: list[tuple[float, float, str, str]]) -> dict:
    return {
        "task": "transcribe",
        "language": "zh",
        "duration": segments[-1][1],
        "text": "".join(segment[3] for segment in segments),
        "segments": [
            {
                "id": index,
                "start": start,
                "end": end,
                "text": text,
                "speaker": speaker,
            }
            for index, (start, end, speaker, text) in enumerate(segments)
        ],
    }


def write_fixtures() -> None:
    fixtures = SAMPLES / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    (fixtures / "transcripts.json").write_text(
        json.dumps(
            {
                MAIN_WAV: verbose_json(MAIN_SEGMENTS),
                SIDE_WAV: verbose_json(SIDE_SEGMENTS),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (fixtures / "model_response.json").write_text(
        json.dumps(
            {
                "id": "chatcmpl-local-fixture",
                "object": "chat.completion",
                "model": "meeting-items",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(MODEL_ITEMS, ensure_ascii=False),
                        },
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def main() -> None:
    record_a = INBOX / BATCH_ID / REC_A
    record_b = INBOX / BATCH_ID / REC_B
    record_a.mkdir(parents=True, exist_ok=True)
    record_b.mkdir(parents=True, exist_ok=True)

    write_tone_wav(record_a / MAIN_WAV, seconds=37.0, sample_rate=8000)
    write_tone_wav(record_b / SIDE_WAV, seconds=16.5, sample_rate=22050)
    write_meta(record_a / "meta.yaml")
    write_roster_xlsx(record_a / "参会岗位表.xlsx")
    write_roster_csv(record_b / "参会岗位表.csv")
    write_fixtures()

    print(f"样例已生成于 {SAMPLES}")
    print(f"  批次目录：{INBOX / BATCH_ID}")
    print(f"  协议替身夹具：{SAMPLES / 'fixtures'}")


if __name__ == "__main__":
    main()
