"""Preloading is read-only, account-scoped and never a proxy for real CAPTCHA success."""
from __future__ import annotations

import io
import json
import queue
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch

import requests
import main
from binding_preload import WarmBindingVerification, binding_snapshot, session_stamp
from profile_binding import BINDING_SAVED

ORIGIN = 'https://beta64.pospal.cn'


def context():
    return {'origin': ORIGIN, 'mode': 'binding', 'edit_type': 'mobileNO',
            'cookies': [{'name':'auth','value':'PRIVATE','domain':'.pospal.cn','path':'/',
                         'http_only':True,'secure':True}], 'user_agent':'test'}


class PreloadProtocolTests(unittest.TestCase):
    def test_snapshot_has_no_network_and_stamp_changes_with_identity_not_target(self):
        client = Mock(account_origin=ORIGIN, UA='test', session=requests.Session())
        client.session.cookies.set('auth', 'PRIVATE', domain='.pospal.cn')
        mobile = binding_snapshot(client, 'bound_mobile')
        email = binding_snapshot(client, 'bound_email')
        self.assertEqual(session_stamp(mobile), session_stamp(email))
        client._request.assert_not_called()
        client.session.cookies.set('auth', 'NEW', domain='.pospal.cn')
        self.assertNotEqual(session_stamp(mobile), session_stamp(binding_snapshot(client)))
        with self.assertRaises(ValueError): binding_snapshot(client, 'unknown')

    def test_prepare_only_sends_preload_never_activation_and_keeps_credentials_private(self):
        process = Mock()
        process.poll.return_value = None
        process.stdout.readline.side_effect = [json.dumps({'status':'preloaded'})+'\n', '']
        worker = WarmBindingVerification((0,0,780,660), 0)
        with patch('binding_preload.subprocess.Popen', return_value=process) as spawn, \
                patch('binding_preload._ProcessJob') as job:
            worker._prepare(context())
        payload = json.loads(process.stdin.write.call_args.args[0])
        self.assertTrue(payload['preload'])
        self.assertNotIn('activate',payload)
        self.assertNotIn('PRIVATE',str(spawn.call_args.args))
        self.assertEqual(spawn.call_args.kwargs['stderr'],subprocess.DEVNULL)
        self.assertTrue(worker.ready.is_set())
        self.assertTrue(worker.finished.is_set())
        job.return_value.close.assert_called_once()

    def prepared(self, status='cancelled'):
        worker = WarmBindingVerification((10,20,780,660),0)
        process = Mock()
        process.poll.return_value = None
        worker._process = process
        worker._thread = Mock()
        worker._stamp = session_stamp(context())
        worker.started.set()
        def complete(payload):
            worker._result = status
            worker.finished.set()
        process.stdin.write.side_effect = complete
        return worker,process

    def test_activation_reuses_process_and_only_real_saved_status_is_success(self):
        for status in ('saved','cancelled','expired','uncertain','error'):
            worker,process = self.prepared(status)
            ctx = dict(context(),edit_type='email')
            with patch('binding_preload.subprocess.Popen') as spawn:
                if status in ('saved','cancelled'):
                    result = worker.run(ctx)
                    self.assertEqual(result == BINDING_SAVED,status=='saved')
                else:
                    with self.assertRaises(ValueError):worker.run(ctx)
            spawn.assert_not_called()
            self.assertEqual(json.loads(process.stdin.write.call_args.args[0])['activate'],'email')
            self.assertNotIn('PRIVATE',process.stdin.write.call_args.args[0])

    def test_account_mismatch_cancellation_and_pipe_failure_cleanup(self):
        worker,process = self.prepared()
        changed = dict(context(), origin='https://beta74.pospal.cn')
        with self.assertRaisesRegex(ValueError,'会话'):worker.run(changed)
        process.stdin.write.assert_not_called()
        process.terminate.assert_called_once()
        worker,process = self.prepared()
        process.stdin.write.side_effect = BrokenPipeError
        with self.assertRaisesRegex(ValueError,'失效'):worker.run(context())
        process.terminate.assert_called_once()
        worker,process = self.prepared()
        worker.cancel()
        with self.assertRaises(ValueError):worker.run(context())
        process.stdin.write.assert_not_called()

    def test_pool_is_single_use_bounded_and_expired_sessions_are_not_reused(self):
        worker,_ = self.prepared()
        self.assertTrue(worker.reusable(context()))
        with patch('binding_preload.time.monotonic', return_value=worker._created+601):
            self.assertFalse(worker.reusable(context()))
        worker._claimed=True
        self.assertFalse(worker.reusable(context()))
        worker.cancel()


