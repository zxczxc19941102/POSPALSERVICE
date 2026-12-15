"""Synthetic contract, native-window and slow-I/O tests; never write real account data."""
from __future__ import annotations

from copy import deepcopy
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marketing_actions import MarketingAction
from marketing_query import ENDPOINTS, MarketingQuery
from pass_editor import (DETAIL_PATH, SAVE_PATH, STORES_PATH, PassDraft, PassEditError,
                         PassSaveUncertain, PassEditorService, build_payload)
import test_marketing_queries as existing

PAGE = existing.PAGE + '''<script>var isOpenNewCommissionRule = 'True';
var isOpenPassProductPromotion = 'False'; var hasDurationInMinutes = 'True';</script>'''
TABLE = '<thead><tr><th>序号</th><th>操作</th><th>名称</th></tr></thead><tbody><tr data="100"><td>1</td><td><a class="btnEditPassProduct">编辑</a></td><td>合成次卡</td></tr></tbody>'
ACTION = MarketingAction('btnEditPassProduct', '编辑', (('data', '100'),))
DETAIL = dict(id=100, uid=9000000000000000001, description='合成次卡', productName='合成商品',
    times=10, price=19.90, createUserId=123, assignUserIds=[], passProductType=0,
    timeLimitable=1, timeLimitType=0, commissionType=0, usageLimitType=0,
    showInEshop=1, showInRShop=1, selfrefundable=0, usageLimitInCreated=0,
    instructions='旧说明', imgUrl='', durationInMinutes=-1)


def client_for() -> SimpleNamespace:
    client = SimpleNamespace(account_origin='https://beta93.pospal.cn', _raise_if_cancelled=Mock(),
                             detail=deepcopy(DETAIL), saves=[], posts=[])
    def request(method, url, **kwargs):
        path = url.split('.pospal.cn')[-1]
        if method == 'GET':
            content = PAGE
        else:
            client.posts.append((path, deepcopy(kwargs.get('data'))))
            if path == ENDPOINTS['pass']:
                data = {'successed': True, 'view': TABLE}
            elif path == DETAIL_PATH:
                data = {'successed': True, 'passProduct': deepcopy(client.detail)}
            elif path == STORES_PATH:
                data = {'successed': True, 'stores': []}
            elif path == SAVE_PATH:
                payload = json.loads(kwargs['data']['passProductJson'])
                client.saves.append(payload)
                client.detail.update(payload)
                data = {'successed': True}
            elif path == '/PassProduct/CheckDelete':
                data = {'successed': True, 'msg': '后台检查通过，确认删除该次卡？'}
            elif path == '/PassProduct/Delete':
                client.saves.append({'deleted': kwargs['data']['passProductId']})
                data = {'successed': True, 'msg': '次卡已删除'}
            else:
                raise AssertionError(path)
            content = json.dumps(data, ensure_ascii=False)
        return SimpleNamespace(status_code=200, url=url, content=content.encode('utf8'))
    client._request = Mock(side_effect=request)
    return client


