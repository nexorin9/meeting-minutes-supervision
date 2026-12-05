"""R8 标识形态扫描：住院号 / 床号 / 身份证 / 手机号 / 姓名 → 需人工脱敏。

会议中偶尔会临时讨论个案，纪要草稿进入督办流转前须扫描可识别信息形态。
命中即标注「需人工脱敏」并给命中位置秒点；**这是标注动作，不是自动脱敏**——
产品不替科室决定怎么删，原文不静默删除。

误报控制：住院号 / 床号 / 姓名必须有上下文词；身份证走校验位或上下文；
手机号排除金额语境；科室名与设备 / 科室编号不进入命中集合。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..models import Segment

#: 导出物标注语与显式错误码。
PII_NEEDS_MANUAL_MASK = "需人工脱敏"
PII_HIT = "pii_hit"

KIND_INPATIENT_NO = "住院号"
KIND_BED_NO = "床号"
KIND_ID_CARD = "身份证"
KIND_MOBILE = "手机号"
KIND_NAME = "姓名"

#: (形态, 正则, 捕获组下标)。上下文词写在正则里，避免裸数字误伤。
_PATTERNS: tuple[tuple[str, re.Pattern[str], int], ...] = (
    (
        KIND_INPATIENT_NO,
        re.compile(r"(?:住院号|住院流水号|住院编号|病案号|就诊号)\s*[:：为#]?\s*([A-Za-z0-9]{6,12})(?![A-Za-z0-9])"),
        1,
    ),
    (
        KIND_BED_NO,
        re.compile(r"(?:床号|床位号|床位)\s*[:：为#]?\s*(\d{1,3})\s*(?:床)?(?![0-9])"),
        1,
    ),
    (
        KIND_ID_CARD,
        re.compile(r"(?<!\d)(\d{17}[\dXx])(?!\d)"),
        1,
    ),
    (
        KIND_MOBILE,
        re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)"),
        1,
    ),
    (
        KIND_NAME,
        re.compile(r"(?:患者姓名|病人姓名|姓名)\s*[:：为]?\s*([一-龥]{2,4})(?![一-龥])"),
        1,
    ),
    (
        KIND_NAME,
        re.compile(r"(?:患者|病人)\s*[:：]\s*([一-龥]{2,4})(?![一-龥])"),
        1,
    ),
)

_ID_CONTEXT = re.compile(r"身份证|公民身份号码|证件号")
_AMOUNT_CONTEXT = re.compile(r"金额|费用|付款|转账|共计|元\b|价位")
_DEPT_SUFFIX = ("科", "部", "处", "室", "中心", "医院", "病区")

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"


@dataclass(frozen=True)
class PiiHit:
    """一次形态命中：原文、字符区间、秒点位置与标注语。

    ``start_ms`` / ``end_ms`` 是命中片段在所属分段内的估算秒点（按字符位置线性折算），
    供导出物回听核对，不冒充 ASR 给出的精确句级秒点。
    """

    kind: str
    text: str
    char_start: int
    char_end: int
    start_ms: int
    end_ms: int
    code: str = PII_HIT

    @property
    def label(self) -> str:
        """导出物标注语。"""

        return f"{PII_NEEDS_MANUAL_MASK}：{self.kind}"

    def to_dict(self) -> dict[str, Any]:
        """可落盘的字典形态，原文保留，不静默删除。"""

        return {
            "kind": self.kind,
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "code": self.code,
            "label": self.label,
        }


def _valid_id_card(value: str) -> bool:
    """身份证 18 位校验位：校验不过且无上下文词即不命中。"""

    if len(value) != 18 or not value[:17].isdigit():
        return False
    total = sum(int(digit) * weight for digit, weight in zip(value[:17], _ID_WEIGHTS))
    return value[17].upper() == _ID_CHECK_CODES[total % 11]


def _ms_for(text: str, char_start: int, char_end: int, start_ms: int, end_ms: int) -> tuple[int, int]:
    """按字符位置把命中片段折算到分段秒点。"""

    span = max(0, end_ms - start_ms)
    length = max(1, len(text))
    hit_start = start_ms + int(round(span * char_start / length))
    hit_end = start_ms + int(round(span * char_end / length))
    return hit_start, max(hit_start, hit_end)


def _accepted(kind: str, value: str, text: str, start: int) -> bool:
    """误报控制：上下文与黑名单共同把关。"""

    context = text[max(0, start - 16):start]
    if kind == KIND_ID_CARD:
        return _valid_id_card(value) or bool(_ID_CONTEXT.search(context))
    if kind == KIND_MOBILE:
        return not bool(_AMOUNT_CONTEXT.search(context))
    if kind == KIND_NAME:
        if any(token in value for token in _DEPT_SUFFIX):
            return False
        return value not in {"医院", "病区", "值班", "患者", "病人"}
    return True


def scan_pii(text: str, *, start_ms: int = 0, end_ms: int = 0) -> list[PiiHit]:
    """扫描一段文本中的可识别信息形态，返回按字符位置排序的命中列表。"""

    body = text or ""
    hits: list[PiiHit] = []
    occupied: list[tuple[int, int]] = []

    for kind, pattern, group_index in _PATTERNS:
        for match in pattern.finditer(body):
            value = match.group(group_index)
            char_start, char_end = match.span(group_index)
            if not _accepted(kind, value, body, match.start()):
                continue
            if any(char_start < stop and start < char_end for start, stop in occupied):
                continue
            occupied.append((char_start, char_end))
            hit_start_ms, hit_end_ms = _ms_for(body, char_start, char_end, start_ms, end_ms)
            hits.append(
                PiiHit(
                    kind=kind,
                    text=value,
                    char_start=char_start,
                    char_end=char_end,
                    start_ms=hit_start_ms,
                    end_ms=hit_end_ms,
                )
            )

    hits.sort(key=lambda hit: (hit.char_start, hit.char_end))
    return hits


def scan_segments(segments: list[Segment]) -> list[PiiHit]:
    """跨分段扫描：每段独立算秒点，避免跨段误拼出标识。"""

    hits: list[PiiHit] = []
    for segment in segments:
        hits.extend(
            scan_pii(segment.text, start_ms=segment.start_ms, end_ms=segment.end_ms)
        )
    return hits


def annotate_pii(text: str, hits: list[PiiHit]) -> str:
    """在原文中就地插入标注，保留命中原文，供人工脱敏时定位。"""

    result = text or ""
    for hit in sorted(hits, key=lambda item: item.char_start, reverse=True):
        if not (0 <= hit.char_start < hit.char_end <= len(result)):
            continue
        if result[hit.char_start:hit.char_end] != hit.text:
            continue
        result = (
            result[:hit.char_start]
            + f"【{hit.label}】{hit.text}"
            + result[hit.char_end:]
        )
    return result


def mark_export_text(text: str, *, start_ms: int = 0, end_ms: int = 0) -> tuple[str, list[PiiHit]]:
    """导出前一步完成扫描与标注：返回标注后正文 + 命中清单。"""

    hits = scan_pii(text, start_ms=start_ms, end_ms=end_ms)
    return annotate_pii(text, hits), hits
