"""Offline contract, response validation and cancellation tests; never send real codes."""
from __future__ import annotations

import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import requests
from binding_native import BindingError, NativeBinding

ORIGIN = "https://beta64.pospal.cn"


def client(email: str = "old@example.invalid", mobile: str = "") -> SimpleNamespace:
    source = ('<input id="storeEmail" value="' + email + '"><input id="bindTel" value="' + mobile + '">'
              '<div id="validateAuthDiv"></div><div id="updateWithValidateDiv"></div>')
    page = SimpleNamespace(status_code=200, url=ORIGIN + '/Setting/Info', content=source.encode())
    result = SimpleNamespace(status_code=200, json=lambda: {'successed': True, 'canVerify': False})
    c = SimpleNamespace(account_origin=ORIGIN, INFO_URL=ORIGIN + '/Setting/Info',
                        _raise_if_cancelled=Mock(), get_basic_profile=Mock(return_value={'bound_email': 'server-value'}))
    c._request = Mock(side_effect=lambda method, *_a, **_k: page if method == 'GET' else result)
    return c


class NativeBindingContractTests(unittest.TestCase):
    def test_load_checks_current_origin_and_wx_without_sending_codes(self):
        c = client()
        f = NativeBinding(c, 'bound_email')
        result = f.load()
        self.assertTrue(result['requires_old'])
        self.assertEqual(c._request.call_count, 2)
        self.assertEqual(c._request.call_args.args[:2], ('POST', ORIGIN + '/Setting/CanVerifyByWX'))
        self.assertEqual(c._request.call_args.kwargs['data'], {'returnPath': '/Setting/Info?editType=email'})
        self.assertFalse(f.authorized)

    def test_password_and_old_email_code_are_required(self):
        c = client()
        f = NativeBinding(c, 'bound_email'); f.load()
        for password, code in [('', ''), ('synthetic', '')]:
            with self.assertRaises(BindingError): f.authorize(password, code)
        self.assertEqual(c._request.call_count, 2)
        f.authorize('synthetic', 'old-code')
        self.assertEqual(c._request.call_args.kwargs['data'], {'password': 'synthetic', 'emailCode': 'old-code'})
        self.assertTrue(f.authorized)

    def test_official_default_email_does_not_require_old_code(self):
        c = client(email='unbound@pospal.cn')
        f = NativeBinding(c, 'bound_email'); f.load(); f.authorize('synthetic', '')
        self.assertEqual(c._request.call_args.kwargs['data'], {'password': 'synthetic'})

    def test_existing_mobile_requires_old_sms_but_empty_mobile_does_not(self):
        for mobile, requires in [('', False), ('13800000000', True)]:
            c = client(mobile=mobile)
            f = NativeBinding(c, 'bound_mobile'); self.assertEqual(f.load()['requires_old'], requires)
            if requires:
                with self.assertRaises(BindingError): f.authorize('synthetic', '')
            f.authorize('synthetic', 'old-code' if requires else '')
            expected = {'password': 'synthetic'}
            if requires: expected['mobileNOCode'] = 'old-code'
            self.assertEqual(c._request.call_args.kwargs['data'], expected)

    def test_rejected_password_never_advances_and_redacts_echoed_values(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load()
        c._request.return_value = SimpleNamespace(status_code=200, json=lambda: {'successed': False, 'msg': '密码错误 synthetic old-code'})
        c._request.side_effect = None
        with self.assertRaises(BindingError) as error: f.authorize('synthetic', 'old-code')
        self.assertNotIn('synthetic', str(error.exception)); self.assertNotIn('old-code', str(error.exception))
        self.assertFalse(f.authorized)

    def test_wechat_required_or_unknown_fails_closed(self):
        for data in [{'successed': True, 'canVerify': True}, {'successed': True}]:
            c = client(); original = c._request.side_effect
            c._request.side_effect = lambda method, *a, **k: original(method, *a, **k) if method == 'GET' else SimpleNamespace(status_code=200, json=lambda: data)
            f = NativeBinding(c, 'bound_email')
            with self.assertRaisesRegex(BindingError, '微信'): f.load()
            self.assertFalse(f.ready)

    def test_email_sending_uses_observed_paths_and_parameters(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load()
        f.send_email(old=True)
        self.assertEqual(c._request.call_args.args[1], ORIGIN + '/Setting/GetOldVerifyCodeForUpdateEmail')
        self.assertEqual(c._request.call_args.kwargs['data'], {})
        with self.assertRaises(BindingError): f.send_email('new@example.invalid')
        f.authorize('synthetic', 'old-code'); f.send_email('new@example.invalid')
        self.assertEqual(c._request.call_args.kwargs['data'], {'email': 'new@example.invalid'})
        self.assertEqual(c._request.call_args.args[1], ORIGIN + '/Setting/GetVerifyCodeForUpdateEmail')

    def test_save_exact_contract_and_basic_only_readback(self):
        for field in ['bound_email', 'bound_mobile']:
            c = client(); f = NativeBinding(c, field); f.load(); f.authorize('synthetic', 'old-code')
            value = 'new@example.invalid' if field == 'bound_email' else '13800000000'
            result = f.save(value, 'new-code')
            expected = {'password': 'synthetic', 'verifyCode': 'new-code', 'wxCode': '', 'oldVerifyCode': 'old-code'}
            if field == 'bound_email': expected.update(email=value, oldEditType='email')
            else: expected['tel'] = value
            self.assertEqual(c._request.call_args.kwargs['data'], expected)
            self.assertEqual(result['info'], {'bound_email': 'server-value'})
            self.assertTrue(f.saved); self.assertEqual(f.password, '')
            c.get_basic_profile.assert_called_once_with()
            before = c._request.call_count
            with self.assertRaises(BindingError): f.save(value, 'new-code')
            self.assertEqual(c._request.call_count, before)

    def test_timeout_does_not_retry_or_allow_duplicate_save(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load(); f.authorize('synthetic', 'old-code')
        c._request.side_effect = requests.Timeout('PRIVATE_COOKIE')
        with self.assertRaises(BindingError) as error: f.save('new@example.invalid', 'code')
        self.assertTrue(error.exception.uncertain); self.assertTrue(f.uncertain)
        self.assertNotIn('PRIVATE', str(error.exception))
        before = c._request.call_count
        with self.assertRaises(BindingError): f.save('new@example.invalid', 'code')
        self.assertEqual(before, c._request.call_count)

    def test_server_rejected_code_keeps_form_retryable_without_readback(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load(); f.authorize('synthetic', 'old-code')
        c._request.side_effect = None
        c._request.return_value = SimpleNamespace(status_code=200, json=lambda: {'successed': False, 'msg': '验证码错误'})
        with self.assertRaisesRegex(BindingError, '验证码错误'): f.save('new@example.invalid', 'code')
        self.assertFalse(f.saved); self.assertFalse(f.uncertain)
        c.get_basic_profile.assert_not_called()

    def test_cancel_and_account_change_block_further_requests(self):
        for cancel in [False, True]:
            c = client(); f = NativeBinding(c, 'bound_email'); f.load()
            if cancel: f.cancel()
            else: c.account_origin = 'https://beta74.pospal.cn'
            before = c._request.call_count
            with self.assertRaises(BindingError): f.authorize('synthetic', 'code')
            self.assertEqual(c._request.call_count, before)
            self.assertEqual(f.password, '')

    def test_expired_auth_does_not_replay_old_code(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load(); f.authorize('synthetic', 'old-code')
        f.expires = time.monotonic() - 1
        before = c._request.call_count
        with self.assertRaises(BindingError): f.save('new@example.invalid', 'code')
        self.assertEqual(c._request.call_count, before)

    def test_readback_failure_never_replays_save(self):
        c = client(); f = NativeBinding(c, 'bound_email'); f.load(); f.authorize('synthetic', 'old-code')
        c.get_basic_profile.side_effect = RuntimeError('PRIVATE')
        result = f.save('new@example.invalid', 'code')
        self.assertIsNone(result['info']); self.assertIn('确认修改成功', result['message'])
        self.assertNotIn('PRIVATE', result['message']); self.assertTrue(f.saved)

    def test_sms_context_accepts_real_authorization_without_sending(self):
        c = client(mobile='13800000000')
        f = NativeBinding(c, 'bound_mobile'); f.load()
        script = ('function buildCaptcha() {} pospal.captchaV2 captchaVerifyParam '
                  '/Setting/GetOldVerifyCodeForUpdateMobileNO /Setting/GetVerifyCodeForUpdateMobileNO')
        script_page = SimpleNamespace(status_code=200, url=ORIGIN + '/Scripts/website.setting.info.js',
                                      content=script.encode())
        info_page = SimpleNamespace(status_code=200, url=ORIGIN + '/Setting/Info',
            content=('<input id="bindTel" value="13800000000">'
                     '<script src="/Scripts/website.setting.info.js"></script>').encode())
        result = SimpleNamespace(status_code=200, json=lambda: {'successed': True})
        c.UA = 'offline'
        c.session = requests.Session()
        c.session.cookies.set('session', 'SYNTHETIC', domain='.pospal.cn', secure=True)
        c._request.side_effect = [info_page, script_page]
        old_context = f.sms_context(old=True)
        self.assertTrue(old_context['old'])
        c._request.side_effect = None
        c._request.return_value = result
        f.authorize('synthetic', 'old-code')
        c._request.side_effect = [info_page, script_page]
        new_context = f.sms_context('13900000000')
        self.assertEqual(new_context['tel'], '13900000000')
        self.assertFalse(new_context['old'])

    def test_sms_uses_existing_official_challenge_and_never_fabricates_token(self):
        c = client(); f = NativeBinding(c, 'bound_mobile'); f.load()
        with self.assertRaises(BindingError): f.sms_context('13800000000')
        f.authorize('synthetic', '')
        f.writer.mobile_verification_context = Mock(return_value={'official': True})
        before = c._request.call_count
        self.assertEqual(f.sms_context('13800000000'), {'official': True})
        f.writer.mobile_verification_context.assert_called_once_with('13800000000', old=False)
        self.assertEqual(before, c._request.call_count)


if __name__ == '__main__':
    unittest.main()
