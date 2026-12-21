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
        releases=[] if empty else [release_row({"miniAppId": "wx-offline-test", "appType": 1})],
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

    def test_new_tab_is_to_the_right_of_promotions_and_scrollbars_are_independent(self):
        tabs = self.frame.catalog_pane.tabs()
        self.assertEqual([self.frame.catalog_pane.tab(t, "text") for t in tabs][2:4], ["促销活动", "小程序装修"])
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
                event = SimpleNamespace(widget=tree, x=10, y=30)
                self.assertTrue(tree.bind("<Button-1>"))
                with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="0"):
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
            with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="0"):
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
            event = SimpleNamespace(widget=tree, x=10, y=30)
            with patch.object(tree, "identify_region", return_value="cell"), patch.object(tree, "identify_row", return_value="empty"):
                self.frame._miniapp_toggle_selection(event)
                self.frame._miniapp_open_row(event, lambda: self.fail("placeholder opened detail"))
            self.assertFalse(tree.selection())

    def test_release_dialog_is_readonly_and_never_calls_publish(self):
        self.frame._miniapp_snapshot = data = snapshot()
        self.frame._render_miniapp(data)
        self.frame.miniapp_release_tree.selection_set("0")
        with patch.object(self.frame, "_place_child_window", side_effect=lambda w, *_: w.withdraw()) as place:
            with patch.object(self.app.async_runner, "submit") as submit:
                self.frame._show_miniapp_release()
        place.assert_called_once()
        submit.assert_not_called()
        labels = [w.cget("text") for w in self.frame._miniapp_windows[-1].winfo_children()[0].winfo_children() if isinstance(w, ttk.Label)]
        self.assertTrue(any("\u4ec5\u8bfb\u53d6" in label for label in labels))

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
        self.assertEqual(len(scheduled), 1)
        self.assertGreaterEqual(scheduled[0][0], 4900)
        self.assertLessEqual(scheduled[0][0], 5000)
        self.assertIn("\u0035\u79d2\u81ea\u52a8\u5237\u65b0", self.frame.miniapp_status_var.get())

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
        scheduled = []
        self.frame._miniapp_poll_busy = True
        with patch.object(self.frame, "after", side_effect=lambda delay, callback: scheduled.append((delay, callback)) or "poll-next"), \
                patch.object(self.app.async_runner, "submit") as submit:
            self.frame._poll_miniapp_releases(token)
        submit.assert_not_called()
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][0], 5000)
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
