"""Hidden real-Tk checks: skins never change account data, widget state or requests."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import tempfile
import threading
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import Mock, patch

import main
from ui_themes import DEFAULT_THEME, PALETTES, ThemeManager

REAL_LOAD_CONFIG = main.load_config
REAL_SAVE_CONFIG = main.save_config


def contrast(first: str, second: str) -> float:
    """Compute the relative-luminance ratio of two RGB hex colors."""
    def luminance(color: str) -> float:
        values = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        values = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values]
        return sum(a * b for a, b in zip(values, (.2126, .7152, .0722)))
    a, b = sorted((luminance(first), luminance(second)))
    return (b + .05) / (a + .05)


class ThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        if hasattr(ctypes, 'windll'):
            ctypes.windll.imm32.ImmDisableIME(0)
        self.root = tk.Tk(); self.root.withdraw()
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.load = Mock(return_value={})
        self.save = Mock(return_value=('private-path', None))
        self.manager = ThemeManager(self.root, self.load, self.save, 'TkDefaultFont')

    def tearDown(self) -> None:
        self.root.destroy()
        self.assertEqual(self.errors, [])

    def test_all_palettes_have_clear_selected_unselected_and_disabled_states(self):
        for key, palette in PALETTES.items():
            with self.subTest(key=key):
                self.manager.apply(key)
                style = self.manager.style
                selected = palette.accent
                for name in ('TNotebook.Tab', 'Module.TNotebook.Tab'):
                    self.assertEqual(style.lookup(name, 'background', ('selected',)), selected)
                    self.assertEqual(style.lookup(name, 'foreground', ('selected',)), '#ffffff')
                    self.assertNotEqual(style.lookup(name, 'background'), selected)
                    self.assertNotEqual(style.lookup(name, 'foreground', ('disabled',)), '#ffffff')
                    self.assertEqual(selected, '#E6A23C')
                    self.assertGreaterEqual(contrast(palette.tab, palette.text), 4.5)
                self.assertGreaterEqual(int(style.lookup('Module.TNotebook.Tab', 'padding')[1]), 8)
        self.save.assert_not_called()

    def test_gold_is_the_only_palette_and_matches_requested_core_tokens(self):
        gold = PALETTES['gold']
        self.assertEqual((gold.background, gold.surface, gold.text, gold.muted, gold.accent),
                         ('#FFFFFF', '#FFFFFF', '#303133', '#909399', '#E6A23C'))
        self.assertEqual(tuple(PALETTES), ('gold',))
        self.assertEqual(DEFAULT_THEME, 'gold')
        self.assertEqual(self.manager.labels, ('GOLD',))
        self.assertEqual({name for name in self.manager.style.theme_names()
                          if name.startswith('pospal_')}, {'pospal_gold'})

    def test_gold_display_name_keeps_existing_persisted_theme_key(self):
        self.load.return_value = {"ui_theme": "gold"}
        restored = ThemeManager(self.root, self.load, self.save, 'TkDefaultFont')
        self.assertEqual(restored.current, 'gold')
        self.assertEqual(restored.palette.label, 'GOLD')
        self.assertNotIn('\u91d1\u9ec4\u8272', restored.labels)
        restored.choose('GOLD')
        self.assertTrue(restored.wait_for_persistence())
        self.assertEqual(self.save.call_args.args[0]['ui_theme'], 'gold')

    def test_gold_button_roles_and_state_precedence_match_spec(self):
        self.manager.apply('gold')
        style = self.manager.style
        expected = {
            'TButton': ('#FFFFFF', '#606266', '#DCDFE6', '#FDF8EF', '#E6A23C', '#F9EBCF', '#FBF2E0', '#C98930'),
            'Primary.TButton': ('#E6A23C', '#FFFFFF', '#E6A23C', '#EDBE77', '#FFFFFF', '#EDBE77', '#C98930', '#FFFFFF'),
            'Gold.TButton': ('#FDF8EF', '#E6A23C', '#F3D5A3', '#E6A23C', '#FFFFFF', '#E6A23C', '#C98930', '#FFFFFF'),
            'Danger.TButton': ('#FEF0F0', '#F56C6C', '#FBC4C4', '#F56C6C', '#FFFFFF', '#F56C6C', '#F56C6C', '#FFFFFF'),
        }
        for name, (bg, fg, border, hover_bg, hover_fg, hover_border, pressed_bg, pressed_fg) in expected.items():
            with self.subTest(style=name):
                self.assertEqual(style.lookup(name, 'background'), bg)
                self.assertEqual(style.lookup(name, 'foreground'), fg)
                self.assertEqual(style.lookup(name, 'bordercolor'), border)
                self.assertEqual(style.lookup(name, 'background', ('active',)), hover_bg)
                self.assertEqual(style.lookup(name, 'foreground', ('active',)), hover_fg)
                self.assertEqual(style.lookup(name, 'bordercolor', ('active',)), hover_border)
                self.assertEqual(style.lookup(name, 'background', ('pressed',)), pressed_bg)
                self.assertEqual(style.lookup(name, 'foreground', ('pressed',)), pressed_fg)
                self.assertEqual(style.lookup(name, 'background', ('pressed', 'active')), pressed_bg)
                for state in (('disabled',), ('disabled', 'active'), ('disabled', 'pressed')):
                    self.assertEqual(style.lookup(name, 'background', state), '#F0F2F5')
                    self.assertEqual(style.lookup(name, 'foreground', state), '#A8ABB2')
                    self.assertEqual(style.lookup(name, 'bordercolor', state), '#E4E7ED')
                self.assertEqual(style.lookup(name, 'relief'), 'solid')
                padding = tuple(map(int, self.root.tk.splitlist(style.lookup(name, 'padding'))))
                self.assertEqual(padding, (12, 0))

        self.assertEqual(tuple(map(int, self.root.tk.splitlist(style.lookup('Compact.TButton', 'padding')))), (9, 0))
        self.assertEqual(int(style.lookup('Icon.TButton', 'padding')), 0)
        self.assertEqual(style.lookup('Text.TButton', 'relief'), 'flat')

    def test_gold_button_dimensions_do_not_jump_between_states(self):
        self.manager.apply('gold')
        button = ttk.Button(self.root, text='??')
        button.pack()
        sizes = []
        for state in ((), ('active',), ('pressed',), ('disabled',)):
            button.state(('!active', '!pressed', '!disabled'))
            if state:
                button.state(state)
            self.root.update_idletasks()
            sizes.append((button.winfo_width(), button.winfo_height(), button.winfo_reqwidth(), button.winfo_reqheight()))
        self.assertTrue(all(size == sizes[0] for size in sizes))
        self.assertEqual(sizes[0][3], 28)
        button.destroy()

    def test_removed_palette_requests_fall_back_to_gold_button_colors(self):
        for key in ('blue', 'green', 'purple', 'contrast'):
            with self.subTest(previous_theme=key):
                self.manager.apply(key)
                self.assertEqual(self.manager.current, 'gold')
                style = self.manager.style
                self.assertEqual(style.theme_use(), 'pospal_gold')
                self.assertEqual(style.lookup('Primary.TButton', 'background'), '#E6A23C')
                self.assertEqual(style.lookup('Primary.TButton', 'foreground'), '#FFFFFF')
                for name in ('TButton', 'Primary.TButton', 'Gold.TButton', 'Danger.TButton'):
                    self.assertEqual(style.lookup(name, 'background', ('disabled', 'active')), '#F0F2F5')
                    self.assertEqual(style.lookup(name, 'foreground', ('disabled', 'active')), '#A8ABB2')

    def test_new_detail_popup_buttons_inherit_theme_without_changing_disabled_state(self):
        window = tk.Toplevel(self.root)
        window.withdraw()
        enabled = ttk.Button(window, text='刷新')
        disabled = ttk.Button(window, text='不可用操作', state='disabled')
        try:
            for key, palette in PALETTES.items():
                self.manager.apply(key)
                for button in (enabled, disabled):
                    name = str(button.cget('style')) or 'TButton'
                    state = button.state()
                    bg = str(self.manager.style.lookup(name, 'background', state))
                    fg = str(self.manager.style.lookup(name, 'foreground', state))
                    self.assertEqual(bg, '#F0F2F5' if button.instate(['disabled']) else '#FFFFFF')
                self.assertFalse(enabled.instate(['disabled']))
                self.assertTrue(disabled.instate(['disabled']))
        finally:
            window.destroy()

    def test_unknown_corrupt_and_non_string_preferences_fall_back(self):
        for value in ('blue', 'green', 'purple', 'contrast', 'removed-skin', None, [], {'private': 'value'}):
            self.load.return_value = {'ui_theme': value}
            manager = ThemeManager(self.root, self.load, self.save, 'TkDefaultFont')
            self.assertEqual(manager.current, DEFAULT_THEME)

    def test_save_preserves_unrelated_keys_and_restart_restores_theme(self):
        original = {'accounts': [{'username': 'synthetic', 'password': 'synthetic-secret'}],
                    'username': 'synthetic', 'password': 'synthetic-secret', 'unrelated': {'x': 1}}
        self.load.return_value = original
        for key, palette in PALETTES.items():
            self.manager.choose(palette.label)
            self.assertTrue(self.manager.wait_for_persistence())
            written = self.save.call_args.args[0]
            self.assertEqual(written, {**original, 'ui_theme': key})
        self.assertNotIn('ui_theme', original)
        self.load.return_value = self.save.call_args.args[0]
        other = ThemeManager(self.root, self.load, self.save, 'TkDefaultFont')
        self.assertEqual(other.current, self.manager.current)

    def test_save_failure_keeps_applied_skin_without_private_error(self):
        self.save.return_value = ('private-dir', 'Token=secret private-dir')
        errors = []
        self.manager.on_persist_error = errors.append
        self.manager.choose(PALETTES['gold'].label)
        self.assertTrue(self.manager.wait_for_persistence())
        self.root.after(50, self.root.quit)
        self.root.mainloop()
        self.assertEqual(len(errors), 1)
        self.assertIn('\u4fdd\u5b58\u5931\u8d25', errors[0])
        self.assertNotIn('private', errors[0])
        self.assertNotIn('secret', errors[0])
        self.assertEqual(self.manager.current, 'gold')

    def test_slow_theme_config_io_does_not_block_tk_event_loop(self):
        import time
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            path.write_text('{"accounts": []}', encoding='utf-8')

            def load_slow_fixture():
                return json.loads(path.read_text(encoding='utf-8'))

            def save_slow_fixture(data):
                time.sleep(0.2)
                path.write_text(json.dumps(data), encoding='utf-8')
                return str(path), None

            manager = ThemeManager(self.root, load_slow_fixture, save_slow_fixture, 'TkDefaultFont')
            heartbeat = threading.Event()
            started = time.perf_counter()
            self.root.after(20, heartbeat.set)
            manager.choose(PALETTES['gold'].label)
            deadline = time.monotonic() + 0.15
            while not heartbeat.is_set() and time.monotonic() < deadline:
                self.root.update()
                time.sleep(0.002)
            self.assertTrue(heartbeat.is_set(), 'the Tk event loop stalled behind slow config file I/O')
            self.assertLess(time.perf_counter() - started, 0.15)
            self.assertTrue(manager.wait_for_persistence(1.0))
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['ui_theme'], 'gold')

    def test_classic_controls_and_open_popups_follow_palette_without_recreation(self):
        window = tk.Toplevel(self.root); window.withdraw()
        canvas = tk.Canvas(window, background='#f3f5f7')
        text = tk.Text(window); text.insert('1.0', 'example'); text.configure(state='disabled')
        label = tk.Label(window, foreground='black')
        warning = tk.Label(window, foreground='#c62828')
        menu = tk.Menu(window, tearoff=False); menu.add_command(label='copy')
        widgets = [window, canvas, text, label, warning, menu]
        for key, palette in PALETTES.items():
            self.manager.apply(key)
            self.assertEqual(window.cget('background'), palette.background)
            self.assertEqual(canvas.cget('background'), palette.background)
            self.assertEqual(text.cget('background'), palette.surface)
            self.assertEqual(text.cget('state'), 'disabled')
            self.assertEqual(text.get('1.0', 'end-1c'), 'example')
            self.assertEqual(label.cget('foreground'), palette.text)
            self.assertEqual(warning.cget('foreground'), '#c62828')
            self.assertEqual(str(menu.cget('activebackground')), palette.accent)
            self.assertTrue(all(w.winfo_exists() for w in widgets))
        window.destroy()


class ThemeAppTests(unittest.TestCase):
    def setUp(self) -> None:
        if hasattr(ctypes, 'windll'):
            ctypes.windll.imm32.ImmDisableIME(0)
        for patcher in (patch.object(main, 'load_config', return_value={}),
                        patch.object(main, 'save_config', return_value=('', None))):
            patcher.start(); self.addCleanup(patcher.stop)
        self.app = main.App(silent_smoke=True)
        self.errors = []
        self.app.report_callback_exception = lambda *args: self.errors.append(args)
        self.frame = self.app.main_frame
        self.app.update()

    def tearDown(self) -> None:
        for job in self.app.tk.call('after', 'info'):
            self.app.after_cancel(job)
        self.app._on_close()
        self.assertEqual(self.errors, [])

    def test_switch_keeps_widgets_data_sort_selection_disabled_states_and_async_generation(self):
        frame = self.frame
        frame.product_search_var.set('ksf')
        # The search trace schedules a real 150 ms rerender. Settle that operation
        # before testing theme changes, rather than racing it on slower machines.
        frame._products = [{'barcode': '00123', 'name': 'ksf预览商品',
                            'category': '', 'buy_price': '2', 'sell_price': '3',
                            'member_discount': '-'}]
        frame._render_products()
        row_id = frame.product_tree.get_children()[0]
        frame.product_tree.selection_set(row_id)
        tree_id, pane_id = str(frame.product_tree), str(frame.catalog_pane)
        generation = self.app.async_runner._generation
        states = {str(w): str(w.cget('state')) for w in (frame.trial_btn, frame.save_btn, frame.edit_btn)}
        client = Mock(); self.app._client = client
        for palette in PALETTES.values():
            frame.theme_var.set(palette.label)
            frame.theme_selector.event_generate('<<ComboboxSelected>>')
            self.app.update()
            self.assertEqual(str(frame.product_tree), tree_id)
            self.assertEqual(str(frame.catalog_pane), pane_id)
            self.assertEqual(frame.product_tree.selection(), (row_id,))
            self.assertEqual(frame.product_tree.item(row_id, 'values')[0], '00123')
            self.assertEqual(frame.product_search_var.get(), 'ksf')
            self.assertEqual(self.app.async_runner._generation, generation)
            self.assertIs(self.app._client, client)
            self.assertEqual(states, {str(w): str(w.cget('state')) for w in (frame.trial_btn, frame.save_btn, frame.edit_btn)})
        self.assertEqual(client.mock_calls, [])
        self.app._client = None

    def test_selector_available_signed_out_and_tab_caption_keeps_original_labels(self):
        frame = self.frame
        self.assertEqual(str(frame.theme_selector.cget('state')), 'readonly')
        self.assertEqual(tuple(frame.theme_selector.cget('values')), ('GOLD',))
        self.assertEqual(frame.theme_var.get(), 'GOLD')
        for tab in frame.catalog_pane.tabs():
            title = frame.catalog_pane.tab(tab, 'text')
            frame.catalog_pane.select(tab); self.app.update()
            self.assertEqual(frame.current_module_var.get(), '当前模块：' + title)
        self.assertEqual(frame.catalog_pane.tab(frame.product_panel, 'text'), '商品资料')
        self.assertEqual(len(frame.catalog_pane.tabs()), 7)
        self.assertEqual(frame.product_tabs.tab(frame.taste_panel, 'text'), '\u53e3\u5473\u7ba1\u7406')

    def test_all_palettes_preserve_minimum_report_layout(self):
        frame = self.frame
        with patch.object(frame, '_on_refresh_product_total'):
            frame._on_logged_in({'username': 'synthetic', 'register_date': '2026',
                                 'current_industry': '餐饮行业', 'trial_available': False})
        frame.pack_forget(); frame.place(x=0, y=0, width=960, height=800)
        frame.catalog_pane.select(frame.reports_panel); frame._report_tab_changed()
        for key in PALETTES:
            self.app.theme_manager.apply(key); self.app.update()
            for kind, widgets in frame._report_widgets.items():
                if kind == "tastes":
                    frame.catalog_pane.select(frame.product_panel)
                    frame.product_tabs.select(frame.taste_panel)
                else:
                    frame.catalog_pane.select(frame.reports_panel)
                    frame.report_nav.selection_set(kind)
                    frame._select_report_page()
                self.app.update()
                self.assertGreater(widgets["tree"].winfo_height(), 100)
                button = widgets["query_button"]
                self.assertLessEqual(button.winfo_x() + button.winfo_width(), widgets["panel"].winfo_width())
                self.assertLessEqual(button.winfo_x() + button.winfo_width(), widgets['panel'].winfo_width())

    def test_preference_saved_to_real_isolated_config_survives_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            original = {'accounts': [], 'keep': 'unchanged'}
            path.write_text(json.dumps(original), encoding='utf-8')
            def load():
                return json.loads(path.read_text(encoding='utf-8'))
            def save(data):
                path.write_text(json.dumps(data), encoding='utf-8')
                return str(path), None
            self.app.theme_manager.load = load; self.app.theme_manager.save = save
            self.app.theme_manager.update_config = None
            self.app.theme_manager.choose(PALETTES['gold'].label)
            self.assertTrue(self.app.theme_manager.wait_for_persistence())
            self.assertEqual(load(), {**original, 'ui_theme': 'gold'})
            other = ThemeManager(self.app, load, save, self.app.font_family)
            self.assertEqual(other.current, 'gold')

    def test_theme_config_uses_appdata_only_and_real_app_restart_restores_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            appdata = Path(folder) / 'AppData' / 'Roaming'
            path = appdata / main.CONFIG_DIR_NAME / 'config.json'
            original = {'accounts': [{'username': 'synthetic', 'password': 'synthetic-secret'}],
                        'other': {'value': 'preserved'}}
            with patch.dict(os.environ, {'APPDATA': str(appdata)}), \
                 patch.object(main, 'load_config', REAL_LOAD_CONFIG), \
                 patch.object(main, 'save_config', REAL_SAVE_CONFIG):
                self.assertEqual(Path(main.get_config_path()), path)
                REAL_SAVE_CONFIG(original)
                self.app.theme_manager.load = REAL_LOAD_CONFIG
                self.app.theme_manager.save = REAL_SAVE_CONFIG
                self.frame.theme_var.set(PALETTES['gold'].label)
                self.frame._on_theme_selected()
                self.assertTrue(self.app.theme_manager.wait_for_persistence())
                written = REAL_LOAD_CONFIG()
                self.assertEqual(written, {**original, 'ui_theme': 'gold'})
                self.assertEqual(list(appdata.rglob('*.*')), [path])
                restarted = main.App(silent_smoke=True)
                try:
                    restarted.update()
                    self.assertEqual(restarted.theme_manager.current, 'gold')
                    self.assertEqual(restarted.main_frame.theme_var.get(), PALETTES['gold'].label)
                    self.assertEqual(restarted.main_frame.login_bar.user_var.get(), 'synthetic')
                finally:
                    restarted.update()
                    for job in restarted.tk.call('after', 'info'):
                        restarted.after_cancel(job)
                    restarted._on_close()
                self.assertEqual(REAL_LOAD_CONFIG()['accounts'], original['accounts'])

    def test_switch_preserves_permission_login_gate_and_existing_disabled_controls(self):
        from cashier_permissions_ui import PermissionWindow
        from test_cashier_permissions import service
        from test_cashier_permissions_ui import Host
        host = Host(self.app); backend = service()
        editor = PermissionWindow(host, {'number': '0001'}, backend)
        host._permission_editor = editor
        try:
            editor._loaded(editor.token, backend.document)
            editor.category = 'myShop'; editor.sub = 'all'
            editor.navigation.selection_set('myShop'); editor._render(); self.app.update()
            editor.setting_vars['allowMyShopLoginAuth'].set('0')
            editor._set_setting('allowMyShopLoginAuth')
            widgets = list(editor._permission_controls)
            for key in PALETTES:
                self.app.theme_manager.apply(key); self.app.update()
                self.assertTrue(all(widget.instate(['disabled']) for widget, _ in widgets))
                self.assertTrue(editor.all_btn.instate(['disabled']))
                self.assertEqual(widgets, editor._permission_controls)
                self.assertEqual(editor.setting_vars['allowMyShopLoginAuth'].get(), '0')
            editor.setting_vars['allowMyShopLoginAuth'].set('1')
            editor._set_setting('allowMyShopLoginAuth')
            self.assertTrue(all(not widget.instate(['disabled']) for widget, _ in widgets))
        finally:
            editor.close(force=True)

    def test_all_module_buttons_and_account_actions_use_global_contrast_styles(self):
        """Walk even hidden tabs; account actions and danger overrides must not escape."""
        def buttons(widget):
            found = [widget] if isinstance(widget, ttk.Button) else []
            for child in widget.winfo_children():
                found.extend(buttons(child))
            return found

        controls = buttons(self.frame)
        self.assertGreater(len(controls), 30)
        labels = {str(button.cget('text')) for button in controls}
        self.assertTrue({'刷新', '切换账号', '获取商品', '获取会员',
                         '获取收银员资料', '设置收银员权限'} <= labels)
        for button in controls:
            label = str(button.cget('text'))
            if label in {'刷新', '切换账号', '关闭', '编辑'}:
                self.assertIn(str(button.cget('style')), ('', 'TButton'))
            if label == '设置收银员权限':
                self.assertEqual(str(button.cget('style')), 'Primary.TButton')
            if label in {'登录', '获取商品', '获取会员', '获取促销', '获取收银员资料', '保存'}:
                self.assertEqual(str(button.cget('style')), 'Primary.TButton')
        states = {str(button): button.state() for button in controls}
        for key in PALETTES:
            self.app.theme_manager.apply(key)
            for button in controls:
                with self.subTest(theme=key, button=button.cget('text')):
                    name = str(button.cget('style')) or 'TButton'
                    bg = str(self.app.theme_manager.style.lookup(name, 'background', ()))
                    fg = str(self.app.theme_manager.style.lookup(name, 'foreground', ()))
                    self.assertTrue(bg.startswith('#'))
                    self.assertTrue(fg.startswith('#'))
                    self.assertEqual(button.state(), states[str(button)])

    def test_cashier_permission_button_uses_gold_states_and_retains_its_command(self):
        page = self.frame._management_widgets['cashiers']['tree'].master.master
        toolbar = next(child for child in page.winfo_children()
                       if any(isinstance(item, ttk.Button) for item in child.winfo_children()))
        button = next(item for item in toolbar.winfo_children()
                      if isinstance(item, ttk.Button) and item.cget('text') == '设置收银员权限')
        self.assertEqual(str(button.cget('style')), 'Primary.TButton')
        fetch_button = self.frame._management_widgets['cashiers']['button']
        self.assertEqual(str(button.cget('style')), str(fetch_button.cget('style')))
        style = self.app.theme_manager.style
        expected = [((), '#E6A23C', '#FFFFFF'),
                    (('active',), '#EDBE77', '#FFFFFF'),
                    (('pressed', 'active'), '#C98930', '#FFFFFF'),
                    (('disabled', 'pressed', 'active'), '#F0F2F5', '#A8ABB2')]
        for states, background, foreground in expected:
            with self.subTest(states=states):
                button.state(['!disabled', '!pressed', '!active'])
                button.state(states)
                self.assertEqual(style.lookup('Primary.TButton', 'background', button.state()), background)
                self.assertEqual(style.lookup('Primary.TButton', 'foreground', button.state()), foreground)
                for option in ('background', 'foreground', 'bordercolor'):
                    self.assertEqual(style.lookup(str(button.cget('style')), option, button.state()),
                                     style.lookup(str(fetch_button.cget('style')), option, button.state()))
        with patch.object(self.frame, '_set_status') as status:
            button.invoke()
            status.assert_not_called()
            button.state(['!disabled', '!pressed', '!active'])
            button.invoke()
            status.assert_called_once_with('请先登录', error=True)

    def test_footer_and_all_tab_headers_remain_visible_at_minimum_window_size(self):
        frame = self.frame
        frame.pack_forget(); frame.place(x=0, y=0, width=960, height=800)
        for key in PALETTES:
            self.app.theme_manager.apply(key); self.app.update()
            pane = frame.catalog_pane
            footer = frame.status_bar
            self.assertGreater(footer.winfo_height(), 16)
            self.assertLessEqual(footer.winfo_y() + footer.winfo_height(), frame.winfo_height())
            self.assertGreater(pane.winfo_height(), 100)
            # Every module label must occupy an identifiable, separate clickable region.
            for index in range(len(pane.tabs())):
                hit = any(pane.identify(x, 24) == 'label' and pane.index(f'@{x},24') == index
                          for x in range(3, pane.winfo_width() - 3, 4))
                self.assertTrue(hit, (key, index))


if __name__ == '__main__':
    unittest.main()
