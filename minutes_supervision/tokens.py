"""设计令牌层：Python 侧唯一令牌真源。

颜色、字号、间距、圆角、动效时长、表格列宽一律从这里取；业务代码不得出现
裸色值与裸字号（唯一例外是 ``0`` 与 ``1px`` 发丝线）。

数据源是 ``design-system/meeting-minutes-supervision/tokens.json``，按
``uis/UI_BASELINE.md`` 改写：主色只用于关键数据与主操作，语义四色齐全，
中文落到系统字体栈，数值列一律 ``tabular-nums``。

令牌文件分三层：**原始层**（``color`` / ``font`` / ``space`` 等）→
**角色层**（``role``，用 ``{color.terminal.text}`` 形式引用原始层）→
**Python 常量**（本模块暴露的语义名）。改值只改令牌文件，代码不动。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

#: 令牌文件相对项目根的位置。
TOKEN_RELATIVE_PATH = Path("design-system") / "meeting-minutes-supervision" / "tokens.json"

#: 允许出现在令牌里的类型；新令牌漏写 ``$type`` 会在导入时直接报错。
TOKEN_TYPES = frozenset(
    {"color", "fontFamily", "dimension", "number", "duration", "shadow", "fontWeight", "string"}
)


class TokenError(RuntimeError):
    """令牌文件缺失、格式不合法或引用无法解析。"""


def _candidate_paths() -> list[Path]:
    """令牌文件的候选位置：源码树 → 包内 → 当前工作目录。"""

    here = Path(__file__).resolve()
    return [
        here.parents[1] / TOKEN_RELATIVE_PATH,
        here.parent / "tokens.json",
        Path.cwd() / TOKEN_RELATIVE_PATH,
    ]


def token_path() -> Path:
    """定位令牌文件；找不到就报出试过的路径。"""

    tried = _candidate_paths()
    for candidate in tried:
        if candidate.is_file():
            return candidate
    listed = "\n  ".join(str(path) for path in tried)
    raise TokenError(f"找不到设计令牌文件，已尝试：\n  {listed}")


def _lookup(root: Any, reference: str) -> Any:
    """按 ``a.b.c`` 取令牌节点；取不到返回 ``None``。"""

    node = root
    for part in reference.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _validate(node: Any, path: str = "") -> None:
    """每个叶子必须带 ``$type``；类型要在白名单里。"""

    if isinstance(node, dict):
        if "$value" in node:
            token_type = node.get("$type")
            if token_type is None:
                raise TokenError(f"令牌 {path or '<根>'} 缺少 $type")
            if token_type not in TOKEN_TYPES:
                raise TokenError(f"令牌 {path} 的 $type={token_type!r} 不在白名单内")
            return
        for key, child in node.items():
            if key.startswith("$"):
                continue
            _validate(child, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for index, child in enumerate(node):
            _validate(child, f"{path}[{index}]")


def _resolve(node: Any, root: Any, path: str = "") -> Any:
    """解析别名引用（``{color.terminal.text}``）并抽出叶子值。"""

    if isinstance(node, dict):
        if "$value" in node:
            value = node["$value"]
            if isinstance(value, str) and value.startswith("{") and value.endswith("}"):
                reference = value[1:-1]
                target = _lookup(root, reference)
                if target is None:
                    raise TokenError(f"令牌 {path} 的引用 {reference!r} 无法解析")
                return _resolve(target, root, reference)
            return value
        return {
            key: _resolve(child, root, f"{path}.{key}" if path else key)
            for key, child in node.items()
            if not key.startswith("$")
        }
    if isinstance(node, list):
        return [_resolve(child, root, f"{path}[{index}]") for index, child in enumerate(node)]
    return node


def load_tokens() -> dict[str, Any]:
    """读令牌文件，返回解析后的扁平字典（别名已展开）。"""

    path = token_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise TokenError(f"令牌文件不是合法 JSON：{path}（{exc}）") from exc
    except OSError as exc:
        raise TokenError(f"令牌文件读不出来：{path}（{exc}）") from exc

    _validate(raw)
    return _resolve(raw, raw)


TOKENS: dict[str, Any] = load_tokens()

# ── 颜色：终端会话 ────────────────────────────────────────────────────────
TERMINAL_BG = TOKENS["color"]["terminal"]["bg"]
TERMINAL_SURFACE = TOKENS["color"]["terminal"]["surface"]
TERMINAL_TEXT = TOKENS["color"]["terminal"]["text"]
TERMINAL_TEXT_MUTED = TOKENS["color"]["terminal"]["text-muted"]
TERMINAL_TEXT_FAINT = TOKENS["color"]["terminal"]["text-faint"]
TERMINAL_BORDER = TOKENS["color"]["terminal"]["border"]
TERMINAL_RULE = TOKENS["color"]["terminal"]["rule"]
TERMINAL_ACCENT = TOKENS["color"]["terminal"]["accent"]
TERMINAL_WARNING = TOKENS["color"]["terminal"]["warning"]
TERMINAL_ERROR = TOKENS["color"]["terminal"]["error"]
TERMINAL_SUCCESS = TOKENS["color"]["terminal"]["success"]
TERMINAL_INFO = TOKENS["color"]["terminal"]["info"]

# ── 颜色：导出报告页 ──────────────────────────────────────────────────────
EXPORT_BG = TOKENS["color"]["export"]["bg"]
EXPORT_ZEBRA = TOKENS["color"]["export"]["zebra"]
EXPORT_ROW_HOVER = TOKENS["color"]["export"]["row-hover"]
EXPORT_HEADER_BG = TOKENS["color"]["export"]["header-bg"]
EXPORT_TEXT = TOKENS["color"]["export"]["text"]
EXPORT_TEXT_MUTED = TOKENS["color"]["export"]["text-muted"]
EXPORT_TEXT_FAINT = TOKENS["color"]["export"]["text-faint"]
EXPORT_BORDER = TOKENS["color"]["export"]["border"]
EXPORT_ACCENT = TOKENS["color"]["export"]["accent"]
EXPORT_WARNING = TOKENS["color"]["export"]["warning"]
EXPORT_ERROR = TOKENS["color"]["export"]["error"]
EXPORT_SUCCESS = TOKENS["color"]["export"]["success"]
EXPORT_INFO = TOKENS["color"]["export"]["info"]

#: 七态与状态色用到的 tint，全部取自令牌文件。
TINT: dict[str, dict[str, str]] = TOKENS["color"]["tint"]

#: 语义角色层：同一角色在终端与导出页各有取值。
ROLE_TERMINAL: dict[str, str] = TOKENS["role"]["terminal"]
ROLE_EXPORT: dict[str, str] = TOKENS["role"]["export"]

# ── 字体与字号 ────────────────────────────────────────────────────────────
FONT_SANS: str = TOKENS["font"]["sans"]
FONT_MONO: str = TOKENS["font"]["mono"]

#: 字号阶梯：2xs 11 / xs 12 / sm 13 / base 14 / lg 16 / xl 20 / 2xl 26 / 3xl 32。
FONT_SIZE: dict[str, str] = TOKENS["font-size"]
LINE_HEIGHT: dict[str, float] = TOKENS["line-height"]
FONT_WEIGHT: dict[str, str] = TOKENS["font-weight"]

# ── 间距与圆角 ────────────────────────────────────────────────────────────
#: 4 为基数、8 为主格的间距栅格。
SPACE: dict[str, str] = TOKENS["space"]
RADIUS: dict[str, str] = TOKENS["radius"]
SHADOW: dict[str, str] = TOKENS["shadow"]

# ── 动效 ──────────────────────────────────────────────────────────────────
DURATION: dict[str, str] = TOKENS["duration"]
EASING: dict[str, str] = TOKENS["easing"]

# ── 表格度量与列宽 ────────────────────────────────────────────────────────
TABLE: dict[str, Any] = TOKENS["table"]

#: 终端列宽（显示宽度，汉字占两列）。
TERMINAL_COLUMNS: dict[str, dict[str, int]] = TOKENS["column-width"]["terminal"]
#: 导出页列宽（显示宽度，汉字占两列）。
EXPORT_COLUMNS: dict[str, dict[str, int]] = TOKENS["column-width"]["export"]

# ── 数字对齐 ──────────────────────────────────────────────────────────────
NUMERIC_ALIGN: str = TOKENS["alignment"]["numeric"]
TEXT_ALIGN: str = TOKENS["alignment"]["text"]
#: 表格数值列一律等宽数字，避免上下行数字左右跳。
TABULAR_NUMS: str = TOKENS["alignment"]["font-variant-numeric"]
#: 一个汉字占两列，终端与导出页的列宽都按这个折算。
CJK_COLUMN_WIDTH: int = TOKENS["alignment"]["cjk-column-width"]


def terminal_item_columns() -> dict[str, int]:
    """终端督办事项表的列宽。"""

    return dict(TERMINAL_COLUMNS["items"])


def export_item_columns() -> dict[str, int]:
    """导出督办事项表的列宽。"""

    return dict(EXPORT_COLUMNS["items"])


def px(value: str) -> int:
    """把尺寸令牌（形如 ``<数字>px``）转成整数像素；不带单位的按原样返回。"""

    text = str(value).strip()
    if text.endswith("px"):
        return int(float(text[:-2]))
    return int(float(text))


def ms(value: str) -> int:
    """把 ``"240ms"`` 这样的时长令牌转成整数毫秒。"""

    text = str(value).strip()
    if text.endswith("ms"):
        return int(float(text[:-2]))
    return int(float(text))
