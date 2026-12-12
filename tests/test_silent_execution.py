"""Fail-closed checks for test-only native UI isolation, without opening windows."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch
import unittest

from run_tests_silent import (_api, isolated_desktop, require_noninteractive_webview_station,
                              selected_test_files, suppress_native_error_dialogs)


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
                # A no-GUI guard probe requests WinSta0 and must
                # reject it before any CLR/WebView import or window creation.
                startup = subprocess.STARTUPINFO()
                startup.lpDesktop = 'winsta0\\Default'
                result = subprocess.run([sys.executable, str(root / script), "pass"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                    creationflags=subprocess.CREATE_NO_WINDOW, startupinfo=startup,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8", "POSPAL_TEST_STATION": "WinSta0"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("No WebView was started", result.stderr)
                self.assertNotIn("Python.Runtime", result.stderr)

    def test_os_named_station_and_child_are_really_noninteractive(self) -> None:
        """Validate kernel handles and a fresh child, not only mocked station flags."""
        with isolated_desktop() as (station, desktop):
            self.assertNotEqual(station.lower(), 'winsta0')
            startup = subprocess.STARTUPINFO()
            startup.lpDesktop = station + '\\' + desktop
            code = "import sys; sys.path.insert(0, 'tests'); from mobile_verification import connect_test_desktop; connect_test_desktop(); from run_tests_silent import require_noninteractive_webview_station; require_noninteractive_webview_station(); print('NONINTERACTIVE_OK')"
            result = subprocess.run([sys.executable, '-B', '-c', code], startupinfo=startup,
                                    creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True,
                                    text=True, timeout=10, env={**os.environ, 'POSPAL_TEST_STATION': station,
                                                              'POSPAL_TEST_DESKTOP': desktop})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('NONINTERACTIVE_OK', result.stdout)

    def test_station_creation_failure_never_falls_back_to_interactive_desktop(self) -> None:
        api = _api()
        with patch('run_tests_silent._api', return_value=api), \
                patch.object(api, 'CreateWindowStationW', return_value=None), \
                patch.object(api, 'CreateDesktopW') as create, self.assertRaises(OSError):
            with isolated_desktop():
                self.fail('Isolation failure must not launch a child')
        create.assert_not_called()

    def test_full_inventory_omits_no_test_files_including_real_webview(self) -> None:
        root = Path(__file__).resolve().parent
        expected = sorted(p.name for p in root.glob('test_*.py'))
        selected = [p.name for p in selected_test_files('test_*.py')]
        self.assertEqual(selected, expected)
        self.assertIn('test_webview_responsiveness.py', selected)
        self.assertIn('test_marketing_webview.py', selected)
        self.assertIn('test_marketing_live_read.py', selected)
        with self.assertRaises(ValueError):
            selected_test_files('missing_test_file.py')

    def test_native_crash_ui_is_disabled_and_existing_flags_are_preserved(self) -> None:
        api = Mock()
        api.SetErrorMode.return_value = 0x1000
        with patch.object(ctypes, "WinDLL", return_value=api):
            suppress_native_error_dialogs()
        self.assertEqual(api.SetErrorMode.call_args.args[0], 0x9003)


if __name__ == "__main__":
    unittest.main()
