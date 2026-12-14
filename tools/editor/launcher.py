#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Start the local editor if it isn't running, then open it in the browser."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def _detect_base() -> Path:
    for p in [APP_DIR] + list(APP_DIR.parents):
        if (p / "config" / "_default" / "config.toml").is_file():
            return p
    for p in APP_DIR.parents:
        if (p / ".git").exists():
            return p
    return APP_DIR.parents[1]


BASE = _detect_base()
PORT = int(os.environ.get("QINNA_EDITOR_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}/"


def is_up() -> bool:
    try:
        with urllib.request.urlopen(URL + "api/ping", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def main():
    if is_up():
        webbrowser.open(URL)
        return
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    subprocess.Popen(
        [sys.executable, str(APP_DIR / "server.py")],
        cwd=str(BASE),
        creationflags=flags,
        close_fds=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(60):
        if is_up():
            webbrowser.open(URL)
            return
        time.sleep(0.2)
    # last resort: tell the user where the log is
    print("编辑器服务启动失败，请查看 " + str(APP_DIR / "editor.log"))


if __name__ == "__main__":
    main()
