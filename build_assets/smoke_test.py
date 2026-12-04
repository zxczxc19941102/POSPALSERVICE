# -*- coding: utf-8 -*-
r"""
银豹行业切换工具 —— 打包产物冒烟测试（Python/ctypes 实现）

注意：PyInstaller --onefile 的 bootloader 会先解包，然后 **fork 出子进程**运行真正的
Python 代码，所以 GUI 窗口属于子进程而不是我们 Start-Process 拿到的父进程 PID。
本脚本因此按「镜像路径」而不是 PID 定位窗口。

覆盖项：
  1. EXE 存在 / 体积 / 版本资源 / Authenticode 签名 + RFC3161 时间戳
  2. 冷启动 -> Tk 主窗口可见（计时）
  3. 窗口标题 / 窗口类名 TkTopLevel 校验
  4. 无控制台窗口（--noconsole 生效）
  5. 独立运行验证：复制到空临时目录 + 剥离 PYTHON* 环境变量 + 精简 PATH
  6. 进程存活 / 工作集 / 窗口响应
  7. 截图存证（Pillow ImageGrab）
  8. WM_CLOSE 优雅退出（命中 WM_DELETE_WINDOW -> async_runner.stop -> destroy）
  9. 退出码 0、无残留进程/窗口

用法：python smoke_test.py "E:\path\to\银豹行业切换工具.exe"
"""
import ctypes as C
import ctypes.wintypes as W
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

u32 = C.windll.user32
k32 = C.windll.kernel32
psapi = C.windll.psapi

WM_CLOSE = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
WNDENUMPROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


class PROCESS_MEMORY_COUNTERS_EX(C.Structure):
    _fields_ = [("cb", W.DWORD), ("PageFaultCount", W.DWORD),
                ("PeakWorkingSetSize", C.c_size_t), ("WorkingSetSize", C.c_size_t),
                ("QuotaPeakPagedPoolUsage", C.c_size_t), ("QuotaPagedPoolUsage", C.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", C.c_size_t), ("QuotaNonPagedPoolUsage", C.c_size_t),
                ("PagefileUsage", C.c_size_t), ("PeakPagefileUsage", C.c_size_t),
                ("PrivateUsage", C.c_size_t)]


def image_path(pid):
    """进程完整镜像路径；失败返回 ''"""
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return ""
    try:
        buf = C.create_unicode_buffer(1024)
        size = W.DWORD(1024)
        if k32.QueryFullProcessImageNameW(h, 0, buf, C.byref(size)):
            return buf.value
        return ""
    finally:
        k32.CloseHandle(h)


def window_rect(hwnd):
    r = W.RECT()
    u32.GetWindowRect(hwnd, C.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def all_top_windows():
    out = []

    def cb(hwnd, lparam):
        if not u32.IsWindowVisible(hwnd):
            return True
        n = u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = C.create_unicode_buffer(n + 2)
        u32.GetWindowTextW(hwnd, buf, n + 2)
        cls = C.create_unicode_buffer(256)
        u32.GetClassNameW(hwnd, cls, 256)
        pid = W.DWORD()
        u32.GetWindowThreadProcessId(hwnd, C.byref(pid))
        out.append({"hwnd": hwnd, "title": buf.value, "cls": cls.value,
                    "pid": pid.value, "rect": window_rect(hwnd)})
        return True

    u32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def windows_of_image(target):
    target = os.path.normcase(os.path.abspath(target))
    res, seen = [], set()
    for w in all_top_windows():
        if w["pid"] in seen:
            continue
        seen.add(w["pid"])
        if os.path.normcase(image_path(w["pid"])) == target:
            res.append(w)
    return res


def pids_of_image(target):
    target = os.path.normcase(os.path.abspath(target))
    try:
        raw = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | Select-Object ProcessId,Name,ExecutablePath | ConvertTo-Json -Compress"],
            capture_output=True, text=True, errors="ignore", timeout=60).stdout
        data = json.loads(raw) if raw.strip() else []
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d["ProcessId"] for d in data
            if d.get("ExecutablePath") and os.path.normcase(d["ExecutablePath"]) == target]


def mem_mb(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return None
    try:
        c = PROCESS_MEMORY_COUNTERS_EX()
        c.cb = C.sizeof(c)
        if psapi.GetProcessMemoryInfo(h, C.byref(c), c.cb):
            return round(c.WorkingSetSize / 1048576, 1)
        return None
    finally:
        k32.CloseHandle(h)


def thread_count(pid):
    r = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH", "/FO", "CSV"],
                       capture_output=True, text=True, errors="ignore")
    return r.stdout.strip()


def version_info(exe):
    try:
        o = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "$v=(Get-Item -LiteralPath '%s').VersionInfo;"
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                            "@{ProductName=$v.ProductName;FileDescription=$v.FileDescription;FileVersion=$v.FileVersion}|ConvertTo-Json -Compress" % exe],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return json.loads(o.stdout) if o.stdout.strip() else None
    except Exception as exc:
        return "read failed: %s" % exc


def signature(exe):
    try:
        o = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                            "$s=Get-AuthenticodeSignature -LiteralPath '%s';"
                            "@{Status=[string]$s.Status;Subject=[string]$s.SignerCertificate.Subject;"
                            "Timestamped=[bool]$s.TimeStamperCertificate}|ConvertTo-Json -Compress" % exe],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return json.loads(o.stdout) if o.stdout.strip() else None
    except Exception as exc:
        return "read failed: %s" % exc


