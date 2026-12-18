"""Run the Tk suite on an isolated Windows desktop without stealing focus."""
from __future__ import annotations

import argparse
import ctypes
from contextlib import contextmanager
from ctypes import wintypes
import os
import re
import time
from pathlib import Path
import subprocess
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_ACCESS = 0x000F01FF
STATION_ACCESS = 0x000F037F
STATION_TEST_FILES = frozenset({'test_webview_responsiveness.py', 'test_marketing_webview.py',
                                'test_marketing_live_read.py', 'test_marketing_create_contract_live.py', 'test_silent_execution.py', 'test_ui_scroll.py'})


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
    lib.CreateWindowStationW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    lib.CreateWindowStationW.restype = wintypes.HANDLE
    lib.GetProcessWindowStation.restype = wintypes.HANDLE
    lib.SetProcessWindowStation.argtypes = [wintypes.HANDLE]
    lib.SetProcessWindowStation.restype = wintypes.BOOL
    lib.CloseWindowStation.argtypes = [wintypes.HANDLE]
    lib.CloseWindowStation.restype = wintypes.BOOL
    lib.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    lib.GetUserObjectInformationW.restype = wintypes.BOOL
    return lib


@contextmanager
def station_security():
    """Grant temporary station access only to this token's user and SYSTEM."""
    class SecurityAttributes(ctypes.Structure):
        _fields_ = [('nLength', wintypes.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p),
                    ('bInheritHandle', wintypes.BOOL)]

    adv = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                                                       ctypes.POINTER(ctypes.c_void_p),
                                                                       ctypes.POINTER(wintypes.DWORD)]
    token = wintypes.HANDLE()
    sid = wintypes.LPWSTR()
    descriptor = ctypes.c_void_p()
    try:
        if not adv.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        needed = wintypes.DWORD()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))
        if not needed.value:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(needed.value)
        if not adv.GetTokenInformation(token, 1, buffer, len(buffer), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        user_sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        if not adv.ConvertSidToStringSidW(user_sid, ctypes.byref(sid)):
            raise ctypes.WinError(ctypes.get_last_error())
        sddl = f'D:P(A;;GA;;;SY)(A;;GA;;;{sid.value})'
        if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        yield SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
    finally:
        if descriptor:
            kernel.LocalFree(descriptor)
        if sid:
            kernel.LocalFree(ctypes.cast(sid, ctypes.c_void_p))
        if token:
            kernel.CloseHandle(token)


@contextmanager
def isolated_desktop():
    """Use an OS-named noninteractive station; named stations require admin rights."""
    lib = _api()
    original = lib.GetProcessWindowStation()
    station = desktop = None
    switched = False
    try:
        with station_security() as security:
            station = lib.CreateWindowStationW(None, 0, STATION_ACCESS, ctypes.byref(security))
        if not station:
            raise ctypes.WinError(ctypes.get_last_error())
        if not lib.SetProcessWindowStation(station):
            raise ctypes.WinError(ctypes.get_last_error())
        switched = True
        require_noninteractive_webview_station()
        name = ctypes.create_unicode_buffer(512)
        needed = wintypes.DWORD()
        if not lib.GetUserObjectInformationW(station, 2, name, ctypes.sizeof(name), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        desktop_name = 'PospalTests_' + uuid.uuid4().hex
        desktop = lib.CreateDesktopW(desktop_name, None, None, 0, DESKTOP_ACCESS, None)
        if not desktop:
            raise ctypes.WinError(ctypes.get_last_error())
        # Restore the launcher before importing project modules; only children
        # are connected to the explicitly qualified station/desktop pair.
        if not lib.SetProcessWindowStation(original):
            raise ctypes.WinError(ctypes.get_last_error())
        switched = False
        yield name.value, desktop_name
    finally:
        if switched:
            lib.SetProcessWindowStation(original)
        if desktop:
            lib.CloseDesktop(desktop)
        if station:
            lib.CloseWindowStation(station)



@contextmanager
def isolated_tk_desktop():
    """Tk mapped-layout tests need a display driver, but never the input desktop.

    No CLR or WebView may start here: their production entry and probes keep the
    stricter noninteractive-station check. Each Tk file still owns a private
    desktop and a fresh process; the launcher never calls SwitchDesktop.
    """
    lib = _api()
    name = 'PospalTests_' + uuid.uuid4().hex
    handle = lib.CreateDesktopW(name, None, None, 0, DESKTOP_ACCESS, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        station = ctypes.create_unicode_buffer(512)
        needed = wintypes.DWORD()
        if not lib.GetUserObjectInformationW(lib.GetProcessWindowStation(), 2, station,
                                             ctypes.sizeof(station), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield station.value, name
    finally:
        lib.CloseDesktop(handle)


def main() -> int:
    """Run tests in a hidden child process attached to a private desktop."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test_*.py")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--desktop", help=argparse.SUPPRESS)
    args = parser.parse_args()
    suppress_native_error_dialogs()
    if args.desktop:
        sys.path.insert(0, str(ROOT))
        from mobile_verification import connect_test_desktop
        needs_station = args.pattern in STATION_TEST_FILES
        connect_test_desktop(allow_interactive_station=not needs_station)
        lib = _api()
        desktop = lib.OpenDesktopW(args.desktop, 0, False, DESKTOP_ACCESS)
        if not desktop or not lib.SetThreadDesktop(desktop):
            raise ctypes.WinError(ctypes.get_last_error())
        if needs_station:
            require_noninteractive_webview_station()
        sys.path.insert(0, str(ROOT))
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern=args.pattern)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return 0 if result.wasSuccessful() else 1
    if os.name != "nt":
        parser.error("This silent Tk test runner requires Windows.")
    selected = selected_test_files(args.pattern)
    started = time.monotonic()
    total = skipped = 0
    for path in selected:
        remaining = args.timeout - (time.monotonic() - started)
        if remaining <= 0:
            print('FAIL: test run exceeded its time limit', file=sys.stderr)
            return 124
        print('[suite] ' + path.name, flush=True)
        code, count, omitted = run_test_file(path.name, remaining)
        total += count
        skipped += omitted
        if code:
            return code
    print(f'FULL_SUITE: {len(selected)} files; {total} tests; {skipped} skipped; '
          f'{time.monotonic() - started:.3f}s; PASS', flush=True)
    return 0


def selected_test_files(pattern: str) -> list[Path]:
    """Inventory all requested files without importing Tk in the launcher."""
    if any(c in pattern for c in '/\\'):
        raise ValueError('Test pattern must be a filename pattern')
    selected = sorted(path for path in (ROOT / 'tests').glob(pattern) if path.is_file() and path.suffix == '.py')
    if not selected:
        raise ValueError('No test files matched: ' + pattern)
    return selected


def run_test_file(pattern: str, timeout: float) -> tuple[int, int, int]:
    """Bound Tcl/GDI resource lifetime to one file, with no retries or omissions."""
    context = isolated_desktop if pattern in STATION_TEST_FILES else isolated_tk_desktop
    with context() as (station, name):
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1',
               'OMP_NUM_THREADS': '2', 'POSPAL_TEST_STATION': station, 'POSPAL_TEST_DESKTOP': name}
        process = subprocess.Popen(
            [sys.executable, '-B', str(Path(__file__).resolve()), '--desktop', name,
             '--pattern', pattern], cwd=ROOT, env=env,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
        )
        sys.path.insert(0, str(ROOT))
        from mobile_verification import _ProcessJob
        try:
            job = _ProcessJob(process)
        except BaseException:
            process.kill()
            process.communicate(timeout=10)
            raise
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            job.close()
            stdout, stderr = process.communicate(timeout=10)
            print('FAIL: test run exceeded its time limit', file=sys.stderr)
            return 124, 0, 0
        finally:
            job.close()
        if stdout:
            print(stdout, end='')
        if stderr:
            print(stderr, file=sys.stderr, end='')
        count = re.search(r'Ran (\d+) tests?', stderr)
        skipped = re.search(r'OK \(skipped=(\d+)\)', stderr)
        if process.returncode == 0 and not count:
            print('FAIL: test child returned without a unittest result', file=sys.stderr)
            return 1, 0, 0
        return process.returncode, int(count[1]) if count else 0, int(skipped[1]) if skipped else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, OSError, ValueError) as exc:
        print("FAIL: " + str(exc), file=sys.stderr)
        raise SystemExit(1)
