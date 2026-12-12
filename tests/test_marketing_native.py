"""Synthetic contracts and real Tk heartbeat checks; no live issuance or browser startup."""
from __future__ import annotations

from copy import deepcopy
import gc
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marketing_actions import MarketingAction
from marketing_native import (NativeMarketingService, NativeError, NativeUncertain, NativeDraft,
                              EditField, editor_fields, server_message, code_table)
from marketing_query import ENDPOINTS, MarketingQuery
import test_marketing_queries as existing

BIG = '9007199254740993123'
PREPAID = {'id': 100, 'name': '合成预付卡', 'remarks': '旧备注', 'prepaidCardType': 0,
    'uid': 9007199254740993123, 'userId': 123, 'assignUserIds': [], 'cardAmount': 20,
    'sellPrice': 19, 'beginDateTime': '2026-12-01 00:00:00', 'endDateTime': '2026-12-31 23:59:59',
    'sellInRShop': 1, 'sellInEShop': 0, 'isAllowBindMember': 0, 'allowTransfer': 0,
    'allowTransferForRshop': 0, 'enjoyCustomerDiscount': 0, 'prepaidcardCount': 1,
    'editCardAmount': 0, 'posPayCheckPwd': None,
    'productSelectionRule': {'ruleItems': [], 'isIncludeAll': 1}, 'durationInDays': None}
SHOPPING = {'id': 100, 'name': '合成购物卡', 'userId': 123, 'uid': int(BIG), 'assignUserIds': [],
    'payLimit': 50, 'allowSell': 1, 'durationInDays': None,
    'productSelectionRule': {'ruleItems': [{'entityType': 'category', 'entityKey': BIG, 'includeType': 1}], 'isIncludeAll': 0},
    'promotionProductDiscountList': []}
PRIVILEGE = {'UserId': 123, 'RuleUid': int(BIG), 'Name': '合成权益卡', 'SellPrice': 19,
    'MaxQuantity': 100, 'SellPersonLimit': 2, 'Description': '旧说明', 'AvailableType': 1,
    'AvailableDays': 30, 'AssignmentUserIds': [], 'PromotionTypeName': 'PrivilegeCardDiscount',
    'Enable': 1, 'EnjoyCustomerDiscount': False, 'Superimpose': '0', 'ActiveAtBuyTime': 0,
    'UsageLimitType': 0, 'CronExpression': '* * * * * ?', 'GiftItems': [],
    'PrivilegeDiscount': [{'productType': 0, 'discountType': 1, 'discount': 95,
                           'productSelectionRule': {'ruleItems': [{'entityKeyStr': BIG, 'entityKey': BIG}]}}]}
COUPON = {'id': 100, 'uid': int(BIG), 'name': '合成优惠券', 'type': 'PromotionCashBack', 'userId': 123,
          'promotionCoupon': {'id': 9, 'uid': int(BIG), 'txtUid': BIG, 'userId': 123,
                              'couponType': '10', 'name': '合成优惠券', 'codeLength': 12}}
GIFT = {'id': 100, 'uid': int(BIG), 'uidTxt': BIG, 'userId': 123, 'name': '合成礼包',
        'assignUserIds': [123], 'showInEshop': 1, 'showInRshop': 0, 'freeInEshop': 0,
        'sellPrice': 10, 'expireAutoRefund': 0, 'startDatetime': '2026-12-01', 'endDatetime': '2026-12-31 23:59:59',
        'GiftPackageItems': [{'id': 7, 'giftType': 2, 'giftUserId': 123, 'giftUid': BIG, 'quantity': 2, 'giftExtendSetting': '{"keep":true}'}]}


