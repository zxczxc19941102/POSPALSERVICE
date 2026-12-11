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
    if args.desktop:
        lib = _api()
        desktop = lib.OpenDesktopW(args.desktop, 0, False, DESKTOP_ACCESS)
        if not desktop or not lib.SetThreadDesktop(desktop):
            raise ctypes.WinError(ctypes.get_last_error())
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
        try:
            stdout, stderr = process.communicate(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            print("FAIL: test run exceeded its time limit", file=sys.stderr)
            return 124
        if stdout:
            print(stdout, end="")
        if stderr:
            print(stderr, file=sys.stderr, end="")
        return process.returncode
    finally:
        lib.CloseDesktop(desktop)


if __name__ == "__main__":
    raise SystemExit(main())
