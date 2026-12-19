#!/usr/bin/env python3
"""tools/daemon.py 的离线单元测试。

全部使用 tmp_path + monkeypatch，禁止真实拉起进程或操作真实 PID 文件。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# 确保 tools 包可被导入
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import daemon  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def tmp_pid_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """将 daemon.PID_FILE 重定向到临时目录。"""
    pid_path = tmp_path / "data" / "eyewizard.pid"
    monkeypatch.setattr(daemon, "PID_FILE", pid_path)
    return pid_path


@pytest.fixture
def tmp_log_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """将 daemon.LOG_FILE 重定向到临时目录。"""
    log_path = tmp_path / "logs" / "daemon.log"
    monkeypatch.setattr(daemon, "LOG_FILE", log_path)
    return log_path


# ---------------------------------------------------------------------------
# is_process_running — 直接函数测试
# ---------------------------------------------------------------------------
class TestIsProcessRunning:
    """测试 is_process_running 函数。"""

    def test_invalid_pid_returns_false(self):
        assert daemon.is_process_running(0) is False
        assert daemon.is_process_running(-1) is False

    @patch("tools.daemon.ctypes.windll.kernel32.OpenProcess")
    @patch("tools.daemon.ctypes.windll.kernel32.GetExitCodeProcess")
    @patch("tools.daemon.ctypes.windll.kernel32.CloseHandle")
    def test_windows_still_active(self, mock_close, mock_exit, mock_open):
        """模拟 OpenProcess 成功且 GetExitCodeProcess 返回 259。"""
        mock_open.return_value = 12345  # 伪句柄
        mock_exit.return_value = True

        exit_code = MagicMock()
        exit_code.value = 259
        mock_exit.side_effect = lambda handle, byref: setattr(
            byref._obj if hasattr(byref, "_obj") else byref, "value", 259
        ) or True

        assert daemon.is_process_running(99999) is True

    @patch("tools.daemon.ctypes.windll.kernel32.OpenProcess")
    def test_windows_process_not_found(self, mock_open):
        """OpenProcess 返回 NULL (0) 表示进程不存在。"""
        mock_open.return_value = 0
        assert daemon.is_process_running(99999) is False


# ---------------------------------------------------------------------------
# cmd_start
# ---------------------------------------------------------------------------
class TestCmdStart:
    """测试 start 子命令。"""

    def test_start_writes_pid_file(self, tmp_pid_file, tmp_log_file, monkeypatch):
        """首次 start 正常写入 PID JSON 文件。"""
        pid_file = tmp_pid_file

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: False)

        mock_launch = MagicMock(return_value=12345)
        monkeypatch.setattr(daemon, "_launch_daemon", mock_launch)

        result = daemon.cmd_start(["--loop"])

        assert result == 0
        assert pid_file.exists()

        data = json.loads(pid_file.read_text(encoding="utf-8"))
        assert data["pid"] == 12345
        assert data["args"] == ["--loop"]
        assert "started_at" in data
        assert "python" in data

        mock_launch.assert_called_once()

    def test_start_already_running_does_not_restart(self, tmp_pid_file, monkeypatch):
        """进程已存活时重复 start 不会重复拉起。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 8888, "started_at": "2025-01-01T00:00:00+00:00", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: True)

        mock_launch = MagicMock(return_value=9999)
        monkeypatch.setattr(daemon, "_launch_daemon", mock_launch)

        result = daemon.cmd_start([])

        assert result == 0
        mock_launch.assert_not_called()

    def test_start_cleans_stale_pid_and_restarts(self, tmp_pid_file, tmp_log_file, monkeypatch):
        """存在残留死 PID 文件时，start 自动清理并重新拉起。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 7777, "started_at": "old", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: False)

        mock_launch = MagicMock(return_value=5555)
        monkeypatch.setattr(daemon, "_launch_daemon", mock_launch)

        result = daemon.cmd_start([])

        assert result == 0
        assert pid_file.exists()
        data = json.loads(pid_file.read_text(encoding="utf-8"))
        assert data["pid"] == 5555


# ---------------------------------------------------------------------------
# cmd_ps
# ---------------------------------------------------------------------------
class TestCmdPs:
    """测试 ps 子命令。"""

    def test_ps_running(self, tmp_pid_file, monkeypatch, capsys):
        """运行中状态：打印 PID 和启动时间。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 1234, "started_at": "2025-06-01T12:00:00+00:00", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: True)

        result = daemon.cmd_ps()

        assert result == 0
        captured = capsys.readouterr()
        assert "1234" in captured.out
        assert "2025-06-01" in captured.out

    def test_ps_not_running_no_pid_file(self, tmp_pid_file, monkeypatch, capsys):
        """无 PID 文件：提示没有运行中的进程。"""
        result = daemon.cmd_ps()

        assert result == 1
        captured = capsys.readouterr()
        assert "没有运行中的后台采集进程" in captured.out

    def test_ps_stale_pid_cleans_up(self, tmp_pid_file, monkeypatch, capsys):
        """残留死 PID：清理后提示。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 9999, "started_at": "old", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: False)

        result = daemon.cmd_ps()

        assert result == 1
        assert not pid_file.exists()
        captured = capsys.readouterr()
        assert "残留" in captured.out or "没有运行中的后台采集进程" in captured.out


# ---------------------------------------------------------------------------
# cmd_stop
# ---------------------------------------------------------------------------
class TestCmdStop:
    """测试 stop 子命令。"""

    def test_stop_running_process(self, tmp_pid_file, monkeypatch, capsys):
        """正常停止：触发 kill 并删除 PID 文件。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 4321, "started_at": "2025-01-01T00:00:00+00:00", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: True)

        mock_kill = MagicMock(return_value=True)
        monkeypatch.setattr(daemon, "_kill_process", mock_kill)

        result = daemon.cmd_stop()

        assert result == 0
        mock_kill.assert_called_once_with(4321)
        assert not pid_file.exists()
        captured = capsys.readouterr()
        assert "已停止" in captured.out

    def test_stop_not_running_idempotent(self, tmp_pid_file, monkeypatch, capsys):
        """未运行时的幂等提示。"""
        result = daemon.cmd_stop()

        assert result == 0
        captured = capsys.readouterr()
        assert "没有运行中的后台采集进程" in captured.out

    def test_stop_stale_pid_file(self, tmp_pid_file, monkeypatch, capsys):
        """残留死 PID 文件时 stop 也能正常清理。"""
        pid_file = tmp_pid_file
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(
            json.dumps({"pid": 8888, "started_at": "old", "python": "x", "args": []}),
            encoding="utf-8",
        )

        monkeypatch.setattr(daemon, "is_process_running", lambda pid: False)

        result = daemon.cmd_stop()

        assert result == 0
        assert not pid_file.exists()
        captured = capsys.readouterr()
        assert "没有运行中的后台采集进程" in captured.out

