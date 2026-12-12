"""Synthetic operation contracts, account boundaries and background IO regression."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock, patch

import main
from marketing import MarketingPageUnavailable, PAGES
from marketing_actions import MarketingAction, MarketingRow, action_script, custom_actions, prepare_action
from marketing_query import ENDPOINTS, MarketingQuery, MarketingReader, parse_marketing_table
from marketing_table_ui import MarketingTable
import test_marketing_queries as query_tests

client_for = query_tests.client_for


HEAD = '<table><thead><tr><th>序号</th><th data="operation">操作</th><th>名称</th></tr></thead><tbody>'


def table(kind: str, control: str, label: str = '编辑', uid: str = '100', extra: str = '') -> str:
    """Generate fixtures only, without using private production business data."""
    attrs = f'data="{uid}"' if kind != 'privilege' else f'data-userid="123" data-uid="{uid}"'
    return HEAD + f'<tr {attrs}><td>1</td><td><a class="{control}" {extra}>{label}</a></td><td>测试</td></tr></tbody></table>'


class MarketingActionContracts(unittest.TestCase):
    def test_each_kind_keeps_only_its_actual_whitelisted_controls_in_server_order(self) -> None:
        cases = [('pass', 'btnEditPassProduct'), ('pass', 'btnEditPassProductCombo'),
                 ('coupon', 'btnEditPromotion'), ('coupon', 'btnProduceCode'), ('coupon', 'shareCouponQrCode'),
                 ('prepaid', 'btnCreateCard'), ('prepaid', 'btnEditRule'), ('shopping', 'btnEditRule'),
                 ('privilege', 'btnEditRule'), ('privilege', 'btnDeleteRule'),
                 ('gift', 'btnEdit'), ('gift', 'produceGiftPackageCode'), ('gift', 'shareCouponQrCode')]
        for kind, control in cases:
            with self.subTest(kind=kind, control=control):
                extra = 'data-rule-id="100" data-rule-user-id="123"' if control == 'btnEditPassProductCombo' else ''
                result = parse_marketing_table(table(kind, control, extra=extra), kind)
                self.assertEqual(result.columns, ('序号', '操作', '名称'))
                self.assertEqual([a.control for a in result.rows[0].actions], [control])
        html = table('privilege', 'btnEditRule').replace('</a>', '</a><a class="btnDeleteRule">删除</a>', 1)
        row = parse_marketing_table(html, 'privilege').rows[0]
        self.assertEqual([a.label for a in row.actions], ['编辑', '删除'])
        self.assertEqual(row.display_values[1], '编辑 / 删除')

    def test_hidden_disabled_unknown_wrong_module_and_missing_id_never_gain_buttons(self) -> None:
        for extra in ('hidden', 'style="display:none"', 'disabled', 'aria-disabled="true"', 'class="nodis"'):
            html = table('pass', 'btnEditPassProduct', extra=extra)
            if extra.startswith('class='):
                html = html.replace('class="btnEditPassProduct" class="nodis"', 'class="btnEditPassProduct nodis"')
            self.assertFalse(parse_marketing_table(html, 'pass').rows[0].actions)
        for kind, control, uid in [('shopping', 'btnDeleteRule', '100'), ('pass', 'evil', '100'),
                                   ('pass', 'btnEditPassProduct', ''), ('pass', 'btnEditPassProduct', 'x<script>')]:
            self.assertFalse(parse_marketing_table(table(kind, control, uid=uid), kind).rows[0].actions)
        html = table('pass', 'btnEditPassProduct').replace('<td><a', '<td class="nodis"><a')
        self.assertFalse(parse_marketing_table(html, 'pass').rows[0].actions)

    def test_no_list_delete_invented_for_editor_only_delete(self) -> None:
        for kind, control in [('pass', 'btnEditPassProduct'), ('prepaid', 'btnEditRule'), ('shopping', 'btnEditRule'), ('gift', 'btnEdit')]:
            row = parse_marketing_table(table(kind, control), kind).rows[0]
            self.assertEqual(len(row.actions), 1)
            self.assertEqual(row.actions[0].label, '编辑')

    def test_custom_default_child_and_64bit_identity(self) -> None:
        group = {'uid': 1760422844428560677, 'userId': 123}
        coupon = {'uid': 1796364419956395553}
        self.assertEqual(custom_actions(group, coupon, False), ())
        self.assertEqual([a.control for a in custom_actions(dict(group, uid=-1), {}, True)], [])
        actions = custom_actions(group, coupon, True)
        self.assertEqual([a.label for a in actions], ['编辑分类', '删除分类', '编辑'])
        self.assertEqual(dict(actions[0].identity)['data-groupuid'], '1760422844428560677')
        self.assertEqual(dict(actions[-1].identity)['data-couponuid'], '1796364419956395553')

    def test_preflight_revalidates_row_permissions_and_never_writes(self) -> None:
        client = client_for({'successed': True, 'view': table('shopping', 'btnEditRule')})
        reader = MarketingReader(client)
        query = MarketingQuery()
        action = reader.query('shopping', query).rows[0].actions[0]
        operation = prepare_action(reader, 'shopping', query, 1, 50, action)
        self.assertEqual(operation['store'], '123')
        self.assertEqual(set(operation['snapshots']), {ENDPOINTS['shopping']})
        self.assertEqual(operation['identity'], list(action.identity))
        self.assertNotIn('Cookie', str(operation))
        with self.assertRaisesRegex(MarketingPageUnavailable, '已变化'):
            prepare_action(reader, 'shopping', query, 1, 50, replace(action, identity=(('data', '101'),)))
        with self.assertRaises(MarketingPageUnavailable):
            prepare_action(reader, 'shopping', query, 1, 50, replace(action, control='btnDeleteRule'))
        self.assertFalse(any('Save' in c.args[1] or 'Delete' in c.args[1] for c in client._request.call_args_list))

    def test_script_rejects_injection_and_never_clicks_save_or_confirm(self) -> None:
        with self.assertRaises(ValueError):
            action_script({'kind': 'shopping', 'control': 'btnEditRule', 'identity': [('data', '1\";evil()')]})
        with self.assertRaises(ValueError):
            action_script({'kind': 'shopping', 'control': 'btnDeleteRule', 'identity': [('data', '1')]})
        script = action_script({'kind': 'shopping', 'control': 'btnEditRule', 'identity': [('data', '1')]})
        self.assertIn('MutationObserver', script)
        self.assertIn('sessionStorage', script)
        self.assertNotIn('setInterval', script)
        self.assertNotIn('btnSave', script)
        self.assertNotIn('confirm(', script)


# Reuse its isolated Tk setup without inheriting/re-running every old test.
class MarketingActionUI(unittest.TestCase):
    setUp = query_tests.MarketingNativeTests.setUp
    drain = query_tests.MarketingNativeTests.drain
    complete_pending = query_tests.MarketingNativeTests.complete_pending

    def load(self, kind='shopping', control='btnEditRule') -> MarketingAction:
        extra = 'data-rule-id="100" data-rule-user-id="123"' if control == 'btnEditPassProductCombo' else ''
        self.client = client_for({'successed': True, 'view': table(kind, control, extra=extra)})
        self.client.UA = 'synthetic-agent'
        self.app.get_client = lambda: self.client
        self.frame._query_marketing(kind)
        self.complete_pending()
        return self.frame._marketing_states[kind]['result'].rows[0].actions[0]

    # Gift editing is now native; keep fallback WebView contracts covered with
    # the existing combo-pass route, and test gift natively in test_marketing_revision.
    def test_open_close_refresh_only_same_module_and_keep_original_query(self) -> None:
        action = self.load('pass', 'btnEditPassProductCombo')
        browser = Mock()
        with patch('marketing_ui.MobileVerification', return_value=browser), patch('marketing_ui.session_cookies', return_value=[]):
            self.frame._marketing_action('pass', '0', action)
            self.frame._marketing_action('pass', '0', action)
            self.assertEqual(len(self.pending), 1)
            self.complete_pending()
            self.assertEqual(len(self.pending), 1)  # scoped readback queued after close
            context = browser.run.call_args.args[0]
            self.assertEqual(context['path'], PAGES['pass'][1])
            self.assertEqual(context['origin'], self.client.account_origin)
            self.assertIn('pass', self.frame._marketing_tokens)
            self.assertNotIn('shopping', self.frame._marketing_tokens)
            self.complete_pending()
        self.assertFalse(self.frame._marketing_workers)

    def test_stop_and_account_change_discard_late_editor_completion(self) -> None:
        action = self.load('pass', 'btnEditPassProductCombo')
        with patch('marketing_ui.MobileVerification') as cls:
            self.frame._marketing_action('pass', '0', action)
            work, good, bad, notify = self.pending.pop()
            self.frame._stop_marketing_pages()
            cls.return_value.cancel.assert_called_once()
            good('late')
            bad(RuntimeError('late'))
            notify('late')
            self.assertFalse(self.pending)
            self.assertEqual(self.frame._marketing_status['pass'].get(), '后台操作已停止')

    def test_slow_preflight_and_child_wait_keep_tk_responsive(self) -> None:
        action = self.load('pass', 'btnEditPassProductCombo')
        self.app.async_runner.submit_progress = self.real_submit
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        thread_ids = []
        def slow(*args):
            thread_ids.append(threading.get_ident()); entered.set()
            release.wait(2)
            return {'kind': 'pass'}
        browser = Mock()
        browser.run.side_effect = lambda _c: finished.set()
        beat = threading.Event()
        self.app.after(20, beat.set)
        with patch('marketing_ui.prepare_action', side_effect=slow), patch('marketing_ui.MobileVerification', return_value=browser), patch('marketing_ui.session_cookies', return_value=[]):
            try:
                start = time.perf_counter()
                self.frame._marketing_action('pass', '0', action)
                self.assertLess(time.perf_counter() - start, .12)
                self.assertTrue(entered.wait(1))
                self.drain(beat.is_set, timeout=.15)
                start = time.perf_counter()
                self.frame._stop_marketing_pages()
                self.assertLess(time.perf_counter() - start, .12)
                release.set()
                self.drain(finished.is_set)
                self.assertNotIn(threading.get_ident(), thread_ids)
            finally:
                release.set()

    def test_links_hit_exact_record_with_scroll_and_remain_virtualized(self) -> None:
        import tkinter as tk
        action = self.load()
        root = tk.Toplevel(self.app)
        self.addCleanup(root.destroy)
        hits = []
        tree = MarketingTable(root, command=lambda *args: hits.append(args))
        tree.pack(fill='both', expand=True)
        root.geometry('500x200')
        tree.configure(columns=('a', 'op'))
        tree.heading('a', text='名称'); tree.column('a', width=120)
        tree.heading('op', text='操作'); tree.column('op', width=200)
        tree.prepare_columns()
        for i in range(1200):
            tree.insert('', 'end', iid=str(i), values=(str(i), '编辑'))
            tree.set_actions(str(i), (replace(action, identity=(('data', str(i)),)),))
        self.app.update()
        left, top, right, bottom, iid, expected = tree._hits[0]
        event = SimpleNamespace(x=(left+right)/2-tree.canvasx(0), y=(top+bottom)/2-tree.canvasy(0))
        tree._click(event)
        self.assertEqual(hits[-1], (iid, expected))
        tree.yview_moveto(.7); self.app.update()
        self.assertLess(tree._rendered_rows, 50)
        self.assertTrue(tree._hits, {'height': tree.winfo_height(), 'view': tree.yview(),
                                   'offsets': (tree._offsets[0], tree._offsets[-1]),
                                   'rendered': tree._rendered_rows, 'paint_job': tree._paint_job,
                                   'top': tree.canvasy(0), 'header': tree._header_height})
        left, top, right, bottom, iid, expected = tree._hits[-1]
        event = SimpleNamespace(x=(left+right)/2-tree.canvasx(0), y=(top+bottom)/2-tree.canvasy(0))
        tree._click(event)
        self.assertEqual(hits[-1], (iid, expected))
        tree.delete(*tree.get_children())
        tree._click(event)
        self.assertEqual(len(hits), 2)


if __name__ == '__main__':
    unittest.main()
