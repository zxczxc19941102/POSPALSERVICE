"""Offline tests for the native binding workflow and its strict write boundary."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
import ctypes
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import requests
import main
from profile_binding import (BINDING_SAVED, COMMON_PATHS, EMAIL_PATHS, MOBILE_PATHS,
                             allowed_navigation, allowed_write, binding_script)
from profile_edit import ProfileWriter
from mobile_verification import (MobileVerification, checked_direct_profile_path,
                                 direct_profile_navigation_allowed, navigate_direct_profile)

ORIGIN = 'https://beta64.pospal.cn'


class BindingContractTests(unittest.TestCase):
    def test_address_editor_direct_action_is_navigated_on_the_same_origin(self):
        address_path = '/Setting/Info?defaultAction=openAddress'
        self.assertEqual(checked_direct_profile_path(address_path), address_path)
        with self.assertRaises(ValueError):
            checked_direct_profile_path('/Setting/Info?arbitrary=1')
        self.assertTrue(direct_profile_navigation_allowed(ORIGIN, ORIGIN + address_path))

        class FakeCore:
            Source = ORIGIN + '/Setting/Info'
            def __init__(self):
                self.visited = []
            def Navigate(self, target):
                self.visited.append(target)

        core = FakeCore()
        expected = ORIGIN + address_path
        self.assertEqual(navigate_direct_profile(core, ORIGIN, address_path), expected)
        self.assertEqual(core.visited, [expected])
        core.Source = expected
        navigate_direct_profile(core, ORIGIN, address_path)
        self.assertEqual(core.visited, [expected])

    def test_only_target_observed_write_routes_are_enabled(self):
        for path in COMMON_PATHS | MOBILE_PATHS:
            self.assertTrue(allowed_write(ORIGIN, ORIGIN + path, 'POST', 'mobileNO'))
        self.assertFalse(allowed_write(ORIGIN, ORIGIN + '/Setting/UpdateEmailWithVerifyCode', 'POST', 'mobileNO'))
        for path in COMMON_PATHS | EMAIL_PATHS | {'/Setting/GetOldVerifyCodeForUpdateMobileNO'}:
            self.assertTrue(allowed_write(ORIGIN, ORIGIN + path, 'POST', 'email'))
        for target in ('email', 'mobileNO'):
            for url, method in ((ORIGIN + '/Setting/UpdateStoreInfo', 'POST'),
                                (ORIGIN + '/Product/Delete', 'POST'),
                                ('https://beta74.pospal.cn/Setting/ValidateStorePassword', 'POST'),
                                ('https://beta64.pospal.cn.attacker.invalid/Setting/ValidateStorePassword', 'POST'),
                                (ORIGIN + '/Setting/ValidateStorePassword', 'PUT')):
                self.assertFalse(allowed_write(ORIGIN, url, method, target))
        self.assertFalse(allowed_write(ORIGIN, ORIGIN + '/Setting/UpdateMobileNOWithVerifyCode', 'POST', 'email'))
        self.assertFalse(allowed_write(ORIGIN, ORIGIN + '/Setting/GetVerifyCodeForUpdateMobileNO', 'POST', 'email'))

    def test_navigation_only_accepts_real_account_and_wx_return_for_this_target(self):
        self.assertTrue(allowed_navigation(ORIGIN, ORIGIN + '/Setting/Info', 'email'))
        self.assertTrue(allowed_navigation(ORIGIN, ORIGIN + '/Setting/Info?editType=email&successed=true&wxCode=unit', 'email'))
        for url in (ORIGIN + '/Account/Signin', ORIGIN + '/Product/Manage',
                    ORIGIN + '/Setting/Info?editType=mobileNO',
                    ORIGIN + '/Setting/Info?editType=email&editType=mobileNO',
                    'https://elsewhere.invalid/Setting/Info'):
            self.assertFalse(allowed_navigation(ORIGIN, url, 'email'))

    def test_read_context_does_not_send_password_sms_or_save(self):
        client = SimpleNamespace(account_origin=ORIGIN, UA='unit-agent', session=requests.Session(),
                                 _raise_if_cancelled=Mock())
        client.session.cookies.set('session', 'PRIVATE', domain='.pospal.cn')
        client._request = Mock(return_value=SimpleNamespace(status_code=200, url=ORIGIN + '/Setting/Info',
            content=b'<div id="validateAuthDiv"></div><div id="updateWithValidateDiv"></div>'))
        for field, target in (('bound_email', 'email'), ('bound_mobile', 'mobileNO')):
            context = ProfileWriter(client).binding_context(field)
            self.assertEqual(context['edit_type'], target)
            self.assertEqual(context['mode'], 'binding')
            self.assertEqual(set(context), {'origin', 'mode', 'edit_type', 'cookies', 'user_agent'})
        self.assertTrue(all(args.args[:2] == ('GET', ORIGIN + '/Setting/Info') for args in client._request.call_args_list))
        client._request.return_value.content = b'Changed backend'
        with self.assertRaisesRegex(ValueError, '结构已变化'):
            ProfileWriter(client).binding_context('bound_mobile')
        client._request.return_value.url = 'https://beta.pospal.cn/account/signin'
        with self.assertRaisesRegex(ValueError, '登录已失效'):
            ProfileWriter(client).binding_context('bound_email')

    def test_script_has_no_second_implementation_or_guessed_steps(self):
        for target in ('email', 'mobileNO'):
            script = binding_script(target)
            self.assertIn('editWithValidate.firstStep(target)', script)
            self.assertNotIn('ValidateStorePassword', script)
            self.assertNotIn('captchaVerifyParam', script)
            self.assertNotIn('fetch(', script)
            self.assertNotIn('finalStep =', script)
        with self.assertRaises(ValueError):
            binding_script('unknown')

    @unittest.skipUnless(shutil.which('node'), 'Node only runs local contract tests')
    def test_glue_preserves_official_parameters_and_rejects_false_success_or_replays(self):
        harness = r"""
