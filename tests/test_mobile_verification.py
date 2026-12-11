"""Offline contracts, safe lifecycle, single ESC confirmation and responsive layout."""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
import main
from mobile_verification import (MobileVerification, NEW_SMS, OLD_SMS, captcha_script,
                                 checked_origin, direct_profile_navigation_allowed, direct_profile_request_allowed, session_cookies)
from profile_edit import ProfileWriter
from ui_themes import PALETTES


def response(text: str, url: str = 'https://beta64.pospal.cn/Setting/Info') -> SimpleNamespace:
    return SimpleNamespace(content=text.encode('utf-8'), status_code=200, url=url)


class MobileContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = SimpleNamespace(account_origin='https://beta64.pospal.cn',
                                      INFO_URL='https://beta64.pospal.cn/Setting/Info',
                                      UA='test agent', session=requests.Session())
        self.client.session.cookies.set('session', 'PRIVATE_COOKIE', domain='.pospal.cn',
                                        secure=True, rest={'HttpOnly': None})
        self.page = response('<input id="bindTel" value="13800000000">'
                             '<script src="/scripts/website.setting.info.js?v=1"></script>')
        self.script = response('function buildCaptcha() {} pospal.captchaV2 captchaVerifyParam '
                               + OLD_SMS + ' ' + NEW_SMS)
        self.client._request = Mock(side_effect=[self.page, self.script])
        self.writer = ProfileWriter(self.client)

    def test_direct_profile_webview_is_pinned_to_the_account_origin(self) -> None:
        origin = 'https://beta64.pospal.cn'
        self.assertTrue(direct_profile_navigation_allowed(origin, origin + '/Setting/Info'))
        self.assertFalse(direct_profile_navigation_allowed(origin, 'http://beta64.pospal.cn/Setting/Info'))
        self.assertFalse(direct_profile_navigation_allowed(origin, 'https://beta65.pospal.cn/Setting/Info'))
        self.assertFalse(direct_profile_navigation_allowed(origin, 'https://evil.example/'))

    def test_direct_profile_blocks_cross_origin_mutations(self) -> None:
        origin = 'https://beta64.pospal.cn'
        self.assertTrue(direct_profile_request_allowed(origin, origin + '/Setting/Info', 'POST'))
        self.assertTrue(direct_profile_request_allowed(origin, origin + '/Setting/UpdateContact', 'PUT'))
        self.assertFalse(direct_profile_request_allowed(origin, 'https://beta65.pospal.cn/Setting/UpdateContact', 'POST'))
        self.assertFalse(direct_profile_request_allowed(origin, 'https://evil.example/UpdateContact', 'DELETE'))

    def test_old_context_uses_real_contract_and_only_get_requests(self) -> None:
        data = self.writer.mobile_verification_context(old=True)
        self.assertTrue(data['old'])
        self.assertEqual(data['tel'], '')
        self.assertEqual(data['cookies'][0]['value'], 'PRIVATE_COOKIE')
        self.assertTrue(data['cookies'][0]['http_only'])
        self.assertTrue(all(call.args[0] == 'GET' for call in self.client._request.call_args_list))

    def test_new_context_requires_current_identity_verification(self) -> None:
        with self.assertRaisesRegex(ValueError, '先验证'):
            self.writer.mobile_verification_context('13900000000')
        self.client._request.assert_not_called()
        self.client._profile_verified = ('marker', time.monotonic() + 10)
        data = self.writer.mobile_verification_context('13900000000')
        self.assertFalse(data['old'])
        self.assertEqual(data['tel'], '13900000000')

    def test_expired_identity_and_bad_phone_do_not_access_network(self) -> None:
        self.client._profile_verified = ('marker', time.monotonic() - 1)
        for value in ('13900000000', 'bad'):
            with self.assertRaises(ValueError):
                self.writer.mobile_verification_context(value)
        self.client._request.assert_not_called()

    def test_old_unbound_phone_and_login_expiry_stop(self) -> None:
        self.client._request.side_effect = [response('<input id="bindTel" value="">')]
        with self.assertRaisesRegex(ValueError, '未绑定'):
            self.writer.mobile_verification_context(old=True)
        self.client._request.side_effect = [response('website.account.login.js')]
        with self.assertRaisesRegex(ValueError, '登录已失效'):
            self.writer.mobile_verification_context(old=True)

    def test_changed_or_cross_origin_script_rejected(self) -> None:
        for html in ('<input id="bindTel" value="13800000000">',
                     '<input id="bindTel" value="13800000000">'
                     '<script src="https://evil.invalid/scripts/website.setting.info.js"></script>'):
            self.client._request.reset_mock(side_effect=True)
            self.client._request.side_effect = [response(html)]
            with self.assertRaisesRegex(ValueError, '页面已变更'):
                self.writer.mobile_verification_context(old=True)
            self.assertEqual(self.client._request.call_count, 1)
        self.client._request.side_effect = [self.page, response('unknown')]
        with self.assertRaisesRegex(ValueError, '接口无法确认'):
            self.writer.mobile_verification_context(old=True)

    def test_origin_validation_and_cookie_domain_scope(self) -> None:
        for origin in ('http://beta64.pospal.cn', 'https://beta64.pospal.cn.evil.invalid',
                       'https://user@beta64.pospal.cn', 'https://beta64.pospal.cn:443',
                       'https://beta64.pospal.cn/path'):
            with self.assertRaises(ValueError):
                checked_origin(origin)
        self.client.session.cookies.set('other-account', 'never', domain='beta49.pospal.cn')
        self.client.session.cookies.set('unrelated', 'never', domain='evilpospal.cn')
        self.client.session.cookies.set('expired', 'never', domain='.pospal.cn', expires=1)
        self.assertEqual([c['name'] for c in session_cookies(self.client)], ['session'])


