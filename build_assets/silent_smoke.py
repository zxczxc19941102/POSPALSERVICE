"""通过独立EXE的专用隐藏自检入口验收，隔离配置且不触碰后台数据。"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

import psutil


def run_silent(exe: str, timeout: float = 60) -> dict:
    """复制到空目录，清理Python环境后运行隐藏自检，验证真实打包代码。"""
    if os.name != "nt":
        raise RuntimeError("此EXE验证需要Windows")
    user = c.WinDLL("user32", use_last_error=True)
    callback_type = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [callback_type, w.LPARAM]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, c.c_int]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    process = None
    known: dict[int, psutil.Process] = {}
    report = {"RESULT": "FAIL", "mode": "hidden-offline-compiled-gui"}
    with tempfile.TemporaryDirectory(prefix="pospal_exe_smoke_") as folder:
        directory = Path(folder)
        target = directory / Path(exe).name
        shutil.copy2(exe, target)
        result_file = directory / "compiled_self_test.json"
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith("PYTHON")}
        env["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
        for key in ("TCL_LIBRARY", "TK_LIBRARY"):
            env.pop(key, None)
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP"):
            profile = directory / key
            profile.mkdir()
            env[key] = str(profile)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        visible = False
        visible_classes: set[str] = set()
        started = time.monotonic()
        try:
            process = subprocess.Popen([str(target), "--silent-smoke", str(result_file)],
                                       cwd=directory, env=env, startupinfo=startup,
                                       creationflags=flags)
            known[process.pid] = psutil.Process(process.pid)
            sleeper = threading.Event()
            while process.poll() is None and time.monotonic() - started < timeout:
                try:
                    for child in psutil.Process(process.pid).children(recursive=True):
                        known[child.pid] = child
                except psutil.Error:
                    pass

                @callback_type
                def inspect(hwnd: int, _param: int) -> bool:
                    nonlocal visible
                    pid = w.DWORD()
                    user.GetWindowThreadProcessId(hwnd, c.byref(pid))
                    if pid.value in known and user.IsWindowVisible(hwnd):
                        visible = True
                        class_name = c.create_unicode_buffer(256)
                        user.GetClassNameW(hwnd, class_name, len(class_name))
                        # Class only: titles may contain private account or store information.
                        visible_classes.add(class_name.value)
                    return True

                user.EnumWindows(inspect, 0)
                sleeper.wait(0.04)
            if process.poll() is None:
                raise RuntimeError("隐藏EXE自检超时")
            if not result_file.exists():
                raise RuntimeError("EXE未输出自检报告，exit=" + str(process.returncode))
            report = json.loads(result_file.read_text(encoding="utf-8"))
            report["elapsed_ms"] = round((time.monotonic() - started) * 1000)
            report["exit_code"] = process.returncode
            report["PASS_exit_zero"] = process.returncode == 0
            report["PASS_no_visible_windows"] = not visible
            report["visible_window_classes"] = sorted(visible_classes)
            _gone, alive = psutil.wait_procs(list(known.values()), timeout=3)
            report["PASS_no_residual_process"] = not alive
            report["failed_checks"] = [name for name, value in report.items()
                                       if name.startswith("PASS_") and not value]
            report["RESULT"] = "PASS" if not report["failed_checks"] else "FAIL"
            return report
        finally:
            for child in reversed(list(known.values())):
                try:
                    if child.is_running():
                        child.kill()
                        child.wait(timeout=5)
                except psutil.Error:
                    pass
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