const vm = require('vm');
const scripts = JSON.parse(require('fs').readFileSync(0,'utf8'));
for (const script of scripts) {
 for (const reply of [true,false,'true',1,null]) {
  let originalCalls=0, originalSuccess=0, originalComplete=0, forwards=[], first=[];
  let esc;
  const nodes = {};
  function node(){return {style:{}, appendChild(){}, querySelector(){return {addEventListener(){}};}};}
  for(const id of ['validateAuthDiv','updateWithValidateDiv','successedDiv']) nodes[id]=node();
  const context={URL,location:{href:'https://beta64.pospal.cn/Setting/Info',origin:'https://beta64.pospal.cn'},
   document:{body:node(),head:node(),getElementById(id){return nodes[id];},createElement:node,
    addEventListener(name,fn){esc=fn;}},
   editWithValidate:{firstStep(target){first.push(target);}, finalStep(){throw Error('Do not forge success');}},
   pospal:{ajax(options){originalCalls++;forwards.push(options);return 'original-return';}}};
  context.window=context;context.jQuery=()=>{};vm.createContext(context);
  vm.runInContext(script,context);
  if(first.length!==1) throw Error('Native entry not used');
  const target=first[0];
  const expected=target==='email'?'/Setting/UpdateEmailWithVerifyCode':'/Setting/UpdateMobileNOWithVerifyCode';
  context.pospal.ajax({url:'/Setting/ValidateStorePassword',data:{unit:'identity'}});
  if(originalCalls!==1) throw Error('Interfered with identity');
  const data={password:'UNIT_NOT_REAL',verifyCode:'UNIT_NOT_REAL',wxCode:'UNIT_NOT_REAL',oldEditType:'mobileNO'};
  const options={url:expected,data,
   success(result){originalSuccess++;},complete(){originalComplete++;}};
  if(context.pospal.ajax(options)!=='original-return') throw Error('Return value lost');
  context.pospal.ajax(options);
  if(originalCalls!==2 || forwards[1].data!==data) throw Error('Duplicate or altered payload');
  if(context.__pospalDesktopBinding.phase!=='editing') throw Error('Premature success');
  forwards[1].success({successed:reply});forwards[1].complete();
  if(originalSuccess!==1 || originalComplete!==1) throw Error('Lost native callbacks');
  if((context.__pospalDesktopBinding.phase==='saved')!==(reply===true)) throw Error('False success');
  if(reply===true){context.pospal.ajax(options);if(originalCalls!==2) throw Error('Repeated save');}
  else {
   context.pospal.ajax(options);forwards[2].error();forwards[2].complete();
   if(context.__pospalDesktopBinding.phase!=='uncertain') throw Error('Ambiguous save');
   context.pospal.ajax(options);if(originalCalls!==3) throw Error('Replayed uncertain save');
  }
 }
}
console.log('NATIVE_CALLBACKS_OK');
"""
        result = subprocess.run([shutil.which('node'), '-e', harness], input=json.dumps([
            binding_script('email'), binding_script('mobileNO')]), text=True, capture_output=True, timeout=5,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('NATIVE_CALLBACKS_OK', result.stdout)


class NativeBindingUiTests(unittest.TestCase):
    def setUp(self):
        if hasattr(ctypes, 'windll'):
            ctypes.windll.imm32.ImmDisableIME(0)
        with patch.object(main, 'load_config', return_value={}):
            self.app = main.App(silent_smoke=True)
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame.info = {'username': 'offline-user'}
        self.app.username = 'offline-user'
        self.client = Mock(account_origin=ORIGIN)
        self.app._client = self.client
        self.client.get_basic_profile.return_value = {'bound_mobile': 'SERVER_VALUE'}
        self.pending = []
        self.real_submit = self.app.async_runner.submit
        self.app.async_runner.submit = lambda *args: self.pending.append(args)
        self.factory = patch('backend_ui.MobileVerification').start()
        self.addCleanup(patch.stopall)
        self.worker = self.factory.return_value
        self.context_patch = patch('backend_ui.binding_snapshot', side_effect=lambda _client, field: {'origin': ORIGIN, 'mode': 'binding', 'edit_type': 'email' if field == 'bound_email' else 'mobileNO', 'cookies': [], 'user_agent': 'offline-agent'}).start()

    def tearDown(self):
        for job in self.app.tk.call('after','info'):
            self.app.after_cancel(job)
        self.app._on_close()

    def complete(self):
        work, good, bad = self.pending[-1]
        try: result = work()
        except Exception as exc: bad(exc)
        else: good(result)

    def test_contact_address_opens_inline_without_webview_or_main_thread_io(self):
        self.frame._open_profile_editor('contact_address')
        self.assertEqual(len(self.pending), 1)
        self.factory.assert_not_called()
        self.assertEqual(self.frame._profile_windows, [])
        self.client._request.assert_not_called()
        self.assertEqual(self.frame._binding_form.__class__.__name__, 'NativeAddressForm')
        self.frame._binding_form.cancel()

    def load_native(self, field='bound_mobile'):
        self.frame._open_profile_editor(field)
        form = self.frame._binding_form
        form.flow.ready = True
        form.flow.requires_old = field == 'bound_email'
        self.pending[-1][1]({'requires_old': form.flow.requires_old, 'original': ''})
        return form

    def test_binding_click_queues_immediately_and_does_not_make_http_probe(self):
        self.frame._open_profile_editor('bound_email')
        self.assertEqual(len(self.pending), 1)
        self.client._request.assert_not_called()
        self.factory.assert_not_called()
        self.assertIsNone(self.frame._profile_browser)
        self.assertEqual(self.frame._profile_windows, [])
        self.assertTrue(self.frame._binding_form.frame.winfo_exists())

    def test_direct_open_does_not_synchronously_drain_pending_ui_layout(self):
        with patch.object(self.frame, 'update_idletasks') as flush:
            self.frame._open_profile_editor('bound_email')
            flush.assert_not_called()
        self.assertEqual(len(self.pending), 1)

    def test_slow_native_load_keeps_tk_heartbeat_responsive(self):
        self.app.async_runner.submit = self.real_submit
        started = threading.Event()
        def slow(_flow):
            started.set()
            time.sleep(0.35)
            return {'requires_old': False, 'original': ''}
        heartbeat = []
        self.app.after(25, lambda: heartbeat.append(time.monotonic()))
        with patch('binding_native_ui.NativeBinding.load', slow):
            clicked = time.monotonic()
            self.frame._open_profile_editor('bound_email')
            self.assertLess(time.monotonic() - clicked, 0.12)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and self.frame._profile_token is not None:
                self.app.update()
                time.sleep(0.005)
        self.assertTrue(started.is_set())
        self.assertGreaterEqual(len(heartbeat), 1)
        self.assertIsNone(self.frame._profile_token)
        self.client._request.assert_not_called()

    def test_cancel_while_loading_suppresses_late_profile_refresh(self):
        self.frame._open_profile_editor('bound_mobile')
        callback = self.pending[-1][1]
        form = self.frame._binding_form
        self.frame._stop_all_operations()
        callback({'info': {'bound_mobile': 'STALE'}})
        self.assertTrue(form.closed)
        self.client.get_basic_profile.assert_not_called()
        self.assertIsNone(self.frame._profile_token)

    def test_phone_and_email_both_use_inline_native_controls(self):
        for field in ('bound_email', 'bound_mobile'):
            form = self.load_native(field)
            self.assertEqual(self.frame._profile_windows, [])
            self.assertIs(form.frame.master, self.frame.profile_body)
            self.assertFalse(self.frame._busy)
            self.factory.assert_not_called()
            form.cancel()
            self.assertIsNone(self.frame._binding_form)

    def enter_save(self):
        form = self.load_native()
        form.phase = 2
        form._render()
        form.value.set('13800000000')
        form.code.set('synthetic-code')
        return form

    def test_real_saved_response_updates_only_basic_profile(self):
        form = self.enter_save()
        form.flow.save = Mock(return_value={'info': {'bound_mobile': 'SERVER_VALUE'}, 'message': '修改成功'})
        with patch.object(self.frame, 'refresh') as refresh:
            form.advance()
            self.complete()
        refresh.assert_not_called()
        self.assertEqual(form.phase, 3)
        self.assertEqual(self.frame.profile_vars['bound_mobile'].get(), 'SERVER_VALUE')
        form.flow.save.assert_called_once_with('13800000000', 'synthetic-code')
        self.client.get_info.assert_not_called()

    def test_save_readback_failure_is_not_retried(self):
        form = self.enter_save()
        form.flow.save = Mock(return_value={'info': None, 'message': '后台已确认，读取失败，请刷新核对'})
        form.advance()
        self.complete()
        form.advance()
        form.flow.save.assert_called_once()
        self.assertIn('刷新核对', form.status.get())

    def test_only_basic_fields_change_and_other_modules_remain_untouched(self):
        self.frame.info.update({'account_address': 'ORIGINAL_URL', 'services': [('x', '不确定')], 'trial_available': True})
        before = dict(self.frame.info)
        products, members = self.frame._products, self.frame._customers
        form = self.enter_save()
        form.flow.save = Mock(return_value={'info': {'bound_mobile': 'SERVER', 'username': 'WRONG', 'services': []}, 'message': '修改成功'})
        form.advance()
        self.complete()
        self.assertEqual(self.frame.info['username'], before['username'])
        self.assertEqual(self.frame.info['services'], before['services'])
        self.assertIs(self.frame._products, products)
        self.assertIs(self.frame._customers, members)

    def test_cancel_erases_secrets_and_restores_profile_controls(self):
        form = self.load_native()
        form.password.set('PRIVATE_PASSWORD')
        form.code.set('PRIVATE_CODE')
        children = list(form.hidden)
        form.cancel()
        self.assertEqual(form.password.get(), '')
        self.assertEqual(form.code.get(), '')
        self.assertTrue(all(child.grid_info() for child in children))

    def test_uncertain_binding_is_not_replayed(self):
        from binding_native import BindingError
        form = self.enter_save()
        def uncertain(*_):
            form.flow.uncertain = True
            raise BindingError('结果不确定，请刷新核对', uncertain=True)
        form.flow.save = Mock(side_effect=uncertain)
        form.advance()
        self.complete()
        form.advance()
        form.flow.save.assert_called_once()
        self.assertIn('不确定', form.status.get())
        self.assertEqual(str(form.next['state']), 'disabled')

    def test_stop_before_work_suppresses_follow_up_request(self):
        form = self.enter_save()
        form.advance()
        work, good, bad = self.pending[-1]
        self.frame._stop_all_operations()
        try:
            result = work()
        except Exception as exc:
            bad(exc)
        else:
            good(result)
        self.client._request.assert_not_called()
        self.assertTrue(form.closed)

    def test_account_change_suppresses_callback(self):
        form = self.load_native()
        form.submit(lambda: 'stale', lambda _: self.frame.profile_vars['bound_email'].set('STALE'))
        good = self.pending[-1][1]
        self.frame.info['username'] = 'other'
        good('stale')
        self.assertNotEqual(self.frame.profile_vars['bound_email'].get(), 'STALE')

    def test_account_switch_before_queued_request_prevents_network(self):
        form = self.load_native()
        form.password.set('synthetic')
        form.advance()
        work, _good, _bad = self.pending[-1]
        self.frame.info['username'] = 'changed'
        from binding_native import BindingError
        with self.assertRaises(BindingError):
            work()
        self.client._request.assert_not_called()

    def test_send_is_single_flight_and_counts_down_without_network_polling(self):
        form = self.load_native('bound_email')
        form.flow.send_email = Mock(return_value='验证码已发送至邮箱')
        before = len(self.pending)
        form.send_code(old=True)
        form.send_code(old=True)
        self.assertEqual(len(self.pending), before + 1)
        self.complete()
        form.send_code(old=True)
        form.flow.send_email.assert_called_once_with('', old=True)
        self.assertIn('秒后重发', str(form.send['text']))
        self.assertEqual(str(form.send['state']), 'disabled')

    def test_uncertain_send_disables_replay_and_does_not_advance(self):
        from binding_native import BindingError
        form = self.load_native('bound_email')
        form.flow.send_email = Mock(side_effect=BindingError('发送结果不确定', uncertain=True))
        form.send_code(old=True)
        self.complete()
        form.send_code(old=True)
        form.flow.send_email.assert_called_once()
        self.assertEqual(form.phase, 1)
        self.assertEqual(str(form.send['state']), 'disabled')

    def test_authorize_failure_preserves_step_one_and_controls(self):
        from binding_native import BindingError
        form = self.load_native('bound_email')
        form.password.set('synthetic')
        form.old_code.set('old-code')
        form.flow.authorize = Mock(side_effect=BindingError('验证码错误'))
        form.advance()
        self.complete()
        self.assertEqual(form.phase, 1)
        self.assertIn('验证码错误', form.status.get())
        self.assertEqual(str(form.next['state']), 'normal')

    def test_reopen_after_cancel_queues_a_new_read(self):
        first = self.load_native()
        first.cancel()
        count = len(self.pending)
        self.frame._open_profile_editor('bound_email')
        self.assertEqual(len(self.pending), count + 1)
        self.assertIsNot(self.frame._binding_form, first)

    def test_slow_save_heartbeat_and_cancel_remain_responsive(self):
        form = self.enter_save()
        self.app.async_runner.submit = self.real_submit
        started = threading.Event()
        def slow(*_):
            started.set()
            time.sleep(0.4)
            return {'info': {'bound_mobile': 'STALE'}, 'message': 'saved'}
        form.flow.save = slow
        heartbeat = []
        self.app.after(25, lambda: heartbeat.append(time.monotonic()))
        clicked = time.monotonic()
        form.advance()
        self.assertLess(time.monotonic() - clicked, 0.12)
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and not heartbeat:
            self.app.update()
            time.sleep(0.005)
        self.assertTrue(started.is_set())
        self.assertTrue(heartbeat)
        cancelled = time.monotonic()
        form.cancel()
        self.assertLess(time.monotonic() - cancelled, 0.12)
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.005)
        self.assertNotEqual(self.frame.profile_vars['bound_mobile'].get(), 'STALE')

    def test_result_from_old_save_after_stop_does_not_touch_basic_data(self):
        form = self.enter_save()
        form.flow.save = Mock(return_value={'info': {'bound_mobile': 'STALE'}, 'message': 'saved'})
        form.advance()
        work, good, _ = self.pending[-1]
        result = work()
        self.frame._stop_all_operations()
        self.frame.profile_vars['bound_mobile'].set('CURRENT')
        good(result)
        self.assertEqual(self.frame.profile_vars['bound_mobile'].get(), 'CURRENT')

    def test_no_login_duplicate_open_and_account_switch_drop_late_results(self):
        self.frame._logged_in = False
        self.frame._open_profile_editor('bound_mobile')
        self.assertEqual(self.pending, [])
        self.frame._logged_in = True
        self.frame._open_profile_editor('bound_mobile')
        self.frame._open_profile_editor('bound_email')
        self.assertEqual(len(self.pending), 1)
        self.factory.assert_not_called()
        self.frame.info = {'username': 'changed'}
        self.pending[0][1]({'info': {'bound_email': 'stale'}, 'message': 'stale'})
        self.assertNotEqual(self.frame.profile_vars['bound_email'].get(), 'stale')


if __name__ == '__main__':
    unittest.main()
