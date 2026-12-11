#!/usr/bin/env python3
"""Run only this project's API, worker and Vite in owned process groups."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def check_port(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"端口 {port} 已被占用，请先停止占用进程；启动脚本不会自动结束其他进程。") from exc


def stop_children(children: list[tuple[str, subprocess.Popen]]) -> None:
    # Each process has a session/group created by this script. No pid files or
    # process-name matching are used, so unrelated user processes are untouched.
    for _, process in reversed(children):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and any(p.poll() is None for _, p in children):
        time.sleep(0.1)
    for _, process in reversed(children):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def main() -> int:
    npm = shutil.which("npm")
    if not npm:
        print("缺少 npm，请安装 Node.js。", file=sys.stderr)
        return 1
    try:
        for port in (8000, 5173):
            check_port(port)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    python = str(ROOT / ".venv/bin/python")
    commands = [
        ("API", [python, "-m", "uvicorn", "app.main:app", "--reload", "--host", "127.0.0.1", "--port", "8000"], ROOT / "backend"),
        ("worker", [python, "-m", "app.worker"], ROOT / "backend"),
        ("frontend", [npm, "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173", "--strictPort"], ROOT / "frontend"),
    ]
    children: list[tuple[str, subprocess.Popen]] = []
    stopping = False

    def request_stop(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    try:
        for name, command, directory in commands:
            children.append((name, subprocess.Popen(command, cwd=directory, start_new_session=True)))
        print("\n本地服务已启动：页面 http://127.0.0.1:5173；API 文档 http://127.0.0.1:8000/docs", flush=True)
        print("采集、入库与回答需配置 Tavily、RAGFlow rc3 Dataset 和生成模型；未配置时页面可打开，对应操作会提示缺少配置。按 Ctrl+C 停止全部本任务进程。\n", flush=True)
        while not stopping:
            for name, process in children:
                code = process.poll()
                if code is not None:
                    print(f"{name} 已退出（退出码 {code}），正在停止本次启动的其他服务。", file=sys.stderr)
                    return code or 1
            time.sleep(0.4)
    except OSError as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 1
    finally:
        stop_children(children)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
