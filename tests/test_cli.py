"""任务 54：六子命令分发与统一退出码。

冒烟用 ``python -m minutes_supervision <cmd> --help``；退出码用真实 confirm /
doctor 路径断言 0 / 1 / 2 / 3，覆盖 CI 与院办脚本可以判断的四种结果。
"""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

from minutes_supervision import cli


COMMANDS = ("batch", "confirm", "writeback", "ledger", "doctor", "bench")


@pytest.mark.parametrize("command", COMMANDS)
def test_subcommand_help_smoke(project_root: Path, command: str) -> None:
    """六个子命令各自 --help 不崩，且短说明出现。"""

    result = subprocess.run(
        [sys.executable, "-m", "minutes_supervision", command, "--help"],
        cwd=str(project_root),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"{command} --help 失败：{result.stderr}"
    assert "usage:" in result.stdout.lower()
    assert command in result.stdout


def test_exit_code_zero_on_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """0 成功：确认清单全部确认，无未确认事项。"""

    items = tmp_path / "items.tsv"
    items.write_text("事项\t状态\n补齐急诊设备巡检记录\t待确认\n", encoding="utf-8")
    confirm_file = tmp_path / "confirm.txt"
    confirm_file.write_text("1\tconfirm\t张秘书\t已核对\n", encoding="utf-8")

    exit_code = cli.main(
        [
            "confirm",
            "--items",
            str(items),
            "--confirm-file",
            str(confirm_file),
            "--json-out",
            str(tmp_path / "confirm.json"),
        ]
    )
    assert exit_code == cli.EXIT_OK == 0
    captured = capsys.readouterr()
    assert "JSON:" in captured.out
    assert (tmp_path / "confirm.json").exists()


def test_exit_code_one_on_business_failure(tmp_path: Path) -> None:
    """1 业务失败：存在未确认（驳回）事项。"""

    items = tmp_path / "items.tsv"
    items.write_text("事项\t状态\n补签夜班交接本\t待确认\n", encoding="utf-8")
    confirm_file = tmp_path / "confirm.txt"
    confirm_file.write_text("1\treject\t张秘书\t证据不足\n", encoding="utf-8")

    exit_code = cli.main(
        ["confirm", "--items", str(items), "--confirm-file", str(confirm_file)]
    )
    assert exit_code == cli.EXIT_BUSINESS_FAILURE == 1


def test_exit_code_two_on_missing_input(tmp_path: Path) -> None:
    """2 参数或配置缺失：事项表文件不存在。"""

    exit_code = cli.main(["confirm", "--items", str(tmp_path / "missing.tsv")])
    assert exit_code == cli.EXIT_CONFIG_MISSING == 2


def test_exit_code_three_on_endpoint_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """3 端点不可达：doctor 指向已关闭端口，逐条 fail 后退出码 3。"""

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{probe.getsockname()[1]}"

    monkeypatch.setenv("ASR_BASE_URL", closed)
    monkeypatch.setenv("LLM_BASE_URL", closed)
    monkeypatch.setenv("SUPERVISION_BASE_URL", closed)

    exit_code = cli.main(["doctor"])
    assert exit_code == cli.EXIT_ENDPOINT_UNREACHABLE == 3
    captured = capsys.readouterr()
    assert "[fail]" in captured.out
