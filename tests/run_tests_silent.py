"""Run the Tk suite on an isolated Windows desktop without stealing focus."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_ACCESS = 0x000F01FF


def suppress_native_error_dialogs() -> None:
    """Prevent native crashes in test descendants from opening Windows error UI."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetErrorMode.argtypes = [wintypes.UINT]
    kernel.SetErrorMode.restype = wintypes.UINT
    previous = kernel.SetErrorMode(0x0001 | 0x0002 | 0x8000)
    kernel.SetErrorMode(previous | 0x0001 | 0x0002 | 0x8000)


def require_noninteractive_webview_station() -> None:
    """Fail before importing WebView/CLR when its native threads could reach WinSta0.

    A private desktop alone does not contain pywebview's additional CLR STA thread.
    Never substitute window hiding, offscreen positioning or a passing Mock for
    an actual noninteractive process window station.
    """
    api = ctypes.WinDLL("user32", use_last_error=True)
    api.GetProcessWindowStation.restype = wintypes.HANDLE
    api.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    api.GetUserObjectInformationW.restype = wintypes.BOOL
    name = ctypes.create_unicode_buffer(512)
    needed = wintypes.DWORD()
    station = api.GetProcessWindowStation()
    if not api.GetUserObjectInformationW(station, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    flags = (wintypes.DWORD * 3)()
    if not api.GetUserObjectInformationW(station, 1, flags, ctypes.sizeof(flags), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    if name.value.lower() == "winsta0" or flags[2] & 1:
        raise RuntimeError("Silent WebView test blocked: an independently noninteractive window station "
                           "is required; private-desktop-only isolation is unsafe. No WebView was started.")


def _api():
    """Load Win32 desktop APIs with pointer-safe signatures."""
    lib = ctypes.WinDLL("user32", use_last_error=True)
    lib.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    lib.CreateDesktopW.restype = wintypes.HANDLE
    lib.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    lib.OpenDesktopW.restype = wintypes.HANDLE
    lib.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    lib.SetThreadDesktop.restype = wintypes.BOOL
    lib.CloseDesktop.argtypes = [wintypes.HANDLE]
    lib.CloseDesktop.restype = wintypes.BOOL
    return lib


def main() -> int:
    """Run tests in a hidden child process attached to a private desktop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--desktop", help=argparse.SUPPRESS)
    args = parser.parse_args()
    suppress_native_error_dialogs()
    if args.desktop:
        lib = _api()
        desktop = lib.OpenDesktopW(args.desktop, 0, False, DESKTOP_ACCESS)
        if not desktop or not lib.SetThreadDesktop(desktop):
            raise ctypes.WinError(ctypes.get_last_error())
        import fnmatch
        webview_tests = ("test_webview_responsiveness.py", "test_marketing_webview.py", "test_marketing_live_read.py")
        if any(fnmatch.fnmatch(name, args.pattern) for name in webview_tests):
            require_noninteractive_webview_station()
        sys.path.insert(0, str(ROOT))
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern=args.pattern)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    if os.name != "nt":
        parser.error("This silent Tk test runner requires Windows.")
    lib = _api()
    name = "PospalTests_" + uuid.uuid4().hex
    desktop = lib.CreateDesktopW(name, None, None, 0, DESKTOP_ACCESS, None)
    if not desktop:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        startup = subprocess.STARTUPINFO()
        startup.lpDesktop = "winsta0\\" + name
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "OMP_NUM_THREADS": "2", "POSPAL_TEST_DESKTOP": name}
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--desktop", name,
             "--pattern", args.pattern], cwd=ROOT, env=env, startupinfo=startup,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        sys.path.insert(0, str(ROOT))
        from mobile_verification import _ProcessJob
        job = _ProcessJob(process)
        try:
            stdout, stderr = process.communicate(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            job.close()
            stdout, stderr = process.communicate(timeout=10)
            print("FAIL: test run exceeded its time limit", file=sys.stderr)
            return 124
        finally:
            job.close()
        if stdout:
            print(stdout, end="")
        if stderr:
            print(stderr, file=sys.stderr, end="")
        return process.returncode
    finally:
        lib.CloseDesktop(desktop)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError) as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
