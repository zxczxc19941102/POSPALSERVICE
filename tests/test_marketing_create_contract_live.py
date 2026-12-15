"""Optional official JavaScript builder discovery, under noninteractive station only."""
from __future__ import annotations
import json,os,subprocess,sys,unittest
from pathlib import Path
from mobile_verification import _ProcessJob,worker_startupinfo

@unittest.skipUnless(os.environ.get('POSPAL_CREATE_CONTRACT_AUDIT')=='1' and os.environ.get('POSPAL_LIVE_USER') and os.environ.get('POSPAL_LIVE_PASSWORD'),'Official builder audit is opt-in')
class ContractAudit(unittest.TestCase):
    def test_official_builders_without_save_or_foreground(self):
        for kind in ('pass','prepaid','shopping','coupon','privilege'):
            with self.subTest(kind=kind):
                p=subprocess.Popen([sys.executable,str(Path(__file__).with_name('marketing_create_contract_probe.py')),kind],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf8',startupinfo=worker_startupinfo(),creationflags=subprocess.CREATE_NO_WINDOW)
                job=_ProcessJob(p)
                try:stdout,stderr=p.communicate(timeout=55)
                except subprocess.TimeoutExpired:
                    job.close();p.communicate(timeout=10);self.fail('Official builder probe timed out; environment blocked')
                finally:job.close()
                lines=[l for l in stdout.splitlines() if l.startswith('{')]
                self.assertEqual(p.returncode,0,'Official isolated probe failed; inspect sanitized local error artifact')
                self.assertTrue(lines,'Official probe returned no result')
                result=json.loads(lines[-1]);self.assertTrue(result.get('loaded'),result);self.assertTrue(result.get('write_gate_ready'),result)
                self.assertTrue(result.get('create_sentinel_verified'), result)
                print('Official create builder '+kind+': loaded; save never called; isolated station enforced')