def synthetic(kind: str, control: str = 'btnEditRule'):
    record = deepcopy({'prepaid': PREPAID, 'shopping': SHOPPING, 'privilege': PRIVILEGE,
                       'coupon': COUPON, 'gift': GIFT}[kind])
    identity = (('data-userid', '123'), ('data-uid', BIG)) if kind == 'privilege' else (('data', BIG if kind == 'gift' else '100'),)
    action = MarketingAction(control, '编辑' if 'Edit' in control else '操作', identity)
    c = SimpleNamespace(account_origin='https://beta93.pospal.cn', _raise_if_cancelled=Mock(),
                        detail=record, posts=[], writes=[], failure=None)
    def permission(reader, _kind, _query, _page, _size, _action):
        html = existing.PAGE + '<input id="eshopUrlDomain" value="synthetic-store">'
        html += '<script>var hasEditPrepaidCardNameAuth = false; var hasEditPrepaidShoppingCardAuth = false;</script>'
        reader.context_html[kind] = html
        reader.contexts[kind] = SimpleNamespace(current_store='123')
        return {}
    def request(method, url, **kwargs):
        path = url.split('.pospal.cn')[-1]
        c.posts.append((method, path, deepcopy(kwargs)))
        if method == 'GET':
            return SimpleNamespace(url=url, status_code=200, text='<html>Valid consumer page</html>',
                headers={'Content-Type': 'text/html'}, json=lambda: {})
        data = kwargs.get('data', {})
        d = {'successed': True}
        if path.endswith('/FindRule'): d['rule'] = deepcopy(c.detail)
        elif path.endswith('/GetRuleDetail'): d['detail'] = deepcopy(c.detail)
        elif path.endswith('/FindPromotionCoupon'): d['promotionRule'] = deepcopy(c.detail)
        elif path.endswith('/LoadGiftPackage'): d['giftPackage'] = deepcopy(c.detail)
        elif path.endswith('/LoadRuleSummary'):
            d['summary'] = {'PrepaidCardRule': deepcopy(c.detail), 'TotalCardNum': 15, 'ActivateCardNum': 12, 'TotalBalance': 12000}
        elif path.endswith('/LoadCustomPayMethodsDDLJson'):
            d['options'] = [{'text': '储值卡', 'value': '20,20'}]
        elif path.endswith('/LoadCasheirDDLJson'):
            d['cashierDDL'] = [{'text': '合成收银员', 'value': BIG}]
        elif path.endswith('/DeleteRule'):
            c.writes.append((path, deepcopy(data)))
            if c.failure: raise c.failure
        elif path.endswith('/SaveGiftPackage'):
            c.writes.append((path, deepcopy(data)))
            if c.failure: raise c.failure
            saved = json.loads(data['giftpackageJson'])
            saved['GiftPackageItems'] = saved.pop('giftPackageItems')
            c.detail.update(saved)
        elif path.endswith('/SaveRule'):
            c.writes.append((path, deepcopy(data)))
            if c.failure: raise c.failure
            saved = json.loads(data.get('ruleJson', data.get('detailJson')))
            for key, val in saved.items():
                if key in ('beginDateTime', 'endDateTime'):
                    val += ' 00:00:00' if key == 'beginDateTime' else ' 23:59:59'
                if key == 'enable' and kind == 'privilege': key = 'Enable'
                c.detail[key] = val
        elif path.endswith('/ProduceCode') or path.endswith('/ProduceCoupon'):
            html = '<input id="' + ('hd_codeNumLimit' if kind == 'gift' else 'hd_couponNumLimit') + '" value="1000">'
            return SimpleNamespace(url=url, status_code=200, text=html)
        elif path.endswith('/LoadProduceLogList'):
            cls = 'showGiftPackageCodes' if kind == 'gift' else 'showCouponCodes'
            d['contentView'] = '<thead><tr><th>操作</th><th>数量</th></tr></thead><tbody><tr><td><a class="'+cls+'" data="'+BIG+'">查看</a></td><td>1</td></tr></tbody>'
        elif path.endswith('/LoadProduceLogCodes'):
            d['contentView'] = '<thead><tr><th>券码</th></tr></thead><tbody><tr><td>000012340001</td></tr></tbody>'
        elif path.endswith('/CheckHasWechatShopVip'): d['hasWechatShopVip'] = True
        elif path.endswith(('/ProduceCouponCodes', '/ProduceGiftPackageCodes', '/CreateCardByRandom', '/CreateCardByImport')):
            c.writes.append((path, deepcopy(data)))
            if c.failure: raise c.failure
        else: raise AssertionError(path)
        return SimpleNamespace(url=url, content=json.dumps(d).encode('utf8'), status_code=200,
                                headers={'Content-Type': 'application/json'})
    c._request = Mock(side_effect=request)
    return c, action, permission


