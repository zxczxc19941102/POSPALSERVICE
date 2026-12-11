"""Actual WebView2 actions are validated on local responses, without real writes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from mobile_verification import _ProcessJob


@unittest.skipUnless(sys.platform=='win32' and os.environ.get('POSPAL_TEST_DESKTOP'),
                     'Use tests/run_tests_silent.py on an isolated desktop')
class MarketingWebViewTests(unittest.TestCase):
    def test_all_seven_open_only_selected_record_and_do_not_submit_writes(self) -> None:
        for kind in ('pass','coupon','prepaid','shopping','privilege','gift','custom_code'):
            with self.subTest(kind=kind):
                startup = subprocess.STARTUPINFO()
                startup.lpDesktop='winsta0\\'+os.environ['POSPAL_TEST_DESKTOP']
                process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('marketing_webview_probe.py')),kind],
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',startupinfo=startup,
                    creationflags=subprocess.CREATE_NO_WINDOW|subprocess.NORMAL_PRIORITY_CLASS)
                job=_ProcessJob(process)
                try:
                    stdout,stderr=process.communicate(timeout=25)
                except subprocess.TimeoutExpired:
                    job.close();stdout,stderr=process.communicate(timeout=5)
                    self.fail('Marketing WebView timeout: '+stderr[-1000:])
                finally:
                    job.close()
                self.assertEqual(process.returncode,0,stderr)
                result=json.loads(stdout.strip().splitlines()[-1])
                self.assertNotIn('error',result,result)
                self.assertFalse(result.get('writes'),result)
                self.assertEqual(result['input']['chosen'],['selected'],result)
                self.assertEqual(result['input']['status'],'opened',result)
                self.assertEqual(result['input']['value'],'typed',result)
                self.assertEqual(result['input']['errors'],[],result)
                self.assertEqual(result['input']['confirmations'],1 if kind=='privilege' else 0,result)
                self.assertGreater(result['gap_samples'],5,result)
                self.assertLess(result['max_native_gap'],.25,result)
                self.assertLess(result['input_seconds'],.25,result)
                if kind in {'pass','prepaid','shopping','gift'}:
                    self.assertEqual(result['input']['store'],'123')
                print('Marketing WebView %s: gap=%.3fs input=%.3fs, no automatic writes' %
                      (kind,result['max_native_gap'],result['input_seconds']))


if __name__=='__main__':
    unittest.main()
