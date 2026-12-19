#!/usr/bin/env python3
"""EyeWizard 后台守护进程管理脚本。

提供无黑框后台启动（start）、状态查询（ps）、安全停止（stop）三个子命令。
仅使用 Python 3.11 标准库，不依赖第三方包。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# 路径常量
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PID_FILE = PROJECT_ROOT / "data" / "eyewizard.pid"
LOG_FILE = PROJECT_ROOT / "logs" / "daemon.log"

# Windows API 常量
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000  # 查询进程状态所需的最小权限
STILL_ACTIVE = 259                          # 进程仍在运行时的退出码


# ---------------------------------------------------------------------------
# 纯函数：进程存活检测（便于单测 mock）
# ---------------------------------------------------------------------------
def is_process_running(pid: int) -> bool:
    """跨平台友好地判断 pid 对应的进程是否存活。

    Windows 下使用 kernel32.OpenProcess + GetExitCodeProcess。
    返回 True 表示进程仍在运行，False 表示已退出或无法访问。
    """
    if pid <= 0:
        return False

    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return exit_code.value == STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError, OSError):
            return False


# ---------------------------------------------------------------------------
# PID 文件读写
# ---------------------------------------------------------------------------
def _read_pid_file() -> dict[str, Any] | None:
    """读取 PID 文件并返回字典内容；文件不存在或损坏时返回 None。"""
    if not PID_FILE.exists():
        return None
    try:
        text = PID_FILE.read_text(encoding="utf-8")
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def _write_pid_file(pid: int, args: list[str]) -> None:
    """将当前进程信息写入 PID 文件（UTF-8 JSON 格式）。"""
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": pid,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "python": sys.executable,
        "args": args,
    }
    PID_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _remove_pid_file() -> None:
    """删除 PID 文件（若存在）。"""
    try:
        PID_FILE.unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 进程启动 / 停止辅助函数（便于单测 mock）
# ---------------------------------------------------------------------------
def _launch_daemon() -> int:
    """启动后台守护进程，返回子进程 PID。"""
    # 选择解释器：优先 pythonw.exe（同目录下），否则回退 sys.executable
    python_exe = Path(sys.executable).parent / "pythonw.exe"
    if python_exe.exists():
        interpreter = str(python_exe)
    else:
        interpreter = sys.executable

    # 确保日志目录存在
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

    cmd = [interpreter, "-m", "src.main", "--loop"]
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS

    proc = subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=open(LOG_FILE, "a", encoding="utf-8"),
        stderr=subprocess.STDOUT,
        creationflags=creationflags,
    )
    return proc.pid


def _kill_process(pid: int) -> bool:
    """在 Windows 下使用 taskkill 强制终止进程树，返回是否成功。"""
    if sys.platform != "win32":
        try:
            os.kill(pid, 15)  # SIGTERM
            return True
        except OSError:
            return False

    result = subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def cmd_start(args: list[str]) -> int:
    """启动后台守护进程。"""
    existing = _read_pid_file()
    if existing is not None:
        old_pid = existing.get("pid", 0)
        if is_process_running(old_pid):
            print(f"后台采集已在运行（PID={old_pid}），无需重复启动。")
            return 0
        else:
            print(f"清理残留 PID 文件（旧 PID={old_pid} 已失效）...")
            _remove_pid_file()

    pid = _launch_daemon()
    _write_pid_file(pid, args)
    print(f"后台采集已启动（PID={pid}）")
    print(f"日志文件: {LOG_FILE}")
    return 0


def cmd_ps() -> int:
    """查询后台守护进程状态。"""
    existing = _read_pid_file()
    if existing is None:
        print("当前没有运行中的后台采集进程。")
        return 1

    pid = existing.get("pid", 0)
    if is_process_running(pid):
        started_at = existing.get("started_at", "未知时间")
        print(f"后台采集中（PID={pid}，启动时间={started_at}）")
        print(f"日志文件: {LOG_FILE}")
        return 0
    else:
        print(f"PID 文件残留（旧 PID={pid} 已失效），自动清理...")
        _remove_pid_file()
        print("当前没有运行中的后台采集进程。")
        return 1


def cmd_stop() -> int:
    """停止后台守护进程。"""
    existing = _read_pid_file()
    if existing is None:
        print("当前没有运行中的后台采集进程。")
        return 0

    pid = existing.get("pid", 0)
    if not is_process_running(pid):
        print("当前没有运行中的后台采集进程。")
        _remove_pid_file()
        return 0

    if _kill_process(pid):
        print(f"后台采集已停止（PID={pid}）。")
    else:
        print(f"停止进程失败（PID={pid}），请手动检查。")

    _remove_pid_file()
    return 0


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(
        description="EyeWizard 后台守护进程管理",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("start", help="启动后台采集进程")
    sub.add_parser("ps", help="查询后台采集进程状态")
    sub.add_parser("stop", help="停止后台采集进程")

    opts = parser.parse_args()

    if opts.command == "start":
        sys.exit(cmd_start(sys.argv[2:]))
    elif opts.command == "ps":
        sys.exit(cmd_ps())
    elif opts.command == "stop":
        sys.exit(cmd_stop())
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()