class MarketingNativeContractTests(unittest.TestCase):
    def setUp(self):
        self.patches = []

    def tearDown(self):
        for p in reversed(self.patches): p.stop()

    def service(self, kind, control='btnEditRule'):
        c, a, permission = synthetic(kind, control)
        p = patch('marketing_native.prepare_action', side_effect=permission); p.start(); self.patches.append(p)
        return c, NativeMarketingService(c, kind, MarketingQuery(), a)

    def test_prepaid_date_contract_name_permission_and_unchanged_no_write(self):
        c, s = self.service('prepaid'); draft = s.load_edit()
        self.assertTrue(next(f for f in draft.fields if f.key == 'name').readonly)
        self.assertFalse(s.save_edit(draft, {}, lambda _: None)); self.assertFalse(c.writes)
        with self.assertRaises(NativeError): s.payload(draft, {'name': 'unauthorized rename'})
        self.assertTrue(s.save_edit(draft, {'remarks': '修改备注'}, lambda _: None))
        saved = json.loads(c.writes[0][1]['ruleJson'])
        self.assertEqual(saved['endDateTime'], '2026-12-31')
        self.assertEqual(c.detail['endDateTime'], '2026-12-31 23:59:59')
        self.assertEqual(saved['productSelectionRule'], PREPAID['productSelectionRule'])
        self.assertIsNone(saved['posPayCheckPwd'])
        self.assertEqual(saved['assignUserIds'], [])

    def test_shopping_keeps_scope_and_rejects_nonobserved_discount_list(self):
        c, s = self.service('shopping'); draft = s.load_edit()
        self.assertTrue(s.save_edit(draft, {'name': '新名'}, lambda _: None))
        self.assertEqual(json.loads(c.writes[0][1]['ruleJson'])['productSelectionRule'], SHOPPING['productSelectionRule'])
        draft.record['promotionProductDiscountList'] = [{'discount': 95}]
        with self.assertRaises(NativeError): s.payload(draft, {'name': 'other'})

    def test_privilege_save_uses_detail_json_preserves_discount_and_gifts(self):
        c, s = self.service('privilege'); draft = s.load_edit()
        self.assertFalse(draft.write_block)
        self.assertTrue(s.save_edit(draft, {'Description': '新说明'}, lambda _: None))
        path, payload = c.writes[0]
        self.assertEqual(path, '/CustomerPrivilegeCard/SaveRule')
        saved = json.loads(payload['detailJson'])
        self.assertEqual(saved['PrivilegeDiscount'], PRIVILEGE['PrivilegeDiscount'])
        self.assertEqual(saved['GiftItems'], PRIVILEGE['GiftItems'])
        self.assertEqual(saved['enable'], 1)

    def test_coupon_unverified_calculator_fails_closed_no_write(self):
        c, s = self.service('coupon', 'btnEditPromotion'); draft = s.load_edit()
        self.assertTrue(draft.write_block)
        with self.assertRaises(NativeError): s.save_edit(draft, {'name': 'new'}, lambda _: None)
        self.assertFalse(c.writes)

    def test_issuance_context_backend_limit_days_and_explicit_single_write(self):
        for kind, control, qty in [('coupon','btnProduceCode','couponNum'),('gift','produceGiftPackageCode','giftPackageCodeNum')]:
            with self.subTest(kind=kind):
                c, s = self.service(kind, control); ctx = s.code_context()
                self.assertEqual(ctx['limit'], 1000)
                fields = {'quantity': '1', 'mode': '1', 'seed': '00001', 'activate': False}
                path, payload = s.build_codes(ctx, fields)
                self.assertEqual(payload[qty], '1')
                self.assertEqual(payload['seedCode'], '00001')
                self.assertTrue(payload['isContinuous'])
                self.assertEqual(payload['ruleId' if kind=='coupon' else 'giftPackageId'], '100')
                self.assertFalse(c.writes)
                s.produce(ctx, fields)
                self.assertEqual(len(c.writes), 1)
                with self.assertRaises(NativeError): s.build_codes(ctx, {**fields, 'quantity': '1001'})
                with self.assertRaises(NativeError): s.build_codes(ctx, {**fields, 'mode': '2', 'prefix': '01!', 'digits': '9'})
                with self.assertRaises(NativeError): s.build_codes(ctx, {**fields, 'mode': '2', 'digits': '2'})

    def test_code_logs_bom_explicit_ids_and_leading_zeroes(self):
        c, s = self.service('gift', 'produceGiftPackageCode'); ctx=s.code_context()
        logs=s.logs(ctx, '2026-12-01','2026-12-12')
        self.assertEqual(logs['log_ids'], [BIG])
        codes=s.codes(ctx,BIG)
        self.assertEqual(codes['rows'][0].values[0], '000012340001')
        with self.assertRaises(NativeError): s.codes(ctx, '../../delete')
        with self.assertRaises(NativeError): s.logs(ctx, 'bad', '2026-12-12')

    def test_timeout_never_retries_and_cancel_prevents_any_new_request(self):
        c, s = self.service('prepaid'); draft=s.load_edit(); c.failure=TimeoutError()
        with self.assertRaises(NativeUncertain):s.save_edit(draft, {'remarks':'test'},lambda _:None)
        self.assertTrue(s.uncertain); self.assertEqual(len(c.writes),1)
        s.cancel(); count=len(c.posts)
        with self.assertRaises(NativeError):s.load_edit()
        self.assertEqual(len(c.posts),count)

    def test_activity_server_MSG_is_plain_text_and_valid_link_checked_without_redirects(self):
        c, s=self.service('coupon','shareCouponQrCode'); activity=s.activity()
        self.assertIn('&uid='+BIG,activity['url'])
        self.assertIn('buyCouponDetail',activity['url'])
        self.assertFalse(c.posts[-1][2]['allow_redirects'])
        self.assertEqual(server_message({'MSG':'<b>没有开通</b>'},'fallback'),'没有开通')
        denied=Mock(status_code=200,url=c.account_origin+'/Promotion/CheckHasWechatShopVip',content=b'{"successed":false,"MSG":"denied"}')
        c._request.return_value=denied; c._request.side_effect=None
        with self.assertRaisesRegex(NativeError,'denied'):s.activity()


    def test_code_tables_ignore_filler_and_keep_record_mapping_for_missing_operation(self):
        view = ('<thead><tr><th>\u64cd\u4f5c</th><th>\u6570\u91cf</th></tr></thead><tbody>'
                '<tr><td></td><td>3</td></tr><tr class="blank"><td></td><td></td></tr>'
                '<tr><td><a class="showCouponCodes" data="99">\u67e5\u770b</a></td><td>4</td></tr>'
                '<tr class="noRecord"><td colspan="2">none</td></tr></tbody>')
        result = code_table(view, log_controls={'showCouponCodes'})
        self.assertEqual(result['log_ids'], ['', '99'])
        self.assertEqual(len(result['rows']), 2)
        self.assertEqual(result['columns'], ('\u6570\u91cf',))
        self.assertEqual(result['rows'][1].uid, '99')

    def test_write_timeout_is_uncertain_and_no_retry_after_read_failure(self):
        c, s = self.service('prepaid'); draft = s.load_edit()
        c.failure = TimeoutError('synthetic timeout')
        with self.assertRaises(NativeUncertain): s.save_edit(draft, {'remarks':'new'}, Mock())
        original = len(c.writes)
        with self.assertRaises(NativeUncertain): s.save_edit(draft, {'remarks':'new'}, Mock())
        self.assertEqual(len(c.writes), original)
        self.assertTrue(s.uncertain)

    def test_shopping_percentage_above_100_never_saves(self):
        c, s = self.service('shopping'); draft = s.load_edit()
        with self.assertRaises(NativeError): s.save_edit(draft, {'payLimit':'101'}, Mock())
        self.assertFalse(c.writes)

    def test_prepaid_random_issuance_uses_observed_field_names_only(self):
        c, s = self.service('prepaid', 'btnCreateCard'); ctx = s.code_context()
        path, payload = s.build_codes(ctx, {'cardNum': '1', 'cardNoNum': '16', 'passwordNum': '8'})
        self.assertEqual(path, '/PrepaidCard/CreateCardByRandom')
        self.assertEqual(payload, {'ruleId': '100', 'cardNum': '1', 'cardNoNum': '16', 'passwordNum': '8'})
        for bad in ({'cardNum':'10001','cardNoNum':'16','passwordNum':'8'},
                    {'cardNum':'1','cardNoNum':'3','passwordNum':'8'},
                    {'cardNum':'1','cardNoNum':'16','passwordNum':'33'}):
            with self.assertRaises(NativeError): s.build_codes(ctx, bad)
        self.assertFalse(c.writes)

    def test_http_allowlist_rejects_cross_kind_and_unmarked_write(self):
        c, s = self.service('prepaid')
        for path, write in [('/ShoppingCard/SaveRule', True), ('/PrepaidCard/SaveRule', False), ('/Account/Delete', True)]:
            with self.subTest(path=path), self.assertRaises(NativeError):
                s.request(path, {}, write=write)
        self.assertFalse(c.posts)

    def test_issuance_cannot_repeat_after_success_or_timeout(self):
        for failure in (None, TimeoutError()):
            with self.subTest(failure=type(failure).__name__):
                c, s = self.service('gift', 'produceGiftPackageCode')
                ctx = s.code_context(); c.failure = failure
                fields = {'quantity': '1', 'mode': '1', 'seed': '00001'}
                if failure:
                    with self.assertRaises(NativeUncertain): s.produce(ctx, fields)
                else:
                    s.produce(ctx, fields)
                with self.assertRaises(NativeUncertain): s.produce(ctx, fields)
                self.assertEqual(len(c.writes), 1)

    def test_activity_rejects_http_error_and_preserves_server_MSG(self):
        c, s = self.service('gift', 'shareCouponQrCode')
        original = c._request.side_effect
        def request(method, url, **kwargs):
            if method == 'GET':
                return SimpleNamespace(url=url, status_code=403, json=lambda: {'MSG': 'SERVER DENIED'})
            return original(method, url, **kwargs)
        c._request.side_effect = request
        with self.assertRaisesRegex(NativeError, 'SERVER DENIED'): s.activity()


