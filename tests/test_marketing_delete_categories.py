"""Synthetic category rights, single-record deletion, and no-browser routes."""
from __future__ import annotations

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from marketing_actions import MarketingAction, custom_actions
from marketing_native import NativeError, NativeMarketingService
from marketing_query import MarketingQuery
import test_marketing_queries as queries
import test_marketing_native as native


class CategoryDeleteContracts(unittest.TestCase):
    def service(self, control='updateGroup', *, parent=True, uid='100'):
        group = {'TxtUid': uid, 'userId': '123', 'name': '测试分类', 'PromotionCouponList': []}
        client = queries.client_for()
        action = MarketingAction(control, '删除分类' if control == 'deleteGroup' else '编辑分类', (('data-groupuid', uid), ('data-groupuserid', '123')))
        writes = []
        def request(method, url, **kwargs):
            if method == 'GET': content = queries.PAGE
            elif url.endswith('/Promotion/LoadCustomCodeCategoryList'):
                content = json.dumps({'successed': True, 'categoryGroupList': [group]})
            else:
                writes.append((url.split('.pospal.cn')[-1], deepcopy(kwargs['data'])))
                if url.endswith('/SaveCustomCodeCategory'): group['name'] = kwargs['data']['name']
                content = '{"successed":true}'
            return SimpleNamespace(status_code=200, url=url, content=content.encode('utf8'))
        client._request.side_effect = request
        service = NativeMarketingService(client, 'custom_code', MarketingQuery(), action)
        def permission(reader, *_args):
            if action not in custom_actions(group, {}, parent): raise NativeError('无操作权限')
            reader.context_html['custom_code'] = queries.PAGE
            reader.contexts['custom_code'] = SimpleNamespace(current_store='123')
        self.permission = patch('marketing_native.prepare_action', side_effect=permission)
        self.permission.start(); self.addCleanup(self.permission.stop)
        return service, writes, group

    def test_category_editor_save_readback_and_delete_exact_group_only(self):
        service, writes, group = self.service()
        draft = service.load_edit()
        self.assertEqual([f.key for f in draft.fields], ['name'])
        self.assertFalse(service.save_edit(draft, {}))
        self.assertTrue(service.save_edit(draft, {'name': '新分类'}))
        draft = service.load_edit(); service.delete_edit(draft)
        self.assertEqual(writes, [('/Promotion/SaveCustomCodeCategory', {'uid':'100','name':'新分类'}),
                                  ('/Promotion/DeleteCustomCodeCategory', {'uid':'100'})])

    def test_default_child_and_coupon_edit_have_no_category_delete(self):
        for control, parent, uid in [('deleteGroup',True,'-1'), ('deleteGroup',False,'100'), ('is-edit2',True,'100')]:
            with self.subTest(control=control,parent=parent,uid=uid):
                service, writes, _ = self.service(control,parent=parent,uid=uid)
                with self.assertRaises(NativeError): service.load_edit()
                self.assertFalse(writes)

    def test_category_changed_cannot_delete(self):
        service, writes, group = self.service('deleteGroup')
        draft = service.load_edit(); group['name'] = '他人修改'
        with self.assertRaisesRegex(NativeError, '已变化'): service.delete_edit(draft)
        self.assertFalse(writes)


class CategoryDeleteUI(unittest.TestCase):
    setUp = queries.MarketingNativeTests.setUp
    tearDown = native.MarketingNativeUITests.tearDown

    drain = native.MarketingNativeUITests.drain

    def test_native_category_editor_shows_backend_name_and_delete_cancel_stays_local(self):
        from marketing_native_ui import NativeMarketingWindow
        fixture = CategoryDeleteContracts()
        try:
            service, writes, group = fixture.service()
            self.editor = NativeMarketingWindow(self.frame, service.client, 'custom_code', MarketingQuery(),
                service.action, 1, 50, lambda: True, lambda _: None)
            self.app.async_runner.submit = lambda *args: self.pending.append(args)
            self.editor.load()
            work, good, _ = self.pending.pop(); good(work()); self.drain(lambda: not self.editor.busy)
            self.assertEqual(self.editor.variables['name'].get(), group['name'])
            self.assertEqual(str(self.editor.delete_button['state']), 'normal')
            with patch('marketing_native_ui.messagebox.askyesno', return_value=False): self.editor.delete()
            self.assertFalse(writes)
            self.assertFalse(self.pending)
        finally:
            fixture.doCleanups()

    def test_category_edit_is_native_and_delete_is_confirmation_only(self):
        from marketing_actions import MarketingRow
        from reports import ReportPage
        for control in ['updateGroup','deleteGroup']:
            action = MarketingAction(control, '操作', (('data-groupuid','100'),('data-groupuserid','123')))
            result = ReportPage(('分类',), [MarketingRow(('分类 A',),actions=(action,))],1)
            self.frame._marketing_states['custom_code'] = {'query':MarketingQuery(),'result':result}
            with patch('marketing_native_ui.NativeMarketingWindow') as editor, \
                 patch('mobile_verification.MobileVerification') as browser, \
                 patch('tkinter.messagebox.askyesno',return_value=False) as confirm:
                self.frame._marketing_action('custom_code','0',action)
                browser.assert_not_called()
                if control == 'updateGroup':
                    editor.assert_called_once(); editor.return_value.load.assert_called_once()
                    editor.call_args.args[-1](False)
                else:
                    editor.assert_not_called(); confirm.assert_called_once()
                self.assertFalse(self.pending)


if __name__ == '__main__': unittest.main()