class PassEditorContractTests(unittest.TestCase):
    def setUp(self):
        self.client = client_for()
        self.service = PassEditorService(self.client)
        self.draft = self.service.load(MarketingQuery(), ACTION)

    def test_detail_contract_real_paths_no_uid_substitution_or_write_on_open(self):
        self.assertEqual(self.draft.detail['id'], 100)
        self.assertFalse(self.client.saves)
        self.assertNotIn('productUid', self.draft.payload())
        detail = next(data for path, data in self.client.posts if path == DETAIL_PATH)
        self.assertEqual(detail, {'passProductId': '100', 'userId': '123'})
        self.assertTrue(all(call.args[1].startswith(self.client.account_origin) for call in self.client._request.call_args_list))

    def test_delete_uses_backend_check_message_then_exact_id_and_never_replays(self):
        messages = []
        self.assertEqual(self.service.check_delete(self.draft, messages.append),
                         '后台检查通过，确认删除该次卡？')
        self.assertFalse(self.client.saves)
        self.assertEqual(self.service.delete(self.draft, messages.append), '次卡已删除')
        self.assertEqual(self.client.saves, [{'deleted': '100'}])
        self.assertIn('/PassProduct/CheckDelete', [path for path, _ in self.client.posts])
        self.assertIn('/PassProduct/Delete', [path for path, _ in self.client.posts])
        with self.assertRaises(PassSaveUncertain):
            self.service.delete(self.draft, messages.append)
        self.assertEqual(len(self.client.saves), 1)

    def test_check_delete_server_rejection_never_submits_delete(self):
        original = self.client._request.side_effect
        def request(method, url, **kwargs):
            if url.endswith('/CheckDelete'):
                return SimpleNamespace(status_code=200, url=url,
                    content=json.dumps({'successed': False, 'msg': '该次卡不允许删除'}).encode('utf8'))
            return original(method, url, **kwargs)
        self.client._request.side_effect = request
        with self.assertRaisesRegex(PassEditError, '不允许删除'):
            self.service.delete(self.draft, Mock())
        self.assertFalse(self.client.saves)
        self.assertFalse(any(path == '/PassProduct/Delete' for path, _ in self.client.posts))

    def test_no_change_no_save_and_success_reads_back(self):
        notify = Mock()
        self.assertEqual(self.service.save(self.draft, {}, notify), 'no_change')
        self.assertFalse(self.client.saves)
        self.assertEqual(self.service.save(self.draft, {'instructions': '新说明'}, notify), 'saved')
        self.assertEqual(self.client.detail['instructions'], '新说明')
        self.assertEqual(len(self.client.saves), 1)
        self.assertEqual([call.args[0].split('%')[0] for call in notify.call_args_list], ['20', '50', '80', '100'])
        with self.assertRaises(PassSaveUncertain):
            self.service.save(self.draft, {'instructions': '再提交'}, notify)
        self.assertEqual(len(self.client.saves), 1)

    def test_locked_fields_and_unlicensed_options_rejected(self):
        for change in ({'description': 'x'}, {'price': '1'}, {'times': 20}, {'productUid': '1'},
                       {'createUserId': 456}, {'commissionType': 1, 'commissionValue': '1'},
                       {'passProductPromotion': {'enable': 1}}, {'assignUserIds': [456]},
                       {'instructions': 'x' * 201}):
            with self.subTest(change=change), self.assertRaises(PassEditError):
                build_payload(self.draft, change)
        self.assertFalse(self.client.saves)

    def test_limits_dates_refund_and_commission_modes(self):
        for changes in ({'timeLimitType': 1, 'durationInDays': '0'},
                        {'timeLimitType': 1, 'durationInDays': '3601'},
                        {'timeLimitType': 2, 'limitBeginDateTime': '2026-12-31', 'limitEndDateTime': '2026-01-01'},
                        {'usageLimitType': 1, 'usageLimitTimes': ''}):
            with self.subTest(changes=changes), self.assertRaises(PassEditError):
                build_payload(self.draft, changes)
        p = build_payload(self.draft, {'timeLimitType': 2, 'limitBeginDateTime': '2026-01-01',
                                      'limitEndDateTime': '2026-12-31', 'selfrefundable': 1})
        self.assertEqual(p['limitEndDateTime'], '2026-12-31 23:59:59')
        self.assertEqual(p['selfrefundable'], 1)
        p = build_payload(self.draft, {'timeLimitType': 3, 'durationInMinutes': '30'})
        self.assertEqual(p['durationInMinutes'], 30)
        self.draft.legacy_commission = True
        self.assertEqual(build_payload(self.draft, {'commissionType': 4, 'commissionValue': '1.5'})['commissionType'], 4)
        self.assertEqual(build_payload(self.draft, {'selfrefundable': 1})['selfrefundable'], 0)

    def test_server_conflict_missing_permission_and_cancel_never_write(self):
        self.client.detail['instructions'] = '他人修改'
        with self.assertRaisesRegex(PassEditError, '已变化'):
            self.service.save(self.draft, {'instructions': '本地修改'}, Mock())
        self.assertFalse(self.client.saves)
        self.service.cancel()
        with self.assertRaises(PassEditError):
            self.service.save(self.draft, {'instructions': 'x'}, Mock())
        self.assertFalse(self.client.saves)

    def test_timeout_and_readback_mismatch_lock_retry(self):
        for mode in ('timeout', 'mismatch'):
            with self.subTest(mode=mode):
                client = client_for(); service = PassEditorService(client)
                draft = service.load(MarketingQuery(), ACTION)
                original = client._request.side_effect
                def request(method, url, **kwargs):
                    if url.endswith(SAVE_PATH):
                        if mode == 'timeout':
                            raise TimeoutError('private request content')
                        return SimpleNamespace(status_code=200, url=url, content=b'{"successed":true}')
                    return original(method, url, **kwargs)
                client._request.side_effect = request
                with self.assertRaises(PassSaveUncertain) as error:
                    service.save(draft, {'instructions': 'new'}, Mock())
                self.assertNotIn('private', str(error.exception))
                with self.assertRaises(PassSaveUncertain):
                    service.save(draft, {'instructions': 'new'}, Mock())


