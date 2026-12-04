"""Hidden Tk tests: account isolation, privacy and main-thread configuration UI."""
import threading
import time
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
        self.assertEqual([self.frame.catalog_pane.tab(t, "text") for t in tabs][-2:], ["促销活动", "小程序装修"])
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
        self.assertTrue(any("未调用" in label for label in labels))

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


if __name__ == "__main__":
    unittest.main()
