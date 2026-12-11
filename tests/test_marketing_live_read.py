"""Explicitly opt-in live reads; never run real saves or deletes in a test suite."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from mobile_verification import _ProcessJob


@unittest.skipUnless(os.environ.get('POSPAL_LIVE_USER') and os.environ.get('POSPAL_LIVE_PASSWORD')
                     and os.environ.get('POSPAL_TEST_DESKTOP'), 'Live read-only probe is opt-in')
class MarketingLiveReadOnlyTests(unittest.TestCase):
    def test_existing_editors_load_real_fields_without_any_write_attempt(self)->None:
        for kind in os.environ.get('POSPAL_LIVE_KINDS','pass,prepaid,shopping,privilege,gift').split(','):
            with self.subTest(kind=kind):
                startup=subprocess.STARTUPINFO();startup.lpDesktop='winsta0\\'+os.environ['POSPAL_TEST_DESKTOP']
                process=subprocess.Popen([sys.executable,str(Path(__file__).with_name('marketing_live_read_probe.py')),kind],
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',startupinfo=startup,
                    creationflags=subprocess.CREATE_NO_WINDOW|subprocess.NORMAL_PRIORITY_CLASS)
                job=_ProcessJob(process)
                try:
                    stdout,stderr=process.communicate(timeout=55)
                except subprocess.TimeoutExpired:
                    job.close();stdout,stderr=process.communicate(timeout=5)
                    self.fail('Live editor read timed out')
                finally:job.close()
                self.assertEqual(process.returncode,0,'Live read probe failed; no credentials or response bodies logged')
                result=json.loads(stdout.strip().splitlines()[-1])
                self.assertNotIn('error_type',result,result)
                self.assertTrue(result.get('editor_loaded'),result)
                self.assertFalse(result['write_attempts'],result)
                print('Live marketing %s: real editor fields loaded, all writes blocked, no save/delete performed'%kind)


if __name__=='__main__':unittest.main()