class PassEditorNativeTests(unittest.TestCase):
    setUp = existing.MarketingNativeTests.setUp
    drain = existing.MarketingNativeTests.drain
    complete_pending = existing.MarketingNativeTests.complete_pending

    def open(self):
        self.client = client_for()
        self.app.get_client = lambda: self.client
        self.frame._query_marketing('pass')
        self.complete_pending()
        action = self.frame._marketing_states['pass']['result'].rows[0].actions[0]
        with patch('mobile_verification.MobileVerification') as browser:
            self.frame._marketing_action('pass', '0', action)
            browser.assert_not_called()
        editor = self.frame._marketing_workers['pass']
        self.addCleanup(editor.cancel)
        self.assertIsNone(editor.draft)
        self.complete_pending()
        self.assertIsNotNone(editor.draft)
        return editor

    def test_native_editor_no_browser_no_change_and_save_scoped_refresh(self):
        editor = self.open()
        editor.save()
        self.complete_pending()
        self.assertIn('无差异', editor.status.get())
        self.assertFalse(self.client.saves)
        editor.notes.delete('1.0', 'end'); editor.notes.insert('1.0', '新的使用说明')
        editor.save(); self.complete_pending()
        self.assertTrue(editor.dead)
        self.assertEqual(len(self.client.saves), 1)
        self.assertEqual(len(self.pending), 1)
        self.assertIn('pass', self.frame._marketing_tokens)
        self.assertNotIn('gift', self.frame._marketing_tokens)
        self.complete_pending()

    def test_pass_editor_delete_cancel_is_safe_and_confirmed_delete_is_background(self):
        from unittest.mock import patch
        editor = self.open()
        self.assertEqual(str(editor.delete_button['state']), 'normal')
        with patch('tkinter.messagebox.askyesno', return_value=False) as confirm:
            editor.delete()
            check_work, check_done, _check_bad, check_progress = self.pending.pop()
            check_done(check_work(check_progress))
        confirm.assert_called_once()
        self.assertFalse(self.client.saves)
        self.assertFalse(any(path == '/PassProduct/Delete' for path, _ in self.client.posts))
        with patch('tkinter.messagebox.askyesno', return_value=True):
            editor.delete()
            check_work, check_done, _check_bad, check_progress = self.pending.pop()
            check_done(check_work(check_progress))
        self.assertTrue(editor.busy)
        self.assertEqual(str(editor.delete_button['state']), 'disabled')
        work, done, _bad, progress = self.pending.pop()
        result = work(progress)
        self.assertEqual(editor.progress.get(), 100)
        self.assertIn('删除', result)
        done(result)
        self.assertTrue(editor.dead)
        self.assertEqual(self.client.saves[-1], {'deleted': dict(editor.action.identity)['data']})

    def test_stop_closes_editor_and_discards_late_callbacks(self):
        editor = self.open()
        editor.load()
        work, good, bad, progress = self.pending.pop()
        self.frame._stop_marketing_pages()
        self.assertTrue(editor.dead)
        self.assertTrue(editor.service.cancelled.is_set())
        good(editor.draft); bad(RuntimeError('late')); progress('late')
        self.assertFalse(self.pending)
        self.assertFalse(self.client.saves)

    def test_basic_variables_survive_gc_and_match_selected_detail(self):
        import gc
        editor = self.open()
        gc.collect()
        self.app.update()
        values = {label: var.get() for label, var in editor.basic_vars.items()}
        self.assertEqual(values["\u6b21\u5361\u540d\u79f0"], self.client.detail['description'])
        self.assertEqual(values["\u6b21\u5361\u7c7b\u578b"], "\u5546\u54c1\u6b21\u5361")
        self.assertEqual(values["\u6d88\u8d39\u5546\u54c1"], self.client.detail['productName'])
        self.assertEqual(values["\u53ef\u7528\u6b21\u6570"], str(self.client.detail['times']))
        self.assertEqual(values["\u9500\u552e\u4ef7\u683c"], str(self.client.detail['price']))
        self.assertEqual(len(editor.basic_vars), 5)

    def test_minimum_size_keeps_footer_and_scrollable_form_within_window(self):
        editor = self.open()
        editor.window.geometry('640x500')
        self.app.update_idletasks()
        self.app.update()
        width, height = editor.window.winfo_width(), editor.window.winfo_height()
        self.assertLessEqual(editor.save_button.winfo_rootx() + editor.save_button.winfo_width(),
                             editor.window.winfo_rootx() + width)
        self.assertLessEqual(editor.save_button.winfo_rooty() + editor.save_button.winfo_height(),
                             editor.window.winfo_rooty() + height)
        self.assertGreater(editor.canvas.winfo_height(), 100)
        self.assertGreater(editor.canvas.bbox('all')[3], editor.canvas.winfo_height())
        for key, widget in editor.inputs.items():
            if widget.winfo_class() in ('TEntry', 'TCombobox'):
                self.assertGreater(widget.winfo_width(), 40, key)

    def test_failed_save_keeps_local_edits_and_uncertain_save_disables_retry(self):
        editor = self.open()
        editor.notes.delete('1.0', 'end'); editor.notes.insert('1.0', 'keep unsaved edits')
        editor.save()
        _work, _good, bad, _progress = self.pending.pop()
        bad(PassEditError('server changed'))
        self.assertEqual(editor.notes.get('1.0', 'end-1c'), 'keep unsaved edits')
        self.assertEqual(str(editor.save_button['state']), 'normal')
        editor.save()
        _work, _good, bad, _progress = self.pending.pop()
        editor.service.uncertain = True
        bad(PassSaveUncertain('uncertain'))
        self.assertEqual(str(editor.save_button['state']), 'disabled')
        self.assertEqual(str(editor.reload_button['state']), 'normal')
        self.assertEqual(editor.notes.get('1.0', 'end-1c'), 'keep unsaved edits')

    def test_slow_load_save_do_not_block_ui_heartbeat(self):
        editor = self.open()
        self.app.async_runner.submit_progress = self.real_submit
        original = self.client._request.side_effect
        ids = []
        def slow(*args, **kwargs):
            ids.append(threading.get_ident()); time.sleep(.07)
            return original(*args, **kwargs)
        self.client._request.side_effect = slow
        beats = []
        stopped = False
        heartbeat_job = None
        def beat():
            nonlocal heartbeat_job
            if not stopped:
                beats.append(time.monotonic()); heartbeat_job = self.app.after(10, beat)
        beat()
        try:
            editor.load()
            self.drain(lambda: not editor.busy)
            editor.notes.delete('1.0', 'end'); editor.notes.insert('1.0', '慢IO保存')
            editor.save()
            self.drain(lambda: editor.dead and not self.frame._marketing_tokens)
        finally:
            stopped = True
            if heartbeat_job is not None:
                self.app.after_cancel(heartbeat_job)
        self.assertGreater(len(beats), 30)
        self.assertLess(max(b-a for a, b in zip(beats, beats[1:])), .16)
        self.assertNotIn(threading.get_ident(), ids)
        self.assertEqual(len(self.client.saves), 1)
        print('Native pass editor slow IO maximum heartbeat gap ms:', round(max(b-a for a,b in zip(beats,beats[1:]))*1000))


if __name__ == '__main__':
    unittest.main()
