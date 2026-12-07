# -*- coding: utf-8 -*-
"""Global stop cancels one generation and allows explicit new operations."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

import main


class FakeRoot:
    def __init__(self):
        self.next_id = 0
        self.cancelled = []

    def after(self, _delay, _callback):
        self.next_id += 1
        return self.next_id

    def after_cancel(self, identifier):
        self.cancelled.append(identifier)


class AsyncRunnerStopTests(unittest.TestCase):
    def test_cancel_all_drops_callbacks_from_in_flight_worker(self):
        root = FakeRoot()
        runner = main.AsyncRunner(root)
        self.addCleanup(runner.stop)
        started = threading.Event()
        release = threading.Event()
        received = []

        def target():
            started.set()
            release.wait(2)
            return "late result"

        runner.submit(target, received.append)
        self.assertTrue(started.wait(1))
        runner.cancel_all()
        release.set()
        time.sleep(0.05)
        runner._poll()
        self.assertEqual(received, [])

    def test_poll_discards_old_packet_even_if_it_arrives_after_queue_drain(self):
        runner = main.AsyncRunner(FakeRoot())
        self.addCleanup(runner.stop)
        received = []
        old_generation = runner._generation
        runner.cancel_all()
        runner._q.put((old_generation, received.append, "late packet"))
        runner._q.put((runner._generation, received.append, "new packet"))
        runner._poll()
        self.assertEqual(received, ["new packet"])

    def test_new_work_completes_while_old_worker_is_cancelled(self):
        runner = main.AsyncRunner(FakeRoot())
        self.addCleanup(runner.stop)
        blocked = threading.Event()
        started = threading.Event()
        done = threading.Event()
        received = []

        def old(progress):
            started.set()
            blocked.wait(2)
            progress("old progress")
            return "old result"

        runner.submit_progress(old, received.append, on_progress=received.append)
        self.assertTrue(started.wait(1))
        runner.cancel_all()
        runner.submit(lambda: (done.set(), "new result")[1], received.append)
        self.assertTrue(done.wait(1))
        blocked.set()
        deadline = time.monotonic() + 1
        while not received and time.monotonic() < deadline:
            runner._poll()
            threading.Event().wait(0.01)
        self.assertEqual(received, ["new result"])


class MainFrameGlobalStopTests(unittest.TestCase):
    def setUp(self):
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.reset_client)
        self.addCleanup(self.app.destroy)
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame.info = {"username": "offline-stop-fixture"}

    def test_stop_invalidates_work_but_only_eligible_trial_button_can_be_disabled(self):
        frame = self.frame
        frame._busy = True
        frame._catalog_busy.add("products")
        frame._product_total_token = object()
        frame._miniapp_token = object()
        frame._miniapp_busy = True
        frame._stop_all_operations()
        self.assertFalse(frame._global_stopped)
        self.assertFalse(frame._busy)
        self.assertIsNone(frame._product_total_token)
        self.assertIsNone(frame._miniapp_token)
        self.assertFalse(frame._miniapp_busy)
        self.assertEqual(frame._catalog_busy, set())
        pending = list(frame.winfo_children())
        buttons = []
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if isinstance(widget, (main.ttk.Button, main.tk.Button)):
                buttons.append(widget)
                expected = "disabled" if widget is frame.trial_btn else "normal"
                self.assertEqual(str(widget.cget("state")), expected, str(widget))
        self.assertGreater(len(buttons), 8)
        self.assertIn("已停止当前全部任务", frame.status_var.get())

    def test_stop_restores_trial_state_from_account_bound_backend_eligibility(self):
        cases = (
            (True, "offline-stop-fixture", False, True, "normal"),
            (False, "offline-stop-fixture", False, True, "disabled"),
            (None, "offline-stop-fixture", False, True, "disabled"),
            (True, "other-account", False, True, "disabled"),
            (True, "", False, True, "disabled"),
            (True, "offline-stop-fixture", True, True, "disabled"),
            (True, "offline-stop-fixture", False, False, "disabled"),
        )
        for available, account, attempted, logged_in, expected in cases:
            with self.subTest(available=available, account=account, attempted=attempted, logged_in=logged_in):
                self.frame._logged_in = logged_in
                self.frame.info.update(trial_available=available, trial_account=account)
                self.frame._trial_attempted_accounts.clear()
                if attempted:
                    self.frame._trial_attempted_accounts.add("offline-stop-fixture")
                self.frame._busy = True
                self.frame.trial_btn.configure(state="disabled")
                with patch.object(self.app.async_runner, "submit") as submit:
                    self.frame._stop_all_operations()
                submit.assert_not_called()
                self.assertEqual(str(self.frame.trial_btn.cget("state")), expected)
                self.assertEqual(str(self.frame.stop_all_btn.cget("state")), "normal")
                self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "normal")

    def test_refresh_after_stop_starts_a_new_task(self):
        self.frame._stop_all_operations()
        self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "normal")
        with patch.object(self.app.async_runner, "submit") as submit:
            self.frame._on_refresh()
        submit.assert_called_once()

    def test_miniapp_can_be_requested_immediately_after_stop(self):
        self.frame._stop_all_operations()
        with patch.object(self.app.async_runner, "submit_progress") as submit:
            self.frame.miniapp_fetch_btn.invoke()
        submit.assert_called_once()
        self.assertTrue(self.frame._miniapp_busy)

    def test_stop_preserves_loaded_data_and_search_works(self):
        rows = [{"name": "offline product", "barcode": "001"}]
        self.frame._products = rows[:]
        self.frame._stop_all_operations()
        self.assertEqual(self.frame._products, rows)
        with patch.object(self.frame, "_render_products") as render:
            self.frame._sort_tree("products", "name")
        render.assert_called_once()

    def test_stopped_client_stays_cancelled_and_fresh_client_keeps_login(self):
        old = self.app.get_client()
        old.account_origin = "https://beta82.pospal.cn"
        old.INFO_URL = old.account_origin + "/Setting/Info"
        old.UPDATE_URL = old.account_origin + "/Setting/UpdateStoreInfo"
        old.account_address = old.account_origin + "/Dashboard/Baby"
        old.session.cookies.set("offline-cookie", "not-a-real-cookie", domain=".pospal.cn")
        self.frame._stop_all_operations()
        fresh = self.app.get_client()
        self.assertIsNot(fresh, old)
        self.assertTrue(old._cancel_event.is_set())
        self.assertFalse(fresh._cancel_event.is_set())
        self.assertEqual(fresh.account_origin, old.account_origin)
        self.assertEqual(fresh.account_address, old.account_address)
        self.assertEqual(fresh.session.cookies.get("offline-cookie"), "not-a-real-cookie")
        self.assertIsNot(old.session.cookies, fresh.session.cookies)
        with self.assertRaises(main.OperationCancelled):
            old._request("GET", old.INFO_URL)
        with patch.object(fresh.session, "request", return_value=Mock(status_code=200)) as request:
            fresh._request("GET", fresh.INFO_URL)
        request.assert_called_once()
        self.frame._stop_all_operations()
        self.assertTrue(fresh._cancel_event.is_set())
        self.assertFalse(self.app.get_client()._cancel_event.is_set())

    def test_buttons_enabled_when_logged_out_do_not_bypass_login(self):
        self.frame._logged_in = False
        self.frame._stop_all_operations()
        with patch.object(self.app.async_runner, "submit_progress") as submit:
            self.frame.miniapp_fetch_btn.invoke()
            self.frame.product_fetch_btn.invoke()
        submit.assert_not_called()
        self.assertIn("请先登录", self.frame.status_var.get())


if __name__ == "__main__":
    unittest.main()