class MarketingNativeUITests(unittest.TestCase):
    setUp = existing.MarketingNativeTests.setUp
    def open_editor(self, kind='prepaid', control='btnEditRule'):
        from marketing_native_ui import NativeMarketingWindow
        c,a,permission=synthetic(kind,control)
        self.permission=patch('marketing_native.prepare_action',side_effect=permission);self.permission.start();self.addCleanup(self.permission.stop)
        c._request_get_original=c._request
        self.editor=NativeMarketingWindow(self.frame,c,kind,MarketingQuery(),a,1,50,lambda:True,lambda _:None)
        self.app.async_runner.submit = lambda work, good, bad: self.pending.append((work, good, bad))
        self.editor.load(); self.app.update()
        return c,self.editor

    def drain(self, predicate, seconds=5):
        end=time.monotonic()+seconds
        while not predicate() and time.monotonic()<end:
            self.app.update();time.sleep(.002)
        self.assertTrue(predicate())

    def tearDown(self):
        if getattr(self,'editor',None):self.editor.close(notify=False)
        for ident in self.app.tk.call('after', 'info'):
            self.app.after_cancel(ident)
        self.app.update()

    def test_rows_retain_variables_after_gc_and_minimum_size_does_not_lose_footer(self):
        c,editor=self.open_editor();work,done,bad,*_=self.pending.pop()
        done(work());self.drain(lambda:not editor.busy)
        gc.collect();self.app.update()
        self.assertEqual(editor.variables['name'].get(),PREPAID['name'])
        self.assertEqual(editor.variables['endDateTime'].get(),'2026-12-31')
        editor.window.geometry('640x520');self.app.update()
        self.assertLessEqual(editor.primary.winfo_rooty()+editor.primary.winfo_height(),editor.window.winfo_rooty()+editor.window.winfo_height())
        self.assertFalse(c.writes)

    def test_slow_read_heartbeat_cancel_and_ignore_late_callback(self):
        c,editor=self.open_editor();work,done,bad,*_=self.pending.pop()
        old=c._request.side_effect
        def slow(*args,**kwargs):time.sleep(.2);return old(*args,**kwargs)
        c._request.side_effect=slow
        result=[];error=[];beats=[]
        def beat():
            if editor.alive:beats.append(time.monotonic());self.app.after(15,beat)
        beat()
        def run():
            try:result.append(work())
            except Exception as exc:error.append(exc)
        t=threading.Thread(target=run,daemon=True);t.start()
        self.drain(lambda:not t.is_alive())
        self.assertFalse(error);done(result[0]);self.drain(lambda:not editor.busy)
        self.assertGreater(len(beats),4)
        gap=max(b-a for a,b in zip(beats,beats[1:]));print('Marketing native slow IO heartbeat max ms:',round(gap*1000))
        self.assertLess(gap,.16)
        editor.cancel();count=len(c.posts);done(result[0]);self.assertEqual(len(c.posts),count)

    def test_load_failure_shows_server_msg_and_does_not_open_browser(self):
        c,editor=self.open_editor('coupon','shareCouponQrCode');work,done,bad,*_=self.pending.pop()
        with patch('marketing_native_ui.messagebox.showerror') as msg:
            bad(NativeError('SERVER MSG'))
        self.assertEqual(msg.call_args.args[1],'SERVER MSG')
        self.assertEqual(str(editor.primary['state']),'disabled')


    def test_native_routes_preserve_account_scope_and_no_browser(self):
        from reports import ReportPage
        from marketing_actions import MarketingRow
        routes = [('coupon', 'btnEditPromotion'), ('coupon', 'btnProduceCode'),
                  ('prepaid', 'btnEditRule'),
                  ('prepaid', 'btnCreateCard'), ('shopping', 'btnEditRule'),
                  ('privilege', 'btnEditRule'), ('privilege', 'btnDeleteRule'),
                  ('gift', 'btnEdit'), ('gift', 'produceGiftPackageCode')]
        for kind, control in routes:
            with self.subTest(kind=kind, control=control):
                _, action, _ = synthetic(kind, control)
                result = ReportPage(('name',), [MarketingRow(('value',), actions=(action,))], 1)
                self.frame._marketing_states[kind] = {'query': MarketingQuery(), 'result': result}
                with patch('marketing_native_ui.NativeMarketingWindow') as cls, patch('marketing_ui.MobileVerification') as browser:
                    self.frame._marketing_action(kind, '0', action)
                    self.frame._marketing_action(kind, '0', action)
                    cls.assert_called_once(); cls.return_value.load.assert_called_once(); browser.assert_not_called()
                    valid, closed = cls.call_args.args[-2:]
                    self.assertTrue(valid())
                    closed(False)
                    self.assertNotIn(kind, self.frame._marketing_workers)
                    self.assertNotIn(kind, self.frame._marketing_tokens)
                    self.assertFalse(valid())

    def test_codes_timeout_stays_locked_after_reload_and_table_query(self):
        c, editor = self.open_editor('gift', 'produceGiftPackageCode')
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        editor.service.uncertain = True
        editor.load(); work, done, bad = self.pending.pop(); done(work())
        self.assertTrue(editor.service.uncertain)
        self.assertEqual(str(editor.primary['state']), 'disabled')
        editor.show_table({'columns': ('code',), 'rows': [], 'log_ids': []})
        self.assertEqual(str(editor.primary['state']), 'disabled')

    def test_edit_invalid_choice_is_error_not_tk_exception(self):
        c, editor = self.open_editor()
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        editor.variables['sellInRShop'].set('unknown')
        with patch('marketing_native_ui.messagebox.showerror') as msg:
            editor.save()
        msg.assert_called_once(); self.assertFalse(c.writes)


    def test_slow_save_keeps_heartbeat_progress_and_freezes_only_local_form(self):
        c, editor = self.open_editor()
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        editor.variables['remarks'].set('updated')
        original = c._request.side_effect
        def slow(*args, **kwargs):
            time.sleep(.12)
            return original(*args, **kwargs)
        c._request.side_effect = slow
        self.app.async_runner.submit_progress = self.real_submit
        self.app.async_runner.submit = lambda work, good, bad: self.pending.append((work, good, bad))
        beats = []
        def beat():
            if editor.alive:
                beats.append(time.monotonic()); self.app.after(15, beat)
        beat()
        with patch('marketing_native_ui.messagebox.askyesno', return_value=True):
            editor.save()
        self.assertTrue(editor.busy)
        self.assertTrue(editor._control_states)
        self.assertTrue(all('disabled' in widget.state() for widget, _ in editor._control_states))
        self.drain(lambda: bool(c.writes) and bool(self.pending), seconds=8)
        self.assertTrue(editor.changed)
        self.assertEqual(editor.progress.get(), 100)
        gap = max(b-a for a,b in zip(beats, beats[1:]))
        print('Native slow-save heartbeat max ms:', round(gap * 1000))
        self.assertLess(gap, .16)
        self.assertEqual(len(c.writes), 1)
        editor.cancel()

    def test_short_numeric_optimization_keeps_exact_wrapping_and_leading_zeroes(self):
        from marketing_native_ui import NativeCodeTable
        c, editor = self.open_editor('gift', 'produceGiftPackageCode')
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        self.assertIsInstance(editor.table, NativeCodeTable)
        self.assertEqual(editor.table._wrap('00001234', 240), ('00001234',))
        self.assertEqual(''.join(editor.table._wrap('0' * 200, 80)), '0' * 200)

    def test_large_code_list_batches_and_close_cancels_render(self):
        from reports import ReportRow
        c, editor = self.open_editor('gift', 'produceGiftPackageCode')
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        rows = [ReportRow(('00001', str(i))) for i in range(10000)]
        editor.show_table({'columns': ('code', 'seq'), 'rows': rows, 'log_ids': []})
        self.assertTrue(editor.busy)
        self.assertLess(len(editor.table.get_children()), 10000)
        beat = threading.Event(); timestamps = [time.monotonic()]
        cpu_stamps = [time.thread_time()]
        paint_times = []
        original_paint = editor.table._paint
        def timed_paint():
            start = time.perf_counter()
            try: original_paint()
            finally: paint_times.append(time.perf_counter() - start)
        editor.table._paint = timed_paint
        def heartbeat():
            timestamps.append(time.monotonic()); cpu_stamps.append(time.thread_time()); beat.set()
            if editor.alive and editor.busy:
                self.app.after(15, heartbeat)
        self.app.after(20, heartbeat)
        self.drain(lambda: beat.is_set() and not editor.busy)
        gap = max(b-a for a,b in zip(timestamps, timestamps[1:]))
        slow_index = max(range(len(timestamps)-1), key=lambda i: timestamps[i+1]-timestamps[i])
        print('Native 10000-code render heartbeat max ms:', round(gap*1000),
              'main-thread CPU during gap ms:', round((cpu_stamps[slow_index+1]-cpu_stamps[slow_index])*1000),
              'max viewport paint ms:', round(max(paint_times, default=0)*1000))
        self.assertLess(gap, .16)
        editor.show_table({'columns': ('code', 'seq'), 'rows': rows, 'log_ids': []})
        self.assertTrue(editor._after_ids)
        editor.cancel()
        self.assertFalse(editor._after_ids)
        self.app.update()


if __name__=='__main__':unittest.main()