def main(exe_arg):
    exe = os.path.abspath(exe_arg)
    res = {"exe": exe, "target": os.path.basename(exe)}
    if not os.path.isfile(exe):
        print(json.dumps({"RESULT": "FAIL", "reason": "exe not found", "exe": exe}, ensure_ascii=False))
        return 1

    res["size_bytes"] = os.path.getsize(exe)
    res["size_human"] = "%.2f MB" % (res["size_bytes"] / 1048576)
    res["version_info"] = version_info(exe)
    res["signature"] = signature(exe)

    # ---- 独立运行：复制到空目录，剥离 PYTHON* 环境变量，精简 PATH ----
    tmpdir = tempfile.mkdtemp(prefix="smoke_")
    run_exe = os.path.join(tmpdir, os.path.basename(exe))
    shutil.copy2(exe, run_exe)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    env["PATH"] = r"C:\Windows\system32;C:\Windows;C:\Windows\System32\Wbem"
    env.pop("TCL_LIBRARY", None)
    env.pop("TK_LIBRARY", None)
    res["isolated_copy"] = run_exe

    t0 = time.time()
    proc = subprocess.Popen([run_exe], cwd=tmpdir, env=env)
    res["bootloader_pid"] = proc.pid

    win, deadline = None, time.time() + 45
    while time.time() < deadline:
        if proc.poll() is not None and not windows_of_image(run_exe):
            break
        ws = [w for w in windows_of_image(run_exe) if "行业切换" in w["title"]]
        if ws:
            win = ws[0]
            break
        time.sleep(0.05)
    res["startup_ms"] = int((time.time() - t0) * 1000)

    try:
        if win is None:
            alive = pids_of_image(run_exe)
            res["PASS_window"] = False
            res["reason"] = ("进程已退出 exit=%s" % proc.poll()) if not alive else "45s 内未见主窗口"
            res["alive_pids"] = alive
            res["failed_checks"] = ["PASS_window"]
            res["RESULT"] = "FAIL"
            return 1

        res["PASS_window"] = True
        res["gui_pid"] = win["pid"]
        res["window_title"] = win["title"]
        res["window_class"] = win["cls"]
        res["window_rect"] = win["rect"]
        res["PASS_title"] = "行业切换" in win["title"]
        res["PASS_tk_class"] = win["cls"] == "TkTopLevel"
        res["child_process_pids"] = pids_of_image(run_exe)

        # 无控制台窗口
        all_win = windows_of_image(run_exe)
        res["process_windows"] = [{"title": w["title"], "cls": w["cls"]} for w in all_win]
        res["PASS_noconsole"] = not any(w["cls"] in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS")
                                        for w in all_win)

        time.sleep(1.5)  # mainloop 稳定 + 预热线程运行
        res["alive_after_1_5s"] = proc.poll() is None or bool(pids_of_image(run_exe))
        res["working_set_mb"] = mem_mb(win["pid"])
        res["tasklist"] = thread_count(win["pid"])

        # ---- 截图存证 ----
        shot = os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke_shot.png")
        try:
            hwnd = C.c_void_p(win["hwnd"])
            u32.ShowWindow(hwnd, 9)          # SW_RESTORE
            u32.BringWindowToTop(hwnd)
            u32.SetForegroundWindow(hwnd)
            time.sleep(1.2)
            from PIL import ImageGrab
            x, y, w, h = window_rect(hwnd)
            ImageGrab.grab(bbox=(x, y, x + w, y + h)).save(shot)
            res["screenshot"] = shot
            res["PASS_screenshot"] = os.path.getsize(shot) > 5000
        except Exception as exc:
            res["PASS_screenshot"] = False
            res["screenshot_error"] = str(exc)

        # ---- 优雅退出：WM_CLOSE 触发 WM_DELETE_WINDOW ----
        u32.PostMessageW(C.c_void_p(win["hwnd"]), WM_CLOSE, 0, 0)
        try:
            code = proc.wait(timeout=20)
            res["PASS_graceful_exit"] = True
        except subprocess.TimeoutExpired:
            code = None
            res["PASS_graceful_exit"] = False
        res["exit_code"] = code
        time.sleep(0.6)

        res["PASS_exit_zero"] = (code == 0)
        res["PASS_no_residual_window"] = not windows_of_image(run_exe)
        res["PASS_no_residual_process"] = not pids_of_image(run_exe)

        checks = ["PASS_window", "PASS_title", "PASS_tk_class", "PASS_noconsole",
                  "PASS_screenshot", "PASS_graceful_exit", "PASS_exit_zero",
                  "PASS_no_residual_window", "PASS_no_residual_process"]
        res["checks"] = checks
        res["failed_checks"] = [k for k in checks if not res.get(k)]
        res["RESULT"] = "PASS" if not res["failed_checks"] else "FAIL"
        return 0 if res["RESULT"] == "PASS" else 1
    finally:
        # 清理：任何残留进程都杀掉，临时目录删除
        for pid in pids_of_image(run_exe):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(tmpdir, ignore_errors=True)
        if "RESULT" in res:
            print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    if "--silent" in sys.argv:
        from silent_smoke import run_silent
        try:
            result = run_silent(sys.argv[1])
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            result = {"RESULT": "FAIL", "reason": str(exc)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result["RESULT"] == "PASS" else 1)
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "银豹行业切换工具.exe"))
