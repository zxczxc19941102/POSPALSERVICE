"""Marketing regressions: real Tk menus and asynchronous native UI, synthetic server."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marketing_actions import MarketingAction, MarketingRow
from marketing_native import NativeError, NativeUncertain
from marketing_query import MarketingQuery
from reports import ReportPage
import test_marketing_native as native
from test_marketing_native import synthetic, BIG


class RevisedContracts(unittest.TestCase):
    """Additional contracts; the existing test suite remains unchanged."""
    setUp = native.MarketingNativeContractTests.setUp
    tearDown = native.MarketingNativeContractTests.tearDown
    service = native.MarketingNativeContractTests.service

    def test_gift_native_save_preserves_items_scope_and_reads_back(self):
        c, service = self.service('gift', 'btnEdit')
        draft = service.load_edit()
        before = deepcopy(draft.record['GiftPackageItems'])
        self.assertTrue(service.save_edit(draft, {'name': '新礼包', '@gift.0.quantity': '3', 'endDatetime': '2026-12-30'}))
        self.assertEqual(len(c.writes), 1)
        payload = json.loads(c.writes[0][1]['giftpackageJson'])
        self.assertEqual(payload['assignUserIds'], [123])
        self.assertEqual(payload['giftPackageItems'][0]['giftExtendSetting'], before[0]['giftExtendSetting'])
        self.assertEqual(payload['giftPackageItems'][0]['giftUid'], BIG)
        self.assertEqual(payload['giftPackageItems'][0]['quantity'], '3')
        self.assertEqual(payload['endDatetime'], '2026-12-30 23:59:59')
        with self.assertRaises(NativeError):
            service.payload(service.load_edit(), {'freeInEshop': 1})

    def test_privilege_native_delete_exact_identity_no_retry_on_timeout(self):
        c, service = self.service('privilege', 'btnDeleteRule')
        draft = service.load_edit()
        service.delete_privilege(draft)
        self.assertEqual(c.writes, [('/CustomerPrivilegeCard/DeleteRule', {'userId': 123, 'uid': int(BIG)})])
        with self.assertRaises(NativeUncertain): service.delete_privilege(draft)
        c, service = self.service('privilege', 'btnDeleteRule')
        draft = service.load_edit(); c.failure = TimeoutError()
        with self.assertRaises(NativeUncertain): service.delete_privilege(draft)
        with self.assertRaises(NativeUncertain): service.delete_privilege(draft)
        self.assertEqual(len(c.writes), 1)

    def test_privilege_nested_discount_is_named_editable_and_bounded(self):
        c, service = self.service('privilege')
        draft = service.load_edit()
        payload = service.payload(draft, {'@discount.0.discount': '80'})
        self.assertEqual(payload['PrivilegeDiscount'][0]['discount'], '80')
        self.assertEqual(payload['PrivilegeDiscount'][0]['productSelectionRule'], c.detail['PrivilegeDiscount'][0]['productSelectionRule'])
        with self.assertRaises(NativeError): service.payload(draft, {'@discount.0.discount': '101'})

    def test_prepaid_activation_payment_and_cashier_are_backend_options_only(self):
        c, service = self.service('prepaid', 'btnCreateCard')
        ctx = service.code_context()
        fields = dict(cardNum='1', cardNoNum='16', passwordNum='8', activate=True, payment='20,20', cashier=BIG)
        _, payload = service.build_codes(ctx, fields)
        self.assertEqual(payload['payMethodStr'], '储值卡_20')
        self.assertEqual(payload['selectCashierUid'], BIG)
        fields['activate'] = False
        self.assertNotIn('payMethodStr', service.build_codes(ctx, fields)[1])
        fields.update(activate=True, payment='invented')
        with self.assertRaises(NativeError): service.build_codes(ctx, fields)
        self.assertFalse(c.writes)

    def test_prepaid_import_is_bounded_single_submit_and_correct_multipart(self):
        c, service = self.service('prepaid', 'btnCreateCard'); ctx = service.code_context()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cards.xls'; path.write_bytes(b'synthetic xls content')
            service.import_cards(ctx, {'activate': False}, str(path))
            post = c.posts[-1]
            self.assertEqual(post[1], '/PrepaidCard/CreateCardByImport')
            self.assertEqual(post[2]['params'], {'ruleId': '100'})
            self.assertEqual(post[2]['files']['file'][0], 'cards.xls')
            self.assertEqual(post[2]['files']['file'][1], path.read_bytes())
            with self.assertRaises(NativeUncertain): service.import_cards(ctx, {}, str(path))
            self.assertEqual(len(c.writes), 1)


    def test_privilege_usage_limits_are_mutually_exclusive(self):
        c, service = self.service('privilege')
        draft = service.load_edit()
        payload = service.payload(draft, {'@usageMode': '2', 'UsageLimitType': 1, 'UsageLimitTicketsNum': '3'})
        self.assertEqual(payload['UsageLimitTicketsNum'], '3')
        self.assertIsNone(payload['UsageLimitTimes'])
        with self.assertRaises(NativeError):
            service.payload(draft, {'@usageMode': '2', 'UsageLimitType': 1})
        c.detail['IsEditNewVersionRule'] = True
        with self.assertRaises(NativeError):
            service.payload(service.load_edit(), {'UsageLimitType': 2})

    def test_cancel_during_write_keeps_result_uncertain(self):
        c, service = self.service('privilege', 'btnDeleteRule')
        original = c._request.side_effect
        def request(method, url, **kwargs):
            result = original(method, url, **kwargs)
            if url.endswith('/DeleteRule'):
                service.cancel()
            return result
        c._request.side_effect = request
        with self.assertRaises(NativeError):
            service.delete_privilege(service.load_edit())
        self.assertTrue(service.uncertain)
        self.assertEqual(len(c.writes), 1)


class RevisedNativeUI(unittest.TestCase):
    setUp = native.MarketingNativeUITests.setUp
    open_editor = native.MarketingNativeUITests.open_editor
    drain = native.MarketingNativeUITests.drain
    tearDown = native.MarketingNativeUITests.tearDown
    def test_published_context_menu_survives_until_asynchronous_selection(self):
        from marketing_table_ui import MarketingTable
        selected = []
        table = MarketingTable(self.app, command=lambda *args: selected.append(args))
        table.configure(columns=('action',))
        table.insert('', 'end', iid='0', values=('编辑',))
        action = MarketingAction('btnEditPassProduct', '编辑', (('data', '100'),))
        table.set_actions('0', (action,))
        with patch.object(table, 'identify_row', return_value='0'), patch('tkinter.Menu.tk_popup'):
            table._menu(SimpleNamespace(y=50, x_root=10, y_root=10))
        menu = table._context_menu
        self.assertTrue(menu.winfo_exists())
        self.app.after(1, lambda: menu.invoke(0))
        self.drain(lambda: bool(selected))
        self.assertEqual(selected, [('0', action)])
        with patch.object(table, 'identify_row', return_value='0'), patch('tkinter.Menu.tk_popup'):
            table._menu(SimpleNamespace(y=50, x_root=10, y_root=10))
        self.assertFalse(menu.winfo_exists())
        table.destroy()

    def test_coupon_and_gift_code_type_hides_and_clears_inactive_parameters(self):
        for kind, control in [('coupon', 'btnProduceCode'), ('gift', 'produceGiftPackageCode')]:
            with self.subTest(kind=kind):
                c, editor = self.open_editor(kind, control)
                work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
                self.assertEqual(editor.variables['mode'].get(), '连号券' if kind == 'coupon' else '连号码')
                self.assertTrue(editor.field_widgets['seed'][1].grid_info())
                self.assertFalse(editor.field_widgets['prefix'][1].grid_info())
                editor.variables['seed'].set('00001')
                editor.variables['mode'].set('随机券' if kind == 'coupon' else '随机码')
                editor.field_widgets['mode'][1].event_generate('<<ComboboxSelected>>')
                self.drain(lambda: True)
                self.assertFalse(editor.field_widgets['seed'][1].grid_info())
                self.assertTrue(editor.field_widgets['prefix'][1].grid_info())
                self.assertEqual(editor.variables['seed'].get(), '')
                editor.variables['prefix'].set('AB')
                editor.variables['mode'].set('连号+两位随机数' if kind == 'coupon' else '连号码')
                editor.change_code_type()
                self.assertEqual(editor.variables['prefix'].get(), '')
                self.assertTrue(editor.field_widgets['seed'][1].grid_info())
                self.assertEqual(len(editor.options['mode']), 3 if kind == 'coupon' else 2)
                editor.cancel()

    def test_prepaid_tabs_summary_and_activation_visibility(self):
        c, editor = self.open_editor('prepaid', 'btnCreateCard')
        work, done, bad = self.pending.pop(); done(work()); self.drain(lambda: not editor.busy)
        self.assertEqual(editor.variables['summary3'].get(), '15')
        self.assertEqual(editor.variables['summary4'].get(), '12')
        self.assertEqual(editor.variables['summary5'].get(), '12000')
        self.assertEqual(editor.card_tabs.select(), str(editor.import_tab))
        self.assertFalse(editor.field_widgets['payment'][1].grid_info())
        editor.variables['activate'].set(True); editor.change_activation()
        self.assertTrue(editor.field_widgets['payment'][1].grid_info())
        self.assertTrue(editor.field_widgets['cashier'][1].grid_info())
        editor.card_tabs.select(editor.random_tab); self.drain(lambda: editor.primary['text'] == '制卡')
        self.assertEqual(editor.primary['text'], '制卡')
        self.assertFalse(c.writes)

    def _activity_state(self):
        _, action, _ = synthetic('gift', 'shareCouponQrCode')
        self.frame._marketing_states['gift'] = {'query': MarketingQuery(), 'result': ReportPage(('name',), [MarketingRow(('value',), actions=(action,))], 1)}
        self.app.async_runner.submit = lambda work, done, bad: self.pending.append((work, done, bad))
        return action

    def test_activity_failure_and_cancel_open_no_child_window_or_browser(self):
        action = self._activity_state()
        with patch('marketing_native_ui.NativeMarketingWindow') as window, patch('webbrowser.open') as browser, patch('tkinter.messagebox.showerror') as msg:
            self.frame._marketing_action('gift', '0', action)
            self.assertEqual(self.frame._marketing_status['gift'].get(), '正在判断后台服务是否开启')
            work, good, bad = self.pending.pop()
            bad(NativeError('后台真实MSG'))
            msg.assert_called_once(); self.assertEqual(msg.call_args.args[1], '后台真实MSG')
            window.assert_not_called(); browser.assert_not_called()
            self.frame._marketing_action('gift', '0', action)
            work, good, bad = self.pending.pop()
            self.frame._stop_marketing_pages()
            good({'url': 'https://synthetic-store.pospal.cn/m/accountv4', 'name': 'synthetic'})
            self.assertFalse(self.pending); browser.assert_not_called()

    def test_activity_opens_only_after_success_and_dispatches_off_main_thread(self):
        action = self._activity_state()
        with patch('webbrowser.open', return_value=True) as browser:
            self.frame._marketing_action('gift', '0', action)
            work, good, bad = self.pending.pop()
            url = 'https://synthetic-store.pospal.cn/m/accountv4?redirect=giftPackageDetail&uid=123'
            good({'url': url, 'name': 'synthetic'})
            browser.assert_not_called()
            dispatch, opened, failed = self.pending.pop()
            result = []
            thread = threading.Thread(target=lambda: result.append(dispatch())); thread.start(); thread.join(2)
            opened(result[0]); browser.assert_called_once_with(url, new=2)
            self.assertNotIn('gift', self.frame._marketing_workers)

    def test_privilege_delete_confirm_cancel_does_not_write(self):
        c, editor = self.open_editor('privilege', 'btnDeleteRule')
        work, good, bad = self.pending.pop(); good(work()); self.drain(lambda: not editor.busy)
        self.assertEqual(editor.primary['text'], '确认删除')
        with patch('marketing_native_ui.messagebox.askyesno', return_value=False): editor.delete()
        self.assertFalse(c.writes); self.assertFalse(self.pending)
        with patch('marketing_native_ui.messagebox.askyesno', return_value=True): editor.delete()
        work, good, bad, progress = self.pending.pop(); good(work(progress))
        self.assertFalse(editor.alive); self.assertEqual(len(c.writes), 1)


    def test_privilege_absent_optional_fields_do_not_cause_phantom_writes(self):
        c, editor = self.open_editor('privilege')
        work, good, bad = self.pending.pop(); good(work()); self.drain(lambda: not editor.busy)
        self.assertIn('FirstSpecialOffer', editor.variables)
        self.assertIn('BuyLimitAvailableNum', editor.variables)
        with patch('marketing_native_ui.messagebox.askyesno') as confirmation:
            editor.save()
        confirmation.assert_not_called()
        self.assertFalse(c.writes)
        self.assertIn('无差异', editor.status.get())

    def test_slow_import_file_io_is_off_main_thread_and_stop_blocks_upload(self):
        c, editor = self.open_editor('prepaid', 'btnCreateCard')
        work, good, bad = self.pending.pop(); good(work()); self.drain(lambda: not editor.busy)
        self.app.async_runner.submit_progress = self.real_submit
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        threads, beats = [], []
        original_open = Path.open
        timer = None
        def beat():
            nonlocal timer
            beats.append(time.monotonic()); timer = self.app.after(10, beat)
        class SlowStream:
            def __init__(self, stream): self.stream = stream
            def __enter__(self): return self
            def __exit__(self, *args): self.stream.close()
            def read(self, size):
                threads.append(threading.get_ident()); entered.set()
                release.wait(3)
                try: return self.stream.read(size)
                finally: finished.set()
        with tempfile.TemporaryDirectory() as directory:
            filename = Path(directory) / 'synthetic.xls'; filename.write_bytes(b'synthetic')
            def slow_open(path, *args, **kwargs):
                stream = original_open(path, *args, **kwargs)
                return SlowStream(stream) if path == filename else stream
            editor.variables['import_file'].set(str(filename))
            self.frame._marketing_workers['prepaid'] = editor
            beat()
            try:
                with patch.object(Path, 'open', slow_open), patch('marketing_native_ui.messagebox.askyesno', return_value=True), patch('marketing_native_ui.messagebox.showerror') as errors:
                    editor.import_cards()
                    self.drain(entered.is_set)
                    self.assertTrue(editor.busy)
                    self.drain(lambda: len(beats) >= 10)
                    editor.import_cards()  # Repeat click cannot queue another worker.
                    self.frame._stop_marketing_pages()
                    self.assertFalse(editor.alive)
                    release.set(); self.drain(finished.is_set)
                    self.drain(lambda: not self.app.async_runner._task_events and self.app.async_runner._q.empty())
                    self.assertFalse(c.writes)
                    errors.assert_not_called()
            finally:
                release.set()
                if timer is not None: self.app.after_cancel(timer)
        self.assertNotIn(threading.get_ident(), threads)
        gap = max(b-a for a,b in zip(beats, beats[1:]))
        print('Native import slow file IO/stop maximum heartbeat gap ms:', round(gap*1000))
        self.assertLess(gap, .16)

    def test_numeric_table_fast_path_preserves_exact_text_without_tcl_measurement(self):
        from report_table_ui import ReportTable
        table = ReportTable(self.app)
        try:
            for value in ('0000123456789', '0.00', '9.500', '-123.45', '2026-12-12 23:59:59', ''):
                width = max(1, len(value)) * table._numeric_width
                with patch.object(table._font, 'measure', side_effect=AssertionError('numeric fast path must not call Tcl')):
                    self.assertEqual(table._wrap(value, width), (value,))
            self.assertGreater(len(table._wrap('0000123456789', 10)), 1)
            self.assertEqual(table._wrap('0.00\n9.500', 200), ('0.00', '9.500'))
        finally:
            table.destroy()

    def test_template_download_returns_upload_button_to_enabled(self):
        c, editor = self.open_editor('prepaid', 'btnCreateCard')
        work, good, bad = self.pending.pop(); good(work()); self.drain(lambda: not editor.busy)
        with patch('marketing_native_ui.filedialog.asksaveasfilename', return_value='synthetic.xls'), patch.object(editor.service, 'download_card_template') as download:
            editor.download_template()
            work, good, bad = self.pending.pop(); good(work())
            download.assert_called_once_with('synthetic.xls')
            self.assertEqual(str(editor.primary['state']), 'normal')

    def test_slow_activity_precheck_is_responsive_and_stop_discards_success(self):
        real_submit = self.app.async_runner.submit
        action = self._activity_state()
        self.app.async_runner.submit = real_submit
        entered, release = threading.Event(), threading.Event()
        beats, threads = [], []
        timer = None
        def beat():
            nonlocal timer
            beats.append(time.monotonic()); timer = self.app.after(10, beat)
        def slow(service):
            threads.append(threading.get_ident()); entered.set(); release.wait(3)
            return {'url': 'https://synthetic-store.pospal.cn/m/accountv4', 'name': 'synthetic'}
        beat()
        try:
            with patch('marketing_native.NativeMarketingService.activity', slow), patch('webbrowser.open') as browser, patch('tkinter.messagebox.showerror') as errors:
                self.frame._marketing_action('gift', '0', action)
                self.drain(entered.is_set)
                self.drain(lambda: len(beats) >= 10)
                self.assertEqual(self.frame._marketing_status['gift'].get(), '正在判断后台服务是否开启')
                self.frame._stop_marketing_pages()
                release.set(); self.drain(lambda: not self.app.async_runner._task_events and self.app.async_runner._q.empty())
                browser.assert_not_called(); errors.assert_not_called()
        finally:
            release.set()
            if timer is not None: self.app.after_cancel(timer)
        self.assertNotIn(threading.get_ident(), threads)
        gap = max(b-a for a,b in zip(beats, beats[1:]))
        print('Activity precheck slow IO/stop maximum heartbeat gap ms:', round(gap*1000))
        self.assertLess(gap, .16)


class PassMenuIntegration(unittest.TestCase):
    """Real isolated Tk menu -> dispatcher -> native editor -> synthetic HTTP detail."""
    setUp = native.MarketingNativeUITests.setUp
    from test_marketing_queries import MarketingNativeTests as _base
    drain = _base.drain

    def tearDown(self):
        if getattr(self, 'editor', None):
            self.editor.cancel()
            self.editor = None
        native.MarketingNativeUITests.tearDown(self)

    def test_context_menu_opens_native_pass_detail_end_to_end(self):
        import test_pass_editor as passes
        from test_marketing_queries import MarketingNativeTests
        self.client = passes.client_for()
        self.app.get_client = lambda: self.client
        self.frame._query_marketing('pass')
        MarketingNativeTests.complete_pending(self)
        table = self.frame._marketing_widgets['pass']['tree']
        with patch.object(table, 'identify_row', return_value='0'), patch('tkinter.Menu.tk_popup'):
            table._menu(SimpleNamespace(y=10, x_root=10, y_root=10))
        self.app.after(1, lambda: table._context_menu.invoke(0))
        self.drain(lambda: 'pass' in self.frame._marketing_workers)
        self.editor = self.frame._marketing_workers['pass']
        MarketingNativeTests.complete_pending(self)
        self.drain(lambda: not self.editor.busy)
        self.assertEqual(self.editor.basic_vars['次卡名称'].get(), passes.DETAIL['description'])
        self.assertEqual(self.editor.basic_vars['次卡类型'].get(), '商品次卡')
        self.assertEqual(self.editor.notes.get('1.0', 'end-1c'), passes.DETAIL['instructions'])
        self.assertFalse(self.client.saves)
        self.editor.close()
        self.editor = None


if __name__ == '__main__':
    unittest.main()
