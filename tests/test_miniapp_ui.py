"""Hidden Tk tests: account isolation, privacy and main-thread configuration UI."""
import threading
import time
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import main
from miniapp import MiniAppSnapshot, PaymentConfig, release_row


SECRET = "OFFLINE-ONLY-SECRET-FIXTURE"


def snapshot(empty=False):
    return MiniAppSnapshot(
        origin="https://offline-82.pospal.cn",
        payments=[] if empty else [PaymentConfig("42", "wx-offline-test", "1", True, SECRET)],
        releases=[] if empty else [release_row({"miniAppId": "wx-offline-test", "userId": "store-offline", "appType": 1})],
        release_endpoint="/wkb/Publish/ReleaseMiniApp", editable=True)


class MiniAppHiddenTkTests(unittest.TestCase):
    def setUp(self):
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.reset_client)
        self.addCleanup(self.app.destroy)
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame.info = {"username": "offline-only-fixture"}

    def test_taste_is_nested_under_products_and_miniapp_follows_promotions(self):
        tabs = self.frame.catalog_pane.tabs()
        labels = [self.frame.catalog_pane.tab(tab, "text") for tab in tabs]
        self.assertEqual(labels[1], "\u4f1a\u5458\u8d44\u6599")
        self.assertEqual(self.frame.product_tabs.tab(self.frame.taste_panel, "text"), "\u53e3\u5473\u7ba1\u7406")
        promotions_index = labels.index("\u4fc3\u9500\u6d3b\u52a8")
        self.assertEqual(labels[promotions_index + 1], "\u5c0f\u7a0b\u5e8f\u88c5\u4fee")
        self.assertNotEqual(self.frame.miniapp_pay_tree.cget("yscrollcommand"), self.frame.miniapp_release_tree.cget("yscrollcommand"))
        self.assertNotEqual(self.frame.miniapp_pay_tree.cget("yscrollcommand"), self.frame.promotion_tree.cget("yscrollcommand"))

    def test_empty_real_response_displays_none_not_fake_values(self):
        self.frame._render_miniapp(snapshot(True))
        self.assertEqual(self.frame.miniapp_pay_tree.item("empty", "values"), ("无",) * 4)
        self.assertIn("支付配置：0 条", self.frame.miniapp_status_var.get())

    def test_secrets_never_appear_in_tables_or_status_labels(self):
        self.frame._render_miniapp(snapshot())
        cells = str(self.frame.miniapp_pay_tree.item("0", "values"))
        self.assertNotIn(SECRET, cells)
        self.assertNotIn(SECRET, self.frame.miniapp_status_var.get())
        self.assertIn("右键查看", cells)

    def test_payment_dialog_is_readonly_masked_and_placed_relative_to_main(self):
        self.frame._miniapp_snapshot = data = snapshot()
        self.frame._render_miniapp(data)
        self.frame.miniapp_pay_tree.selection_set("0")
        placements = []

        def hide(window, width, height):
            window.withdraw()
            placements.append((window, width, height))

        with patch.object(self.frame, "_place_child_window", side_effect=hide):
            self.frame._show_miniapp_payment()
        window, width, height = placements[0]
        self.assertEqual((width, height), (620, 300))
        widgets = list(window.winfo_children()[0].winfo_children())
        secret = next(w for w in widgets if isinstance(w, ttk.Entry) and w.cget("show"))
        self.assertEqual(secret.get(), SECRET)
        self.assertEqual(str(secret.cget("state")), "readonly")
        self.assertEqual(secret.cget("show"), "●")
        toggle = next(w for w in widgets if isinstance(w, ttk.Checkbutton))
        toggle.invoke()
        self.assertEqual(secret.cget("show"), "")
        self.frame._clear_catalog_data()
        self.assertIsNone(self.frame._miniapp_snapshot)
        self.assertFalse(window.winfo_exists())

    def test_secret_copy_requires_plaintext_and_rechecks_after_hiding(self):
        self.frame._miniapp_snapshot = data = snapshot()
        self.frame._render_miniapp(data)
        self.frame.miniapp_pay_tree.selection_set("0")
        bindings = {}
        original_bind = ttk.Entry.bind

        def record_bind(widget, sequence, handler, *args):
            bindings[sequence] = handler
            return original_bind(widget, sequence, handler, *args)

        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()):
            with patch.object(ttk.Entry, "bind", new=record_bind):
                self.frame._show_miniapp_payment()
        widgets = self.frame._miniapp_windows[-1].winfo_children()[0].winfo_children()
        secret = next(w for w in widgets if isinstance(w, ttk.Entry) and w.cget("show"))
        toggle = next(w for w in widgets if isinstance(w, ttk.Checkbutton))
        menu = next(w for w in secret.winfo_children() if isinstance(w, tk.Menu))
        event = SimpleNamespace(x_root=10, y_root=10)
        with patch.object(secret, "clipboard_clear") as clear, patch.object(secret, "clipboard_append") as append:
            with patch.object(menu, "tk_popup") as popup, patch.object(menu, "grab_release") as release:
                self.assertEqual(bindings["<Button-3>"](event), "break")
                self.assertEqual(str(menu.entrycget(0, "state")), "disabled")
                menu.invoke(0)
                self.assertEqual(bindings["<<Copy>>"](), "break")
                append.assert_not_called()
                clear.assert_not_called()
                toggle.invoke()
                bindings["<Button-3>"](event)
                self.assertEqual(str(menu.entrycget(0, "state")), "normal")
                menu.invoke(0)
                clear.assert_called_once_with()
                append.assert_called_once_with(SECRET)
                with patch.object(secret, "clipboard_append", side_effect=tk.TclError("offline clipboard busy")):
                    menu.invoke(0)
                self.assertEqual(self.frame.status_var.get(), "复制失败，请稍后重试")
                self.assertNotIn(SECRET, self.frame.status_var.get())
                clear.reset_mock()
                append.reset_mock()
                # Invoke a still-enabled menu command after hiding: its own guard must reject it.
                toggle.invoke()
                menu.invoke(0)
                bindings["<<Copy>>"]()
                self.assertEqual(bindings["<<Cut>>"](None), "break")
                append.assert_not_called()
                clear.assert_not_called()
                bindings["<Button-3>"](event)
                self.assertEqual(str(menu.entrycget(0, "state")), "disabled")
                self.assertEqual(popup.call_count, 3)
                self.assertEqual(release.call_count, 3)

    def test_empty_secret_cannot_be_copied_even_in_plaintext_mode(self):
        data = snapshot()
        data.payments = [PaymentConfig("42", "wx-offline-test", "1", True, "")]
        self.frame._miniapp_snapshot = data
        self.frame._render_miniapp(data)
        self.frame.miniapp_pay_tree.selection_set("0")
        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()):
            self.frame._show_miniapp_payment()
        widgets = self.frame._miniapp_windows[-1].winfo_children()[0].winfo_children()
        secret = next(w for w in widgets if isinstance(w, ttk.Entry) and w.cget("show"))
        next(w for w in widgets if isinstance(w, ttk.Checkbutton)).invoke()
        menu = next(w for w in secret.winfo_children() if isinstance(w, tk.Menu))
        with patch.object(secret, "clipboard_clear") as clear, patch.object(secret, "clipboard_append") as append:
            menu.invoke(0)
        clear.assert_not_called()
        append.assert_not_called()

    def test_both_tables_toggle_single_selection_without_changing_other_table(self):
        self.frame._render_miniapp(snapshot())
        for tree in (self.frame.miniapp_pay_tree, self.frame.miniapp_release_tree):
            with self.subTest(tree=tree):
                tree.insert("", "end", iid="1", values=("offline",))
                event = SimpleNamespace(widget=tree, x=160, y=30)
                self.assertTrue(tree.bind("<Button-1>"))
                with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="0"), patch.object(tree, "identify_column", return_value="#2" ):
                    self.assertEqual(self.frame._miniapp_toggle_selection(event), "break")
                    self.assertEqual(tree.selection(), ("0",))
                    self.frame._miniapp_toggle_selection(event)
                    self.assertEqual(tree.selection(), ())
                    self.frame._miniapp_toggle_selection(event)
                    tree.selection_set("1")
                    self.frame._miniapp_toggle_selection(event)
                    self.assertEqual(tree.selection(), ("0",))
                with patch.object(tree, "identify_region", return_value="heading"):
                    self.assertIsNone(self.frame._miniapp_toggle_selection(event))
                    self.assertIsNone(self.frame._miniapp_open_row(event, lambda: self.fail("heading opened detail")))
                tree.selection_remove(*tree.selection())
        self.assertFalse(self.frame.miniapp_pay_tree.selection())
        self.assertFalse(self.frame.miniapp_release_tree.selection())

    def test_double_click_and_right_click_select_the_clicked_row_for_details(self):
        self.frame._render_miniapp(snapshot())
        for tree, menu in ((self.frame.miniapp_pay_tree, self.frame.miniapp_pay_menu),
                           (self.frame.miniapp_release_tree, self.frame.miniapp_release_menu)):
            event = SimpleNamespace(widget=tree, x=10, y=30, x_root=10, y_root=30)
            with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="0"), patch.object(tree, "identify_column", return_value="#2"):
                tree.selection_set("0")
                self.frame._miniapp_toggle_selection(event)
                self.assertFalse(tree.selection())
                selected = []
                self.assertEqual(self.frame._miniapp_open_row(event, lambda: selected.append(tree.selection())), "break")
                self.assertEqual(selected, [("0",)])
                tree.selection_remove("0")
                with patch.object(menu, "tk_popup") as popup, patch.object(menu, "grab_release"):
                    self.frame._miniapp_context_menu(event, tree, menu)
                popup.assert_called_once_with(10, 30)
                self.assertEqual(tree.selection(), ("0",))

    def test_placeholder_does_not_open_configuration_details(self):
        self.frame._render_miniapp(snapshot(True))
        for tree in (self.frame.miniapp_pay_tree, self.frame.miniapp_release_tree):
            event = SimpleNamespace(widget=tree, x=160, y=30)
            with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="empty"):
                self.frame._miniapp_toggle_selection(event)
                self.frame._miniapp_open_row(event, lambda: self.fail("placeholder opened detail"))
            self.assertFalse(tree.selection())

    def test_audit_failure_hover_shows_backend_fields_and_hides_on_leave(self):
        failed = {"miniAppId": "wx-offline-test", "userId": "store-offline", "appType": 1,
                  "latestAuditStatus": {"auditid": 13, "status": 1,
                                         "reason": "\u7c7b\u76ee\u4fe1\u606f\u4e0d\u7b26\u5408\u89c4\u5219<br>(1)\u8bf7\u68c0\u67e5\u5206\u7c7b"},
                  "lastSubmitRecord": {"createdDatetime": "2026-12-21 13:52:27",
                                        "miniAppTemplateVersion": "1.0.874.9"}}
        data = MiniAppSnapshot(origin="https://offline-82.pospal.cn", payments=[],
                               releases=[release_row(failed)], release_endpoint="", editable=False)
        self.frame._miniapp_snapshot = data
        self.frame._render_miniapp(data)
        tree = self.frame.miniapp_release_tree
        callbacks = []
        event = SimpleNamespace(x=220, y=30, x_root=260, y_root=140)
        with patch.object(tree, "identify_region", return_value="cell"), \
                patch.object(tree, "identify_column", return_value="#2"), \
                patch.object(tree, "identify_row", return_value="0"), \
                patch.object(tree, "after", side_effect=lambda delay, cb: callbacks.append(cb) or "tip-1"):
            self.frame._miniapp_release_motion(event)
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        tooltip = self.frame._miniapp_release_tooltip
        self.assertIsNotNone(tooltip)
        labels = [widget for widget in tooltip.winfo_children() if isinstance(widget, tk.Label)]
        self.assertIn("\u5ba1\u6838ID\uff1a13", labels[0].cget("text"))
        self.assertIn("<br>(1)\u8bf7\u68c0\u67e5\u5206\u7c7b", labels[0].cget("text"))
        self.frame._hide_miniapp_release_tooltip()
        self.assertIsNone(self.frame._miniapp_release_tooltip)

    def test_audit_in_progress_hover_shows_withdrawal_guidance(self):
        source = {"miniAppId": "wx-offline-test", "userId": "store-offline", "appType": 1,
                  "latestAuditStatus": {"auditid": 21, "status": 2},
                  "lastSubmitRecord": {"createdDatetime": "2026-12-21 14:00:00",
                                        "miniAppTemplateVersion": "2.0.1"}}
        data = MiniAppSnapshot(origin="https://offline-82.pospal.cn", payments=[],
                               releases=[release_row(source)], release_endpoint="", editable=False)
        self.frame._miniapp_snapshot = data
        self.frame._render_miniapp(data)
        tree = self.frame.miniapp_release_tree
        callbacks = []
        event = SimpleNamespace(x=220, y=30, x_root=260, y_root=140)
        with patch.object(tree, "identify_region", return_value="cell"), \
                patch.object(tree, "identify_column", return_value="#2"), \
                patch.object(tree, "identify_row", return_value="0"), \
                patch.object(tree, "after", side_effect=lambda delay, cb: callbacks.append(cb) or "tip-2"):
            self.frame._miniapp_release_motion(event)
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        tooltip = self.frame._miniapp_release_tooltip
        self.assertIsNotNone(tooltip)
        label = next(widget for widget in tooltip.winfo_children() if isinstance(widget, tk.Label))
        text = label.cget("text")
        self.assertIn("\u5ba1\u6838\u72b6\u6001\uff1a\u5ba1\u6838\u4e2d", text)
        self.assertIn("\u64a4\u56de\u5ba1\u6838\u8bf4\u660e", text)
        self.assertIn("\u4e0d\u8d85\u8fc75\u6b21", text)
        self.assertIn("\u4e0d\u8d85\u8fc710\u6b21", text)
        self.frame._hide_miniapp_release_tooltip()

    def test_config_opens_native_independent_window_and_starts_async_refresh(self):
        self.frame._miniapp_snapshot = data = snapshot()
        self.frame._render_miniapp(data)
        self.frame.miniapp_release_tree.selection_set("0")
        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()):
            with patch.object(self.app.async_runner, "submit") as submit:
                self.frame._show_miniapp_release()
        submit.assert_called_once()
        window = self.frame._miniapp_windows[-1]
        self.assertEqual(window.title(), "\u5c0f\u7a0b\u5e8f\u53d1\u5e03\u914d\u7f6e - -")
        self.assertTrue(window.bind("<Escape>"))
        work, success, _failure = submit.call_args.args
        success((snapshot().releases, {"authorization": "ok", "privacy": "ok", "interfaces": "-"}))
        self.assertTrue(window.tk.call("after", "info"))
        self.app.tk.call(window.protocol("WM_DELETE_WINDOW"))
        self.app.update()
        self.assertFalse(window.winfo_exists())
        self.assertNotIn(window, self.frame._miniapp_windows)

    def test_two_release_windows_poll_and_close_independently(self):
        data = MiniAppSnapshot(origin="https://offline-82.pospal.cn", payments=[], releases=[
            release_row({"miniAppId": "wx-one", "userId": "store-one", "appType": 1}),
            release_row({"miniAppId": "wx-two", "userId": "store-two", "appType": 1}),
        ], release_endpoint="", editable=False)
        self.frame._miniapp_snapshot = data
        self.frame._render_miniapp(data)
        callbacks = []
        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()), \
                patch.object(self.app.async_runner, "submit", side_effect=lambda *args: callbacks.append(args)):
            self.frame.miniapp_release_tree.selection_set("0")
            self.frame._show_miniapp_release()
            first = self.frame._miniapp_windows[-1]
            self.frame.miniapp_release_tree.selection_set("1")
            self.frame._show_miniapp_release()
            second = self.frame._miniapp_windows[-1]
            self.assertIsNot(first, second)
            self.assertEqual(len(callbacks), 2)
            callbacks[0][1]((data.releases, {"authorization": "one", "privacy": "-", "interfaces": "-"}))
            callbacks[1][1]((data.releases, {"authorization": "two", "privacy": "-", "interfaces": "-"}))
        self.assertTrue(first.tk.call("after", "info"))
        self.assertTrue(second.tk.call("after", "info"))
        self.app.tk.call(first.protocol("WM_DELETE_WINDOW"))
        self.assertFalse(first.winfo_exists())
        self.assertTrue(second.winfo_exists())
        self.assertIn(second, self.frame._miniapp_windows)
        self.app.tk.call(second.protocol("WM_DELETE_WINDOW"))

    def test_submit_review_button_matches_official_help_dialog_and_escape_closes(self):
        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()):
            self.frame._show_miniapp_submit_help()
        window = self.frame._miniapp_windows[-1]
        labels = [w.cget("text") for w in window.winfo_children()[0].winfo_children() if isinstance(w, ttk.Label)]
        self.assertTrue(any("\u540e\u53f0\u5f53\u524d\u201c\u63d0\u4ea4\u5ba1\u6838\u201d\u5165\u53e3\u53ea\u663e\u793a\u6b64\u8bf4\u660e" in label for label in labels))
        self.assertTrue(window.bind("<Escape>"))
        self.app.tk.call(window.protocol("WM_DELETE_WINDOW"))
        self.app.update()
        self.assertFalse(window.winfo_exists())

    def test_release_poll_starts_immediately_and_reschedules_on_five_second_cadence(self):
        self.frame._miniapp_snapshot = snapshot()
        scheduled = []
        with patch.object(self.frame, "after", side_effect=lambda delay, callback: scheduled.append((delay, callback)) or str(len(scheduled))), \
                patch.object(self.app.async_runner, "submit") as submit:
            self.frame._activate_miniapp_panel()
            self.assertEqual(scheduled[0][0], 0)
            scheduled.pop(0)[1]()
            submit.assert_called_once()
            _work, success, _failure = submit.call_args.args
            success(snapshot().releases)
        self.assertEqual(len(scheduled), 2)
        self.assertGreaterEqual(scheduled[0][0], 4900)
        self.assertLessEqual(scheduled[0][0], 5000)
        self.assertEqual(scheduled[1][0], 1000)
        self.assertIn("\u0035\u79d2\u540e\u81ea\u52a8\u5237\u65b0", self.frame.miniapp_status_var.get())

    def test_refresh_countdown_ticks_each_second_and_stops_at_deadline(self):
        token = self.frame._miniapp_poll_token = object()
        self.frame._miniapp_countdown_deadline = 105.0
        self.frame._miniapp_countdown_message = "\u53d1\u5e03\u914d\u7f6e\uff1a1 \u6761"
        callbacks = []
        with patch("miniapp_ui.time.monotonic", side_effect=[100.0, 100.0]), \
                patch.object(self.frame, "after", side_effect=lambda delay, callback: callbacks.append((delay, callback)) or "tick-1"):
            self.frame._update_miniapp_refresh_countdown(token)
        self.assertIn("5\u79d2\u540e\u81ea\u52a8\u5237\u65b0", self.frame.miniapp_status_var.get())
        self.assertEqual(callbacks[0][0], 1000)
        with patch("miniapp_ui.time.monotonic", side_effect=[101.0, 101.0]), \
                patch.object(self.frame, "after", side_effect=lambda delay, callback: callbacks.append((delay, callback)) or "tick-2"):
            callbacks[0][1]()
        self.assertIn("4\u79d2\u540e\u81ea\u52a8\u5237\u65b0", self.frame.miniapp_status_var.get())
        with patch("miniapp_ui.time.monotonic", return_value=105.0):
            callbacks[1][1]()
        self.assertIn("0\u79d2\u540e\u81ea\u52a8\u5237\u65b0", self.frame.miniapp_status_var.get())
        self.assertIsNone(self.frame._miniapp_countdown_after)
        self.frame._stop_miniapp_polling()

    def test_switching_away_and_global_stop_cancel_release_poll(self):
        self.frame._miniapp_snapshot = snapshot()
        scheduled = []
        cancelled = []
        with patch.object(self.frame, "after", side_effect=lambda delay, callback: scheduled.append((delay, callback)) or "poll-1"), \
                patch.object(self.frame, "after_cancel", side_effect=cancelled.append):
            self.frame._activate_miniapp_panel()
            self.frame.catalog_pane.select(self.frame.product_panel)
            self.frame._update_current_module()
            self.assertIsNone(self.frame._miniapp_poll_token)
            self.assertEqual(cancelled, ["poll-1"])
            self.frame.catalog_pane.select(self.frame.miniapp_panel)
            self.frame._activate_miniapp_panel()
            self.frame._stop_all_operations()
            self.assertIsNone(self.frame._miniapp_poll_token)
            self.assertEqual(cancelled[-1], "poll-1")

    def test_account_switch_and_logout_discard_poll_callbacks(self):
        self.frame._miniapp_snapshot = snapshot()
        scheduled = []
        with patch.object(self.frame, "after", side_effect=lambda delay, callback: scheduled.append((delay, callback)) or "poll-x"), \
                patch.object(self.frame, "after_cancel"):
            self.frame._activate_miniapp_panel()
            self.frame.info = {"username": "another-offline-account"}
            scheduled[0][1]()
            self.assertIsNone(self.frame._miniapp_poll_token)
            self.frame.info = {"username": "offline-only-fixture"}
            self.frame._miniapp_snapshot = snapshot()
            self.frame._activate_miniapp_panel()
            stale = scheduled[-1][1]
            self.frame._on_logged_out()
            with patch.object(self.app.async_runner, "submit") as submit:
                stale()
                submit.assert_not_called()
            self.assertIsNone(self.frame._miniapp_snapshot)

    def test_poll_does_not_overlap_a_slow_request(self):
        self.frame._miniapp_snapshot = snapshot()
        self.frame._activate_miniapp_panel()
        token = self.frame._miniapp_poll_token
        # The poll is invoked manually below, so consume its actual scheduled
        # callback first instead of leaking it into the next test's Tcl loop.
        self.frame.after_cancel(self.frame._miniapp_poll_after)
        self.frame._miniapp_poll_after = None
        scheduled = []
        self.frame._miniapp_poll_busy = True
        with patch.object(self.frame, "after", side_effect=lambda delay, callback: scheduled.append((delay, callback)) or "poll-next"), \
                patch.object(self.app.async_runner, "submit") as submit:
            self.frame._poll_miniapp_releases(token)
        submit.assert_not_called()
        self.assertEqual([delay for delay, _callback in scheduled], [5000, 1000])
        self.frame._stop_miniapp_polling()

    def test_unauthenticated_load_does_not_start_worker(self):
        self.frame._logged_in = False
        with patch.object(self.app.async_runner, "submit_progress") as submit:
            self.frame._on_fetch_miniapp()
        submit.assert_not_called()
        self.assertEqual(self.frame.status_var.get(), "请先登录")

    def test_duplicate_clicks_are_suppressed_and_old_callbacks_ignore_account_switch(self):
        with patch.object(self.app.async_runner, "submit_progress") as submit:
            self.frame._on_fetch_miniapp()
            self.frame._on_fetch_miniapp()
        submit.assert_called_once()
        _work, success, failure, progress = submit.call_args.args
        self.frame._on_logged_out()
        progress("old progress")
        success(snapshot())
        failure(RuntimeError(SECRET))
        self.assertIsNone(self.frame._miniapp_snapshot)
        self.assertFalse(self.frame.miniapp_pay_tree.get_children())
        self.assertNotIn("old progress", self.frame.miniapp_status_var.get())

    def test_exception_message_with_secret_never_reaches_ui(self):
        with patch.object(self.app.async_runner, "submit_progress") as submit:
            self.frame._on_fetch_miniapp()
        submit.call_args.args[2](RuntimeError(SECRET))
        self.assertNotIn(SECRET, self.frame.miniapp_status_var.get())
        self.assertNotIn(SECRET, self.frame.status_var.get())
        self.assertFalse(self.frame._miniapp_busy)

    def test_real_worker_runs_off_main_thread_callbacks_return_to_main(self):
        main_thread = threading.get_ident()
        worker_ids = []
        ui_ids = []
        self.frame.miniapp_status_var.trace_add("write", lambda *_: ui_ids.append(threading.get_ident()))
        client = self.app.get_client()

        def load(progress):
            worker_ids.append(threading.get_ident())
            progress("offline-progress")
            return snapshot()

        with patch.object(client, "get_miniapp_configuration", side_effect=load):
            self.frame._on_fetch_miniapp()
            deadline = time.monotonic() + 3
            while self.frame._miniapp_busy and time.monotonic() < deadline:
                self.app.update()
                threading.Event().wait(0.01)
        self.assertFalse(self.frame._miniapp_busy)
        self.assertTrue(worker_ids)
        self.assertTrue(all(i != main_thread for i in worker_ids))
        self.assertTrue(all(i == main_thread for i in ui_ids))
        self.assertEqual(len(self.frame._miniapp_snapshot.payments), 1)
        self.assertFalse(self.app.winfo_ismapped())
        self.app.async_runner.stop()


if __name__ == "__main__":
    unittest.main()
