"""Fail-closed checks for test-only native UI isolation, without opening windows."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch
import unittest

from run_tests_silent import require_noninteractive_webview_station, suppress_native_error_dialogs


class SilentExecutionTests(unittest.TestCase):
    """An interactive station must never reach WebView initialization."""

    def _station(self, name: str, visible: bool) -> Mock:
        api = Mock()
        def info(_handle, field, buffer, _size, _needed):
            if field == 2:
                buffer.value = name
            else:
                buffer[2] = int(visible)
            return True
        api.GetUserObjectInformationW.side_effect = info
        return api

    def test_interactive_station_is_rejected_even_with_a_private_desktop(self) -> None:
        for visible in (False, True):
            with self.subTest(visible=visible), patch.object(
                ctypes, "WinDLL", return_value=self._station("WinSta0", visible)
            ), self.assertRaisesRegex(RuntimeError, "No WebView was started"):
                require_noninteractive_webview_station()

    def test_visible_station_is_rejected_regardless_of_name(self) -> None:
        with patch.object(ctypes, "WinDLL", return_value=self._station("PospalTests_station", True)), \
                self.assertRaises(RuntimeError):
            require_noninteractive_webview_station()

    def test_noninteractive_station_is_accepted(self) -> None:
        with patch.object(ctypes, "WinDLL", return_value=self._station("Service_test_station", False)):
            require_noninteractive_webview_station()

    def test_all_real_probes_refuse_unsafe_station_before_webview_import(self) -> None:
        root = Path(__file__).resolve().parent
        for script in ("webview_response_probe.py", "marketing_webview_probe.py", "marketing_live_read_probe.py"):
            with self.subTest(script=script):
                result = subprocess.run([sys.executable, str(root / script), "pass"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("No WebView was started", result.stderr)
                self.assertNotIn("Python.Runtime", result.stderr)

    def test_native_crash_ui_is_disabled_and_existing_flags_are_preserved(self) -> None:
        api = Mock()
        api.SetErrorMode.return_value = 0x1000
        with patch.object(ctypes, "WinDLL", return_value=api):
            suppress_native_error_dialogs()
        self.assertEqual(api.SetErrorMode.call_args.args[0], 0x9003)


if __name__ == "__main__":
    unittest.main()