class PreloadUiTests(unittest.TestCase):
    """The settings actions launch a visible account page without a warm-up window."""
    def setUp(self):
        with patch.object(main,'load_config',return_value={}):
            self.app=main.App(silent_smoke=True)
        self.frame=self.app.main_frame
        self.frame._logged_in=True
        self.frame.info={'username':'unit'}
        self.client=Mock(account_origin=ORIGIN, UA='offline-agent')
        self.client.get_basic_profile.return_value={'bound_mobile':'SERVER'}
        self.app._client=self.client
        self.snapshot=patch('backend_ui.binding_snapshot',return_value=context()).start()
        self.factory=patch('backend_ui.MobileVerification').start()
        self.addCleanup(patch.stopall)
        self.pending=[]
        self.app.async_runner.submit=lambda *args:self.pending.append(args)

    def tearDown(self):
        self.frame._cancel_mobile_verification()
        for job in self.app.tk.call('after','info'):
            self.app.after_cancel(job)
        self.app._on_close()

    def test_mobile_and_email_open_direct_backend_child_without_preload_or_local_popup(self):
        for field in ('bound_mobile','bound_email'):
            self.frame._open_profile_editor(field)
            self.assertEqual(self.frame._profile_windows,[])
            self.assertTrue(self.frame._busy)
            self.assertEqual(self.snapshot.call_args.args,(self.client,field))
            self.assertEqual(self.factory.call_count,1 if field=='bound_mobile' else 2)
            self.client._request.assert_not_called()
            self.factory.return_value.run.return_value='\u540e\u53f0\u7ed1\u5b9a\u9875\u9762\u5df2\u5173\u95ed'
            work,good,_bad=self.pending[-1]
            result=work()
            good(result)
            self.assertEqual(result['info']['bound_mobile'],'SERVER')
            self.assertEqual(self.factory.return_value.run.call_args.args[0]['mode'],'binding')
            self.pending.clear()
            self.frame._profile_token=None
            self.frame._busy=False

    def test_contact_address_opens_the_original_settings_url_with_existing_session(self):
        with patch('backend_ui.checked_origin',return_value=ORIGIN), \
                patch('backend_ui.session_cookies',return_value=context()['cookies']):
            self.frame._open_profile_editor('contact_address')
        self.assertEqual(self.frame._profile_windows,[])
        self.factory.return_value.run.return_value='\u540e\u53f0\u8d44\u6599\u7a97\u53e3\u5df2\u5173\u95ed'
        work,good,_bad=self.pending[-1]
        result=work()
        browser_context=self.factory.return_value.run.call_args.args[0]
        self.assertEqual(browser_context['mode'],'profile')
        self.assertEqual(browser_context['path'],'/Setting/Info?defaultAction=openAddress')
        self.assertEqual(browser_context['cookies'],context()['cookies'])
        self.assertEqual(result['info']['bound_mobile'],'SERVER')
        good(result)
        self.client._request.assert_not_called()

    def test_close_stop_and_login_guard_do_not_spawn_extra_helpers_or_replay_actions(self):
        self.frame._open_profile_editor('bound_mobile')
        worker=self.frame._profile_browser
        self.assertIsNotNone(worker)
        self.frame._cancel_mobile_verification()
        worker.cancel.assert_called_once()
        self.assertIsNone(self.frame._profile_browser)
        self.frame._logged_in=False
        count=self.factory.call_count
        self.frame._open_profile_editor('bound_email')
        self.assertEqual(self.factory.call_count,count)
        self.client._request.assert_not_called()


if __name__=='__main__':unittest.main()
