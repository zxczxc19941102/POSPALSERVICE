"""Check the real WebView2 message loop without touching the interactive desktop."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from mobile_verification import _ProcessJob


@unittest.skipUnless(sys.platform == 'win32' and os.environ.get('POSPAL_TEST_DESKTOP'),
                     'Use tests/run_tests_silent.py on an isolated desktop')
class RealWebViewResponsivenessTests(unittest.TestCase):
    def test_warm_and_loading_pages_accept_input_without_blocking_native_ui(self) -> None:
        for scenario in ('warm', 'early'):
            with self.subTest(scenario=scenario):
                startup = subprocess.STARTUPINFO()
                startup.lpDesktop = 'winsta0\\' + os.environ['POSPAL_TEST_DESKTOP']
                process = subprocess.Popen(
                    [sys.executable, str(Path(__file__).with_name('webview_response_probe.py')), scenario],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
                    startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.NORMAL_PRIORITY_CLASS)
                job = _ProcessJob(process)
                try:
                    stdout, stderr = process.communicate(timeout=25)
                except subprocess.TimeoutExpired:
                    job.close()
                    stdout, stderr = process.communicate(timeout=5)
                    self.fail('Real WebView event loop hung: ' + stderr[-1000:])
                finally:
                    job.close()
                self.assertEqual(process.returncode, 0, stderr)
                result = json.loads(stdout.strip().splitlines()[-1])
                self.assertNotIn('error', result)
                self.assertGreaterEqual(result['activation_seconds'], 0, result)
                self.assertLess(result['activation_seconds'], .3, result)
                self.assertGreater(result['gap_samples'], 10, result)
                self.assertLess(result['max_native_gap'], .25, result)
                self.assertLess(result['input_seconds'], .25, result)
                self.assertEqual(result['input'], dict(value='typed', target='email', overlay=False, errors=[]))
                if scenario == 'early':
                    self.assertTrue(result['early'], result)
                print('WebView %s: activation=%.3fs max_native_gap=%.3fs input=%.3fs' %
                      (scenario, result['activation_seconds'], result['max_native_gap'], result['input_seconds']))


if __name__ == '__main__':
    unittest.main()
