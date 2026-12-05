"""任务 53：未确认不入写回断言 + 状态推进路径 AST 扫描。

* 构造 ``confirmed=false`` 事项的写回请求必须抛错，且请求体集合不含该条；
* AST 扫描 ``states.py`` / ``db.py``：状态列只有 ``advance_state`` 能改，
  且只有确认 / 写回动作能把状态推进到 confirmed / written_back / receipted。
"""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import pytest

import minutes_supervision
from minutes_supervision.ledger import states
from minutes_supervision.ledger.db import SQL_UPDATE_STATUS
from minutes_supervision.models import Item, Meeting
from minutes_supervision.writeback.client import (
    WB_UNCONFIRMED,
    WritebackError,
    build_writeback_body,
    writeback_one,
)
from minutes_supervision.config import SupervisionConfig

PACKAGE_DIR = Path(minutes_supervision.__file__).resolve().parent


def _meeting() -> Meeting:
    return Meeting(
        batch_id="2026-W45-院务会",
        meeting_id="YW-2026-044",
        meeting_date="2026-11-12",
        dept_code="YW",
    )


def _item(no: str, confirmed: bool) -> Item:
    return Item(
        item_no=no,
        item_text=f"事项 {no}",
        owner_role="设备科",
        due_date="2026-11-20",
        evidence_text="会上原话",
        evidence_start_ms=1000,
        evidence_end_ms=2000,
        status=states.STATUS_PENDING_CONFIRM,
        confirmed=confirmed,
    )


def test_unconfirmed_item_rejected_by_body_builder() -> None:
    """写回请求体构造入口硬拒绝 confirmed=false，且请求体不含该条。"""

    unconfirmed = _item("I-001", False)
    with pytest.raises(WritebackError) as excinfo:
        build_writeback_body(unconfirmed, _meeting())
    assert excinfo.value.code == WB_UNCONFIRMED

    confirmed = _item("I-002", True)
    bodies = []
    for item in (unconfirmed, confirmed):
        try:
            bodies.append(build_writeback_body(item, _meeting()))
        except WritebackError:
            continue
    assert len(bodies) == 1
    assert bodies[0]["item_no"] == "I-002"
    assert all("signature" not in body and "签字" not in body for body in bodies)


def test_unconfirmed_item_never_sends_request() -> None:
    """writeback_one 在拼装请求体阶段即拒绝，不发任何 HTTP 请求。"""

    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"receipt_no": "RC-SHOULD-NOT-HAPPEN"})

    config = SupervisionConfig(base_url="http://supervision.local", token="token", db_dsn=None)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(WritebackError) as excinfo:
            writeback_one(_item("I-001", False), _meeting(), client=client, config=config)

    assert excinfo.value.code == WB_UNCONFIRMED
    assert sent == []


def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }


def _name_ids(node: ast.AST) -> set[str]:
    return {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}


def _calls_to(node: ast.AST, attr: str) -> list[ast.Call]:
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Attribute)
        and child.func.attr == attr
    ]


def test_status_writes_only_in_advance_state() -> None:
    """AST：状态更新语句只在 db.py 的 advance_state 中被引用。"""

    db_tree = ast.parse((PACKAGE_DIR / "ledger" / "db.py").read_text(encoding="utf-8"))
    functions = _functions(db_tree)
    assert "advance_state" in functions
    assert SQL_UPDATE_STATUS in [
        node.value.value
        for node in ast.walk(db_tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]

    writers = [
        name for name, func in functions.items()
        if "SQL_UPDATE_STATUS" in _name_ids(func)
    ]
    assert writers == ["advance_state"]

    for name, func in functions.items():
        if name == "advance_state":
            continue
        assert _calls_to(func, "assert_transition") == [], name
        assert _calls_to(func, "target_for_action") == [], name


def test_only_confirm_and_writeback_actions_reach_business_states() -> None:
    """AST + 动作表：进入 confirmed / written_back / receipted 的动作被锁死。"""

    states_path = PACKAGE_DIR / "ledger" / "states.py"
    tree = ast.parse(states_path.read_text(encoding="utf-8"))
    def name_targets(target: ast.AST) -> list[str]:
        if isinstance(target, ast.Name):
            return [target.id]
        if isinstance(target, (ast.Tuple, ast.List)):
            return [name for element in target.elts for name in name_targets(element)]
        return []

    assigned = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for target in node.targets
        for name in name_targets(target)
    }
    assert {"ACTION_TARGET", "TRANSITIONS", "SELF_LOOPS"} <= assigned

    assert states.ACTION_TARGET["confirm"] == states.STATUS_CONFIRMED
    assert states.ACTION_TARGET["writeback_success"] == states.STATUS_WRITTEN_BACK
    assert states.ACTION_TARGET["receipt"] == states.STATUS_RECEIPTED
    assert states.SELF_LOOP_ACTIONS == frozenset({"reject"})

    for action, target in states.ACTION_TARGET.items():
        if target in {
            states.STATUS_CONFIRMED,
            states.STATUS_WRITTEN_BACK,
            states.STATUS_RECEIPTED,
        }:
            assert action in {"confirm", "writeback_success", "receipt"}, action
