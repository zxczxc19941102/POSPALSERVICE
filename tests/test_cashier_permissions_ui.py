"""Withdrawn Tk verification: no browser/desktop windows and no server writes."""
from __future__ import annotations
from copy import deepcopy
import ctypes
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

import main
from cashier_permissions import PermissionError
from cashier_permissions_ui import PermissionWindow, CashierPermissionsMixin
from test_cashier_permissions import document, service


class QueueRunner:
    """Keep callbacks for deterministic main-thread delivery."""
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def submit_progress(self, target, success, error, progress=None) -> None:
        self.calls.append((target, success, error, progress))

    def submit(self, target, success, error) -> None:
        self.calls.append((target, success, error))


class Host(CashierPermissionsMixin, ttk.Frame):
    def __init__(self, root: tk.Tk) -> None:
        super().__init__(root)
        self._logged_in = True
        self.account = 'synthetic-account'
        self.runner = QueueRunner()
        self.app = SimpleNamespace(async_runner=self.runner, get_client=lambda: Mock(), winfo_ismapped=lambda: False)
        self.messages: list[tuple] = []
        self._permission_editor = None
        self._management_widgets = {'cashiers': {'tree': ttk.Treeview(self)}}
        self._management_rows = {'cashiers': []}

    def _account_key(self) -> str:
        return self.account

    def _set_status(self, text: str, error: bool = False) -> None:
        self.messages.append((text, error))

    def _place_child_window(self, window, width: int, height: int) -> None:
        window.geometry(f'{width}x{height}+200+120')
        window.withdraw()


class CashierWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        if hasattr(ctypes, 'windll'):
            ctypes.windll.imm32.ImmDisableIME(0)
        self.root = tk.Tk()
        self.root.withdraw()
        self.callback_errors = []
        self.root.report_callback_exception = lambda *error: self.callback_errors.append(error)
        self.host = Host(self.root)
        self.service = service()
        self.editor = PermissionWindow(self.host, {'number':'0001','name':'测试','_cashier_id':'12','_user_id':'34'}, self.service)
        self.host._permission_editor = self.editor
        self.editor._loaded(self.editor.token, self.service.document)
        self.root.update()

    def tearDown(self) -> None:
        self.editor.close(force=True)
        self.root.destroy()
        self.assertEqual(self.callback_errors, [], "Tk callback raised an exception")

    def widgets(self, parent, cls):
        found = []
        for child in parent.winfo_children():
            if isinstance(child, cls):
                found.append(child)
            found.extend(self.widgets(child, cls))
        return found

    def checkbox(self, text):
        return next(cb for cb in self.widgets(self.editor.body, ttk.Checkbutton) if str(cb.cget('text')) == text)

    def test_toolbar_has_global_and_category_controls_and_window_stays_hidden(self):
        self.assertFalse(self.editor.window.winfo_ismapped())
        for button in (self.editor.all_btn, self.editor.none_btn, self.editor.global_all_btn, self.editor.global_none_btn):
            self.assertEqual(str(button.cget('state')), 'normal')
        self.assertEqual(set(self.editor.navigation.get_children()), set(self.editor.doc.categories))

    def test_checkbox_invocation_applies_exclusion_and_dependency(self):
        self.checkbox('盲交').invoke()
        self.assertTrue(self.editor.doc.checked('auth_inputAmount'))
        self.assertFalse(self.editor.doc.checked('auth_showHandoverDetail'))
        self.editor._filter()
        self.checkbox('删除商品').invoke()
        self.assertTrue(self.editor.doc.checked('auth_editProductAuth'))
        self.assertTrue(self.editor.vars[self.editor.doc.by_id('auth_editProductAuth').key].get())

    def test_category_all_and_reset_do_not_mutate_backend_baseline(self):
        before = self.editor.doc.snapshot()
        self.editor.all_btn.invoke()
        self.assertTrue(self.editor.doc.checked('omitted'))
        self.assertFalse(self.editor.doc.checked('auth_inputAmount') and self.editor.doc.checked('auth_showHandoverDetail'))
        self.editor.reset_btn.invoke()
        self.assertEqual(before, self.editor.doc.snapshot())
        self.assertEqual(before, self.service.document.snapshot())

    def test_global_all_covers_all_categories_except_explicit_exclusions(self):
        self.editor.global_all_btn.invoke()
        for o in self.editor.doc.options:
            if o.disabled or o.dom_id in ('auth_inputAmount','auth_viewProductAuth'):
                continue
            self.assertTrue(self.editor.doc.selected[o.key], o.label)
        self.assertIn('/', str(self.editor.navigation.set('client','count')))

    def test_search_and_subcategory_change_are_local(self):
        calls = len(self.host.runner.calls)
        self.editor.search.set('盲交')
        self.editor._filter()
        self.assertEqual(len(self.widgets(self.editor.body, ttk.Checkbutton)), 1)
        self.editor.search.set('not-present')
        self.editor._filter()
        self.assertEqual(len(self.widgets(self.editor.body, ttk.Checkbutton)), 0)
        self.assertEqual(len(self.host.runner.calls), calls)

    def test_preview_requires_explicit_confirm_before_submit(self):
        self.editor.doc.set_option('client:'+next(o.ids[0] for o in self.editor.doc.options if o.dom_id=='omitted'),True)
        self.editor.preview(confirm=True)
        self.assertEqual(len(self.host.runner.calls),1)
        child=self.editor.children[-1]
        confirm=next(b for b in self.widgets(child,ttk.Button) if b.cget('text')=='确认写入后台')
        confirm.invoke()
        self.assertTrue(self.editor.saving)
        self.assertEqual(len(self.host.runner.calls),2)
        self.assertEqual(str(self.editor.save_btn.cget('state')),'disabled')
        self.editor._commit(self.editor.doc.snapshot())
        self.assertEqual(len(self.host.runner.calls),2)

    def test_account_switch_and_closed_window_ignore_stale_results(self):
        token=self.editor.token
        before=self.editor.target.get()
        self.host.account='another'
        self.editor._loaded(token,document())
        self.assertEqual(before,self.editor.target.get())
        self.assertFalse(self.editor.valid(token))
        self.editor.close(force=True)
        self.assertIsNone(self.service._raw)
        self.assertIsNone(self.host._permission_editor)
        self.editor._error(token,PermissionError('old'))

    def test_service_error_does_not_expose_unknown_exception(self):
        self.editor._error(self.editor.token,RuntimeError('secret-cookie'))
        self.assertNotIn('secret-cookie', self.editor.notice.get())
        self.service.uncertain=True
        self.editor._error(self.editor.token,PermissionError('请重新读取'))
        self.assertEqual(str(self.editor.save_btn.cget('state')),'disabled')
        self.assertEqual(str(self.editor.reload_btn.cget('state')),'normal')

    def test_old_confirmation_cannot_overwrite_newer_ui_changes(self):
        self.editor.doc.set_option(next(o.key for o in self.editor.doc.options if o.dom_id=='omitted'), True)
        self.editor.preview(confirm=True)
        child = self.editor.children[-1]
        confirm = next(b for b in self.widgets(child, ttk.Button) if b.cget('text')=='确认写入后台')
        self.editor.doc.set_option(next(o.key for o in self.editor.doc.options if o.dom_id=='auth_inputAmount'), True)
        confirm.invoke()
        self.assertEqual(len(self.host.runner.calls), 1)
        self.assertIn('重新预览', self.editor.notice.get())

    def test_new_read_invalidates_old_range_selection_window(self):
        self.editor._choose_range('AssignPaymentCodes')
        child = self.editor.children[-1]
        confirm = next(b for b in self.widgets(child, ttk.Button) if b.cget('text')=='确定')
        before = deepcopy(self.editor.doc.ranges)
        self.editor.token = object()
        confirm.invoke()
        self.assertEqual(before, self.editor.doc.ranges)

    def test_read_only_roles_disable_all_edit_controls(self):
        self.service.document.locked=True
        self.editor._loaded(self.editor.token,self.service.document)
        self.root.update()
        self.assertEqual(str(self.editor.save_btn.cget('state')),'disabled')
        for cb in self.widgets(self.editor.body,ttk.Checkbutton):
            self.assertTrue(cb.instate(['disabled']))

    def test_stopping_closes_editor_and_clears_sensitive_private_state(self):
        token=self.editor.token
        self.host._stop_cashier_permissions()
        self.assertTrue(self.editor.closed)
        self.assertFalse(self.editor.valid(token))
        self.assertIsNone(self.service.document)
        self.assertIsNone(self.service._raw)

    def test_entrypoint_requires_login_selection_and_backend_identity(self):
        self.editor.close(force=True)
        self.host._logged_in=False
        self.host._open_cashier_permissions()
        self.assertIn('请先登录',self.host.messages[-1][0])
        self.host._logged_in=True
        self.host._open_cashier_permissions()
        self.assertIn('先选择',self.host.messages[-1][0])
        tree=self.host._management_widgets['cashiers']['tree']
        tree.insert('','end',iid='0');tree.selection_set('0')
        self.host._management_rows['cashiers']=[{'number':'0001'}]
        self.host._open_cashier_permissions()
        self.assertIn('缺少后台标识',self.host.messages[-1][0])


if __name__ == '__main__':
    unittest.main()
