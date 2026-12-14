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

    def test_contact_address_opens_direct_account_page_without_local_editor(self):
        self.client.account_origin = ORIGIN
        self.client.UA = 'offline-test-agent'
        self.client.session = Mock(cookies=[])
        with patch('backend_ui.session_cookies', return_value=[{'name':'sid','value':'synthetic',
                    'domain':'beta64.pospal.cn','path':'/','http_only':True,'secure':True}]) as cookies:
            self.frame._open_profile_editor('contact_address')
        self.assertEqual(len(self.pending), 1)
        self.assertEqual(self.factory.call_count, 1)
        self.assertEqual(self.frame._profile_windows, [])
        self.client._request.assert_not_called()
        work, _good, _failed = self.pending[0]
        self.worker.run.return_value = '\u540e\u53f0\u8d44\u6599\u7a97\u53e3\u5df2\u5173\u95ed'
        result = work()
        self.assertEqual(self.worker.run.call_args.args[0]['mode'], 'profile')
        self.assertEqual(self.worker.run.call_args.args[0]['path'], '/Setting/Info?defaultAction=openAddress')
        self.assertEqual(self.worker.run.call_args.args[0]['origin'], ORIGIN)
        self.assertTrue(cookies.called)
        self.client.get_basic_profile.assert_called_once_with()
        self.assertEqual(result['info'], self.client.get_basic_profile.return_value)

    def test_binding_click_queues_immediately_and_does_not_make_http_probe(self):
        self.client.account_origin = ORIGIN
        self.client.UA = 'offline-test-agent'
        self.client.session = Mock(cookies=[])
        with patch('backend_ui.binding_snapshot', return_value={'origin':ORIGIN,'mode':'binding',
                    'edit_type':'email','cookies':[],'user_agent':'offline-test-agent'}) as snapshot:
            self.frame._open_profile_editor('bound_email')
        self.assertEqual(len(self.pending), 1)
        snapshot.assert_called_once_with(self.client, 'bound_email')
        self.client._request.assert_not_called()
        self.assertIsNotNone(self.frame._profile_browser)
        self.assertEqual(self.frame._profile_windows, [])

    def test_direct_open_does_not_synchronously_drain_pending_ui_layout(self):
        with patch.object(self.frame, "update_idletasks") as flush:
            self.frame._open_profile_editor("bound_email")
            flush.assert_not_called()
        self.assertEqual(len(self.pending), 1)

    def test_slow_webview_startup_keeps_tk_heartbeat_responsive(self):
        self.app.async_runner.submit = self.real_submit
        started = threading.Event()
        self.worker.run.side_effect = lambda _context: (started.set(), time.sleep(0.35), "?????????")[-1]
        heartbeat = []
        self.app.after(25, lambda: heartbeat.append(time.monotonic()))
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
        self.assertEqual(threading.current_thread(), threading.main_thread())
        self.client._request.assert_not_called()

    def test_cancel_while_webview_starting_suppresses_late_profile_refresh(self):
        self.app.async_runner.submit = self.real_submit
        started, release = threading.Event(), threading.Event()
        def delayed_start(_context):
            started.set()
            release.wait(2)
            return "?????????"
        self.worker.run.side_effect = delayed_start
        self.frame._open_profile_editor('bound_mobile')
        deadline = time.monotonic() + 1.0
        while not started.is_set() and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.005)
        self.assertTrue(started.is_set())
        self.frame._stop_all_operations()
        release.set()
        deadline = time.monotonic() + 1.0
        while self.frame._profile_token is not None and time.monotonic() < deadline:
            self.app.update()
            time.sleep(0.005)
        self.app.update()
        self.client.get_basic_profile.assert_not_called()
        self.assertIsNone(self.frame._profile_token)

    def test_phone_and_email_both_open_native_wizard_without_duplicate_local_form(self):
        for field in ('bound_email', 'bound_mobile'):
            self.worker.run.return_value = '绑定窗口已关闭'
            self.frame._open_profile_editor(field)
            self.assertEqual(self.frame._profile_windows, [])
            self.assertTrue(self.frame._busy)
            self.complete()
            self.context_patch.assert_called_with(self.client, field)
            self.assertFalse(self.frame._busy)
            self.assertIsNone(self.frame._profile_browser)
            self.assertEqual(self.client.get_basic_profile.call_count,
                             1 if field == 'bound_email' else 2)
            self.client.get_info.assert_not_called()
            self.assertIn('基本资料已刷新', self.frame.status_var.get())

    def test_real_saved_marker_triggers_readback_not_local_assumed_values(self):
        self.worker.run.return_value = BINDING_SAVED
        self.client.get_basic_profile.return_value = {'bound_mobile': 'SERVER_VALUE'}
        with patch.object(self.frame, 'refresh') as refresh:
            self.frame._open_profile_editor('bound_mobile'); self.complete()
        refresh.assert_not_called()
        self.assertEqual(self.frame.profile_vars['bound_mobile'].get(), 'SERVER_VALUE')
        self.assertEqual(self.frame.info['bound_mobile'], 'SERVER_VALUE')
        self.client.get_basic_profile.assert_called_once_with()
        self.client.get_info.assert_not_called()
        self.assertIn('后台已确认', self.frame.status_var.get())

    def test_save_readback_failure_is_not_retried_and_never_reports_success(self):
        self.worker.run.return_value = BINDING_SAVED
        self.client.get_basic_profile.side_effect = RuntimeError('PRIVATE')
        self.frame._open_profile_editor('bound_email'); self.complete()
        self.assertIn('后台已接受', self.frame.status_var.get())
        self.assertNotIn('PRIVATE', self.frame.status_var.get())
        self.worker.run.assert_called_once()
        self.client.get_basic_profile.assert_called_once_with()

    def test_only_basic_fields_change_and_other_modules_remain_untouched(self):
        self.worker.run.return_value = '绑定窗口已关闭'
        self.frame.info.update({'account_address': 'ORIGINAL_URL', 'services': [('service', '已开通')],
                                'trial_available': True, 'current_industry': 'ORIGINAL_INDUSTRY'})
        before = dict(self.frame.info)
        products = self.frame._products
        members = self.frame._customers
        services = self.frame.tree.get_children()
        address = self.frame.number_var.get()
        self.client.get_basic_profile.return_value = {
            key: 'NEW_' + key for key in self.frame.profile_vars}
        self.client.get_basic_profile.return_value.update(username='WRONG', services=[],
                                                         trial_available=False)
        with patch.object(self.frame, 'refresh') as full_refresh:
            self.frame._open_profile_editor('bound_email')
            self.complete()
        full_refresh.assert_not_called()
        for key, var in self.frame.profile_vars.items():
            self.assertEqual(var.get(), 'NEW_' + key)
        for key, value in before.items():
            self.assertEqual(self.frame.info[key], value)
        self.assertIs(self.frame._products, products)
        self.assertIs(self.frame._customers, members)
        self.assertEqual(self.frame.tree.get_children(), services)
        self.assertEqual(self.frame.number_var.get(), address)
        self.client.get_basic_profile.assert_called_once_with()

    def test_closed_window_read_failure_keeps_previous_values_without_private_errors(self):
        self.worker.run.return_value = '绑定窗口已关闭'
        self.client.get_basic_profile.side_effect = RuntimeError('PRIVATE_COOKIE')
        self.frame.profile_vars['bound_email'].set('OLD_EMAIL')
        self.frame.info['bound_email'] = 'OLD_EMAIL'
        self.frame._open_profile_editor('bound_email')
        self.complete()
        self.assertEqual(self.frame.profile_vars['bound_email'].get(), 'OLD_EMAIL')
        self.assertEqual(self.frame.info['bound_email'], 'OLD_EMAIL')
        self.assertIn('刷新失败', self.frame.status_var.get())
        self.assertNotIn('PRIVATE', self.frame.status_var.get())
        self.assertFalse(self.frame._busy)
        self.client.get_basic_profile.assert_called_once_with()

    def test_uncertain_binding_still_reads_actual_basic_data_without_replaying_save(self):
        self.worker.run.side_effect = ValueError('PRIVATE_TOKEN')
        self.frame._open_profile_editor('bound_mobile')
        self.complete()
        self.worker.run.assert_called_once()
        self.client.get_basic_profile.assert_called_once_with()
        self.assertEqual(self.frame.profile_vars['bound_mobile'].get(), 'SERVER_VALUE')
        self.assertIn('未能确认', self.frame.status_var.get())
        self.assertNotIn('PRIVATE', self.frame.status_var.get())

    def test_stop_before_readback_suppresses_follow_up_request(self):
        self.worker.run.side_effect = lambda _: self.frame._stop_all_operations()
        self.frame._open_profile_editor('bound_mobile')
        self.complete()
        self.client.get_basic_profile.assert_not_called()
        self.assertFalse(self.frame._busy)

    def test_account_change_before_readback_suppresses_request(self):
        self.worker.run.side_effect = lambda _: self.frame.info.update(username='other')
        self.frame._open_profile_editor('bound_mobile')
        self.complete()
        self.client.get_basic_profile.assert_not_called()

    def test_result_from_old_readback_after_stop_does_not_touch_basic_data(self):
        self.worker.run.return_value = BINDING_SAVED
        self.frame._open_profile_editor('bound_mobile')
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
        self.assertEqual(self.factory.call_count, 1)
        self.frame.info = {'username': 'changed'}
        with patch.object(self.frame, 'refresh') as refresh:
            self.pending[0][1]({'info': {'bound_email':'stale'}, 'message':'stale'})
        refresh.assert_not_called()


if __name__ == '__main__':
    unittest.main()
