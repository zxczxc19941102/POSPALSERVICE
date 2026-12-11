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

    def test_navigation_fits_three_digit_counts_without_changing_selection(self):
        from dataclasses import replace
        from tkinter import font as tkfont

        seed = self.editor.doc.options[0]
        for category, selected, total in (("client", 138, 140), ("cloud", 273, 300)):
            self.editor.doc.options = [o for o in self.editor.doc.options if o.category != category]
            self.editor.doc.categories[category] = "收银端" if category == "client" else "云端权限"
            if not self.editor.navigation.exists(category):
                self.editor.navigation.insert("", "end", iid=category, text=self.editor.doc.categories[category])
            for index in range(total):
                option = replace(seed, key=f"layout:{category}:{index}", category=category)
                self.editor.doc.options.append(option)
                self.editor.doc.selected[option.key] = index < selected
        before = self.editor.doc.snapshot()
        self.editor._summary()
        font = tkfont.Font(root=self.root, font=ttk.Style(self.root).lookup("Treeview", "font") or "TkDefaultFont")
        for category, text in (("client", "138/140"), ("cloud", "273/300")):
            self.assertEqual(self.editor.navigation.set(category, "count"), text)
            self.assertGreaterEqual(self.editor.navigation.column("count", "width"), font.measure(text) + 24)
        self.assertEqual(self.editor.doc.snapshot(), before)

    def test_navigation_resizes_for_larger_fonts_long_labels_and_window_resize(self):
        from tkinter import font as tkfont

        style = ttk.Style(self.root)
        style.configure("PermissionLayoutTest.Treeview", font=("Segoe UI", 18))
        self.editor.navigation.configure(style="PermissionLayoutTest.Treeview")
        item = self.editor.navigation.get_children()[0]
        label = "较长的权限分类名称"
        self.editor.navigation.item(item, text=label)
        self.editor.navigation.set(item, "count", "9999/10000")
        self.editor.navigation.selection_set(item)
        self.editor._fit_navigation_columns()
        self.editor.window.geometry("780x560")
        self.editor.window.deiconify()
        self.root.update()
        font = tkfont.Font(root=self.root, font=("Segoe UI", 18))
        self.assertGreaterEqual(self.editor.navigation.column("count", "width"), font.measure("9999/10000") + 24)
        self.assertGreaterEqual(self.editor.navigation.column("#0", "width"), font.measure(label) + 32)
        self.assertGreaterEqual(self.editor.navigation.winfo_width(),
                                self.editor.navigation.column("count", "width") + self.editor.navigation.column("#0", "width"))
        self.assertEqual(self.editor.navigation.selection(), (item,))
        self.editor.window.withdraw()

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


    def test_no_difference_save_uses_label_without_dialog_or_worker(self):
        before = len(self.host.runner.calls)
        with patch('cashier_permissions_ui.tk.Toplevel') as window:
            self.editor.save_btn.invoke()
        window.assert_not_called()
        self.assertEqual(self.editor.notice.get(), '权限与上一次无差异')
        self.assertEqual(len(self.host.runner.calls), before)
        self.assertFalse(self.editor.saving)

    def test_selection_cancel_and_all_never_recreate_visible_widgets(self):
        before = [str(w) for w in self.widgets(self.editor.body, ttk.Checkbutton)]
        position = self.editor.canvas.yview()
        cash = self.checkbox('允许收银')
        cash.invoke(); cash.invoke()
        self.editor.global_all_btn.invoke()
        self.editor.global_none_btn.invoke()
        self.root.after(220, self.root.quit); self.root.mainloop()
        self.assertEqual(before, [str(w) for w in self.widgets(self.editor.body, ttk.Checkbutton)])
        self.assertEqual(position, self.editor.canvas.yview())
        self.assertIsNone(self.editor._filter_job)

    def test_direct_save_stages_and_success_do_not_rebuild_controls(self):
        self.checkbox('允许收银').invoke()
        before = [str(w) for w in self.widgets(self.editor.body, ttk.Checkbutton)]
        with patch('cashier_permissions_ui.tk.Toplevel') as window:
            self.editor.save_btn.invoke()
        window.assert_not_called()
        self.assertTrue(self.editor.saving)
        self.assertEqual(self.editor.save_progress.get(), 0)
        self.assertEqual(len(self.host.runner.calls), 2)
        target, success, error, progress = self.host.runner.calls[-1]
        progress((15, '核对')); self.assertEqual(self.editor.save_progress.get(), 15)
        progress((75, '回读')); self.assertEqual(self.editor.save_progress.get(), 75)
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.service.document = deepcopy(self.editor.doc)
        self.service.document._initial = self.service.document.snapshot()
        success('已重新读取并核对')
        self.assertEqual(self.editor.save_progress.get(), 100)
        self.assertEqual(self.editor.doc.changes(), [])
        self.assertEqual(before, [str(w) for w in self.widgets(self.editor.body, ttk.Checkbutton)])
        self.assertFalse(self.checkbox('允许收银').instate(['disabled']))
        progress((50, '旧进度')); self.assertEqual(self.editor.save_progress.get(), 100)
        self.editor.save_btn.invoke()
        self.assertEqual(self.editor.notice.get(), '权限与上一次无差异')
        self.assertEqual(len(self.host.runner.calls), 2)

    def test_failed_save_keeps_last_progress_and_label_no_false_success(self):
        self.checkbox('允许收银').invoke(); self.editor.save_btn.invoke()
        target, success, error, progress = self.host.runner.calls[-1]
        progress((75, '回读')); self.service.uncertain = True
        error(PermissionError('保存未能核对，请重新读取'))
        self.assertFalse(self.editor.saving)
        self.assertEqual(self.editor.save_progress.get(), 75)
        self.assertIn('未完成', self.editor.progress_text.get())
        self.assertEqual(str(self.editor.save_btn.cget('state')), 'disabled')
        progress((100, '旧进度')); self.assertEqual(self.editor.save_progress.get(), 75)

    def test_stale_save_progress_is_ignored_after_account_switch(self):
        self.checkbox('允许收银').invoke(); self.editor.save_btn.invoke()
        progress = self.host.runner.calls[-1][3]
        self.host.account = 'another-account'
        progress((100, '旧结果'))
        self.assertEqual(self.editor.save_progress.get(), 0)

    def test_unavailable_range_has_disabled_control_and_never_opens_editor(self):
        self.editor.doc.unavailable_ranges.add('AssignPaymentCodes')
        self.editor._render(); self.root.update()
        buttons = [b for b in self.widgets(self.editor.body, ttk.Button)
                   if b.cget('text') == '后台未返回可核对范围']
        self.assertEqual(len(buttons), 1)
        self.assertEqual(str(buttons[0].cget('state')), 'disabled')
        before = len(self.editor.children)
        self.editor._choose_range('AssignPaymentCodes')
        self.assertEqual(len(self.editor.children), before)
        self.assertIn('暂不支持修改', self.editor.notice.get())

    def show_myshop(self):
        self.editor.category = 'myShop'
        self.editor.sub = 'all'
        self.editor._render(); self.root.update()

    def set_shop_login(self, label):
        button = next(b for b in self.widgets(self.editor.body, ttk.Radiobutton)
                      if str(b.cget('text')) == label)
        button.invoke(); self.root.update()
        return button

    def test_myshop_disable_locks_all_child_controls_in_place_and_keeps_radios_enabled(self):
        self.show_myshop()
        controls = self.widgets(self.editor.body, ttk.Checkbutton)
        groups = self.widgets(self.editor.body, ttk.Button)
        before = [str(w) for w in controls + groups]
        original = self.editor.doc.selected.copy()
        scroll = self.editor.canvas.yview()
        self.set_shop_login('不允许')
        self.assertTrue(controls)
        self.assertTrue(all(cb.instate(['disabled']) for cb in controls))
        self.assertTrue(all(b.instate(['disabled']) for b in groups))
        self.assertTrue(self.editor.all_btn.instate(['disabled']))
        self.assertTrue(self.editor.none_btn.instate(['disabled']))
        self.assertTrue(all(not b.instate(['disabled']) for b in self.widgets(self.editor.body, ttk.Radiobutton)))
        for cb in controls:
            cb.invoke()
        for button in groups:
            button.invoke()
        self.assertEqual(self.editor.doc.selected, original)
        self.assertEqual(before, [str(w) for w in self.widgets(self.editor.body, ttk.Checkbutton) + self.widgets(self.editor.body, ttk.Button)])
        self.assertEqual(scroll, self.editor.canvas.yview())
        self.assertIsNone(self.editor._filter_job)
        self.assertIn('保留原勾选状态', self.editor.notice.get())
        self.set_shop_login('允许')
        self.assertTrue(all(not cb.instate(['disabled']) for cb in controls))
        self.assertTrue(all(not b.instate(['disabled']) for b in groups))
        self.assertFalse(self.editor.all_btn.instate(['disabled']))
        self.assertEqual(self.editor.doc.selected, original)
        controls[0].invoke()
        self.assertNotEqual(self.editor.doc.selected, original)

    def test_global_actions_and_busy_resume_cannot_bypass_disabled_shop(self):
        self.show_myshop(); self.set_shop_login('不允许')
        before = {o.key: self.editor.doc.selected[o.key] for o in self.editor.doc.options if o.category == 'myShop'}
        self.assertFalse(self.editor.global_all_btn.instate(['disabled']))
        for button in (self.editor.global_all_btn, self.editor.global_none_btn):
            button.invoke(); self.root.update()
            self.assertEqual(before, {k: self.editor.doc.selected[k] for k in before})
        self.editor._busy(True); self.editor._busy(False)
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.editor.category = 'client'; self.editor._render(); self.root.update()
        self.assertFalse(self.checkbox('允许收银').instate(['disabled']))
        self.assertFalse(self.editor.all_btn.instate(['disabled']))
        self.show_myshop()
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.editor._filter()
        self.root.update()
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))

    def test_server_reload_controls_shop_gate_without_overriding_role_locks(self):
        self.show_myshop()
        for value in ('0', '1'):
            doc = deepcopy(self.service.document); doc.settings['allowMyShopLoginAuth'] = value
            doc._initial = doc.snapshot()
            self.editor._loaded(self.editor.token, doc); self.root.update()
            for cb in self.widgets(self.editor.body, ttk.Checkbutton):
                self.assertEqual(cb.instate(['disabled']), value == '0')
        doc = deepcopy(self.service.document); doc.locked = True
        self.editor._loaded(self.editor.token, doc); self.root.update()
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.assertTrue(all(b.instate(['disabled']) for b in self.widgets(self.editor.body, ttk.Radiobutton)))

    def test_reset_and_save_completion_keep_correct_shop_gate(self):
        self.show_myshop(); self.set_shop_login('不允许')
        self.editor.save_btn.invoke()
        self.assertTrue(self.editor.saving)
        self.service.document = deepcopy(self.editor.doc)
        self.service.document._initial = self.service.document.snapshot()
        self.host.runner.calls[-1][1]('写入并核对成功')
        self.assertEqual(self.editor.save_progress.get(), 100)
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.set_shop_login('允许')
        self.assertTrue(all(not cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))
        self.editor.reset_btn.invoke(); self.root.update()
        self.assertEqual(self.editor.doc.settings['allowMyShopLoginAuth'], '0')
        self.assertTrue(all(cb.instate(['disabled']) for cb in self.widgets(self.editor.body, ttk.Checkbutton)))

    def test_shop_controls_created_by_later_render_batches_obey_current_gate(self):
        from dataclasses import replace
        seed = next(o for o in self.editor.doc.options if o.category == 'myShop')
        for index in range(70):
            option = replace(seed, key=f'myshop:extra:{index}', label=f'附加权限{index}')
            self.editor.doc.options.append(option)
            self.editor.doc.selected[option.key] = False
            self.editor.vars[option.key] = tk.BooleanVar(master=self.editor.window, value=False)
        self.editor.doc._initial = self.editor.doc.snapshot()
        self.editor.category = 'myShop'; self.editor.sub = 'all'
        self.editor._render()
        radio = next(b for b in self.widgets(self.editor.body, ttk.Radiobutton)
                     if str(b.cget('text')) == '不允许')
        radio.invoke()
        import time
        deadline = time.monotonic() + 3
        while self.editor._render_job and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertIsNone(self.editor._render_job)
        controls = self.widgets(self.editor.body, ttk.Checkbutton)
        self.assertGreater(len(controls), 70)
        self.assertTrue(all(cb.instate(['disabled']) for cb in controls))
        self.set_shop_login('允许')
        self.assertTrue(all(not cb.instate(['disabled']) for cb in controls))


    def show_product_scope(self, value="0"):
        self.editor.doc.settings['limitProductAuth'] = value
        self.editor.setting_vars['limitProductAuth'].set(value)
        self.editor.doc.choices['CashierProductAuths'] = [('0', '无'), ('cat-a', '饮料'), ('cat-b', '食品')]
        self.editor.doc.ranges['CashierProductAuths'] = ['cat-a']
        self.editor.category, self.editor.sub = 'productData', 'all'
        self.editor._render(); self.root.update()
        return self.editor._range_controls['CashierProductAuths']

    def test_product_category_range_follows_limit_without_rerender_or_losing_selection(self):
        button = self.show_product_scope('0')
        self.assertTrue(button.instate(['disabled']))
        radios = self.widgets(self.editor.body, ttk.Radiobutton)
        next(w for w in radios if str(w.cget('text')) == '指定分类').invoke()
        self.assertFalse(button.instate(['disabled']))
        self.assertIs(button, self.editor._range_controls['CashierProductAuths'])
        self.assertEqual(self.editor.doc.ranges['CashierProductAuths'], ['cat-a'])
        next(w for w in radios if str(w.cget('text')) == '不限制').invoke()
        self.assertTrue(button.instate(['disabled']))
        self.assertEqual(self.editor.doc.ranges['CashierProductAuths'], ['cat-a'])
        count = len(self.editor.children)
        self.editor._choose_range('CashierProductAuths')
        self.assertEqual(len(self.editor.children), count)

    def test_product_scope_obeys_reload_reset_role_lock_and_busy(self):
        button = self.show_product_scope('1')
        self.assertFalse(button.instate(['disabled']))
        self.editor._busy(True); self.assertTrue(button.instate(['disabled']))
        self.editor._busy(False); self.assertFalse(button.instate(['disabled']))
        self.editor.doc.locked = True
        self.editor._sync_range_controls(); self.assertTrue(button.instate(['disabled']))
        self.editor.doc.locked = False
        self.editor.doc.unavailable_ranges.add('CashierProductAuths')
        self.editor._sync_range_controls(); self.assertTrue(button.instate(['disabled']))
        self.editor.doc.unavailable_ranges.clear()
        self.editor.doc._initial = self.editor.doc.snapshot()
        self.editor.setting_vars['limitProductAuth'].set('0')
        self.editor._set_setting('limitProductAuth')
        self.assertTrue(button.instate(['disabled']))
        self.editor.reset()
        self.assertFalse(self.editor._range_controls['CashierProductAuths'].instate(['disabled']))

    def test_open_product_picker_cannot_apply_after_switch_to_unlimited(self):
        self.show_product_scope('1')
        self.editor._choose_range('CashierProductAuths')
        picker = self.editor.children[-1]
        buttons = self.widgets(picker, ttk.Button)
        next(w for w in buttons if str(w.cget('text')) == '清空').invoke()
        self.editor.setting_vars['limitProductAuth'].set('0')
        self.editor._set_setting('limitProductAuth')
        next(w for w in buttons if str(w.cget('text')) == '确定').invoke()
        self.assertEqual(self.editor.doc.ranges['CashierProductAuths'], ['cat-a'])


if __name__ == '__main__':
    unittest.main()