class MobileLifecycleTests(unittest.TestCase):
    def test_cancel_before_start_does_not_spawn(self) -> None:
        worker = MobileVerification((0, 0, 680, 520), 0)
        worker.cancel()
        with patch('mobile_verification.subprocess.Popen') as spawn:
            self.assertIn('取消', worker.run({'origin': 'https://beta64.pospal.cn'}))
        spawn.assert_not_called()

    def test_context_is_private_pipe_only_and_result_sanitized(self) -> None:
        context = {'origin': 'https://beta64.pospal.cn', 'old': True,
                   'cookies': [{'name': 'cookie', 'value': 'PRIVATE_COOKIE'}]}
        for status, message in (('sms_sent', None), ('cancelled', None),
                                ('expired', '失效'), ('rejected', '未通过'),
                                ('uncertain', '不确定'), ('error', '未完成')):
            process = Mock(pid=123)
            process.communicate.return_value = (json.dumps({'status': status}), None)
            process.poll.return_value = 0
            worker = MobileVerification((10, 20, 680, 520), 0)
            with patch('mobile_verification.subprocess.Popen', return_value=process) as spawn, \
                    patch('mobile_verification._ProcessJob'):
                if message:
                    with self.assertRaisesRegex(ValueError, message):
                        worker.run(context)
                else:
                    self.assertIn('短信验证码已发送' if status == 'sms_sent' else '窗口已关闭', worker.run(context))
                args, kwargs = spawn.call_args
                self.assertNotIn('PRIVATE_COOKIE', str(args))
                self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
                self.assertIn('PRIVATE_COOKIE', process.communicate.call_args_list[0].args[0])
                self.assertIsNone(worker._process)

    def test_timeout_cancels_owned_helper_and_clears_handle(self) -> None:
        process = Mock(pid=123)
        process.poll.return_value = None
        process.communicate.side_effect = subprocess.TimeoutExpired('worker', 300)
        with patch('mobile_verification.subprocess.Popen', return_value=process), \
                patch('mobile_verification._ProcessJob') as job:
            worker = MobileVerification((0, 0, 680, 520), 0)
            with self.assertRaisesRegex(ValueError, '超时'):
                worker.run({'origin': 'https://beta64.pospal.cn'})
            job.return_value.close.assert_called_once()
            process.terminate.assert_called_once()
            self.assertIsNone(worker._process)

    def test_official_script_has_no_save_or_success_shortcut(self) -> None:
        script = captcha_script({'old':False, 'tel':'13900000000'})
        self.assertIn('captcha.captchaVerifyParam', script)
        self.assertIn('result.successed === true', script)
        self.assertIn('typeof result === \'object\'', script)
        self.assertIn('captcha.verifyCallback', script)
        self.assertIn("state.phase = 'cancelled'", script)
        self.assertIn('event.isTrusted', script)
        self.assertNotIn('UpdateMobileNOWithValidate', script)
        self.assertNotIn('ValidateStorePassword', script)
        self.assertNotIn('pywebview.api', script)


class WorkerRuntimeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'win32', 'Windows Job Objects only')
    def test_job_closes_only_owned_background_process(self) -> None:
        from mobile_verification import _ProcessJob
        process = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(30)'],
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            job = _ProcessJob(process)
            job.close()
            self.assertIsNotNone(process.wait(timeout=3))
            job.close()
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=3)

    @unittest.skipUnless(shutil.which('node'), 'Node used only for offline JavaScript tests')
    def test_official_callback_requires_real_response_and_does_not_replay_sms(self) -> None:
        # Local contract test only: no browser, network or captcha challenge.
        harness = r"""
const vm = require('vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const out = [];
for (const reply of [true, false, 'true', 1, null]) {
 const nodes = [];
 let ajax = [], shown = 0, escaped;
 const context = {window: {},
 document: {body: {appendChild(){}}, addEventListener(name, fn){escaped = fn;},
  createElement(){const node = {style:{},appendChild(){},disabled:false,querySelector(sel){const child={disabled:false};nodes.push(child);return child;}}; nodes.push(node); return node;}},
 buildCaptcha(){context.captcha = context.window.captcha = {show(){shown++;},refresh(){}}},
 pospal:{ajax(options){ajax.push(options);}}};
 context.window.pospal = context.pospal;
 vm.createContext(context);vm.runInContext(input.script, context);
 const button = nodes.find(node => node.onclick);
 button.onclick({isTrusted:false});
 if (shown !== 0) throw Error('Synthetic click accepted');
 button.onclick({isTrusted:true});
 context.captcha.verifyCallback();
 if (ajax.length !== 0) throw Error('Missing captcha proof accepted');
 context.captcha.captchaVerifyParam = 'UNIT_TEST_NOT_A_REAL_TOKEN';
 context.captcha.verifyCallback();context.captcha.verifyCallback();
 if (ajax.length !== 1 || shown !== 1) throw Error('Repeated SMS');
 if (context.window.__pospalDesktopSms.phase !== 'checking') throw Error('Premature success');
 ajax[0].success({successed:reply});
 out.push(context.window.__pospalDesktopSms.phase);
 escaped({key:'Escape', preventDefault(){},stopImmediatePropagation(){}});
 if (context.window.__pospalDesktopSms.phase !== 'cancelled') throw Error('Escape not cancelled');
}
console.log(JSON.stringify(out));
"""
        result = subprocess.run([shutil.which('node'), '-e', harness],
                                input=json.dumps({'script': captcha_script({'old': False, 'tel': '13900000000'})}),
                                text=True, capture_output=True, timeout=5,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), ['sms_sent', 'rejected', 'rejected', 'rejected', 'rejected'])


class EscapeAndLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        if hasattr(ctypes, 'windll'):
            ctypes.windll.imm32.ImmDisableIME(0)
        with patch.object(main, 'load_config', return_value={}):
            self.app = main.App(silent_smoke=True)
        self.frame = self.app.main_frame
        self.app.update()

    def tearDown(self) -> None:
        for job in self.app.tk.call('after', 'info'):
            self.app.after_cancel(job)
        self.app._on_close()

    def test_main_escape_asks_exactly_once_and_cancel_stays(self) -> None:
        with patch.object(main.messagebox, 'askyesno', return_value=False) as ask, \
                patch.object(self.app, '_on_close') as close:
            self.assertEqual(self.app._on_escape(SimpleNamespace(widget=self.frame)), 'break')
            ask.assert_called_once()
            close.assert_not_called()
            self.assertTrue(self.app.winfo_exists())
            self.assertFalse(self.app._exit_confirmation_active)

    def test_main_escape_confirm_closes_once(self) -> None:
        with patch.object(main.messagebox, 'askyesno', return_value=True) as ask, \
                patch.object(self.app, '_on_close') as close:
            self.app._on_escape(SimpleNamespace(widget=self.frame))
            ask.assert_called_once()
            close.assert_called_once()

    def test_escape_is_reentrant_safe(self) -> None:
        def answer(*_args, **_kwargs):
            self.app._on_escape(SimpleNamespace(widget=self.frame))
            return False
        with patch.object(main.messagebox, 'askyesno', side_effect=answer) as ask:
            self.app._on_escape(SimpleNamespace(widget=self.frame))
            ask.assert_called_once()

    def test_popup_escape_uses_cleanup_not_main_exit(self) -> None:
        popup = tk.Toplevel(self.app)
        popup.withdraw()
        close = Mock(side_effect=popup.destroy)
        popup.protocol('WM_DELETE_WINDOW', close)
        with patch.object(main.messagebox, 'askyesno') as ask:
            self.app._on_escape(SimpleNamespace(widget=popup))
            close.assert_called_once()
            ask.assert_not_called()
            self.assertTrue(self.app.winfo_exists())

    def test_main_x_uses_direct_close_without_escape_confirmation(self) -> None:
        self.assertIn('_on_close', self.app.protocol('WM_DELETE_WINDOW'))
        with patch.object(main.messagebox, 'askyesno') as ask:
            app = self.app
            # Inspect the real X handler path without destroying the test root twice.
            with patch.object(app, 'destroy') as destroy:
                app._on_close()
                destroy.assert_called_once()
            ask.assert_not_called()

    def test_miniapp_lists_keep_rows_at_short_heights_and_expand(self) -> None:
        frame = self.frame
        frame.pack_forget()
        for key in PALETTES:
            self.app.theme_manager.apply(key)
            for width, height in ((960, 800), (1100, 720), (1280, 1000)):
                with self.subTest(theme=key, size=(width, height)):
                    frame.place(x=0, y=0, width=width, height=height)
                    frame.catalog_pane.select(frame.miniapp_panel)
                    self.app.update()
                    for tree in (frame.miniapp_pay_tree, frame.miniapp_release_tree):
                        self.assertGreaterEqual(tree.winfo_height(), 80)
                        self.assertTrue(tree.cget('xscrollcommand'))
                        self.assertTrue(tree.cget('yscrollcommand'))
                        self.assertLessEqual(tree.winfo_x() + tree.winfo_width(), tree.master.winfo_width())
                    self.assertTrue(frame._account_details_collapsed)
                    release_box = frame.miniapp_release_tree.master
                    self.assertLessEqual(release_box.winfo_y() + release_box.winfo_height(), frame.miniapp_panel.winfo_height())
                    self.assertLessEqual(frame.status_bar.winfo_y() + frame.status_bar.winfo_height(), height)
        frame.place(x=0, y=0, width=1280, height=1400)
        self.app.update()
        self.assertGreater(frame.miniapp_release_tree.winfo_height(), 180)

    def test_mobile_editor_deduplicates_cancel_and_discards_late_result(self) -> None:
        pending = []
        self.app.async_runner.submit = lambda *args: pending.append(args)
        self.frame._logged_in = True
        self.frame.info = {'username': 'offline'}
        self.app.username = 'offline'
        with patch('backend_ui.MobileVerification') as factory, \
                patch('backend_ui.binding_snapshot', return_value={'unit': True, 'edit_type': 'mobileNO', 'mode': 'binding'}):
            worker = factory.return_value
            self.frame._open_profile_editor('bound_mobile')
            self.frame._open_profile_editor('bound_mobile')
            self.assertEqual(len(pending), 1)
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(self.frame._profile_windows, [])
            # Native WebView owns ESC; stop uses the same cancellation primitive.
            self.frame._stop_all_operations()
            worker.cancel.assert_called_once()
            self.assertIsNone(self.frame._profile_browser)
            self.assertFalse(self.frame._busy)
            pending[0][1]('旧验证码成功')
            self.assertNotEqual(self.frame.status_var.get(), '旧验证码成功')


if __name__ == '__main__':
    unittest.main()
