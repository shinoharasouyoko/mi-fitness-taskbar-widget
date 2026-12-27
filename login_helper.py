"""Launch the loopback dashboard with a hidden console and a bounded lifetime."""
from __future__ import annotations

import ctypes
import json
import socket
import sqlite3
import subprocess
import sys
import time
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path

from widget_account import MultipleAccounts, widget_account

HOST = "127.0.0.1"
PORT = 8322
LOGIN_URL = f"http://{HOST}:{PORT}/#access"


def logged_in() -> bool:
    try:
        return widget_account() is not None
    except (MultipleAccounts, sqlite3.Error):
        return False


def dashboard_ready() -> bool:
    conn = HTTPConnection(HOST, PORT, timeout=1)
    try:
        conn.request("GET", "/api/proxy_status")
        response = conn.getresponse()
        if response.status != 200:
            return False
        status = json.loads(response.read())
        return (isinstance(status, dict) and status.get("backend_reachable") is True
                and status.get("backend_url") == f"http://{HOST}:{PORT+1}")
    except (HTTPException, OSError, ValueError):
        return False
    finally:
        conn.close()


def wait_for_login(server: subprocess.Popen, managing: bool) -> None:
    deadline = time.monotonic() + 30
    while server.poll() is None and time.monotonic() < deadline:
        if dashboard_ready() and server.poll() is None:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("本机登录服务未能启动。请检查安装，或重新运行 install.bat。")
    if not webbrowser.open(LOGIN_URL):
        ctypes.windll.user32.MessageBoxW(0, "请用浏览器打开 " + LOGIN_URL, "Mi Fitness", 64)
    # A manual launch for an existing account also allows managing old keys.
    deadline = time.monotonic() + 180
    while server.poll() is None and time.monotonic() < deadline:
        if not managing and logged_in():
            return
        time.sleep(1)


def main() -> None:
    managing = logged_in()
    if managing and "--if-needed" in sys.argv:
        return
    for port in (PORT, PORT + 1):
        with socket.socket() as sock:
            try:
                sock.bind((HOST, port))
            except OSError:
                raise RuntimeError(f"本机端口 {port} 已占用。如果登录页已打开，请在原页面扫码。"
                                   "否则请等待三分钟，或关闭占用端口的程序再试。") from None

    # pythonw has no standard streams, which breaks Uvicorn logging at startup.
    python = Path(sys.executable).with_name("python.exe")
    server = subprocess.Popen(
        [str(python), "-c",
         f"from mi_fitness_mcp.main import main; main(['dashboard', '--port', '{PORT}', '--no-browser'])"],
        cwd=str(Path(__file__).resolve().parent),
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_login(server, managing)
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        ctypes.windll.user32.MessageBoxW(0, str(error), "Mi Fitness", 16)
    except Exception:
        ctypes.windll.user32.MessageBoxW(0, "无法打开登录页，请重新运行 install.bat。", "Mi Fitness", 16)
