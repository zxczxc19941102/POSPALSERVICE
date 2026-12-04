# -*- coding: utf-8 -*-
"""Global stop button and callback cancellation coverage."""
import threading
import time
import unittest
from unittest.mock import patch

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
        runner.stop()


class MainFrameGlobalStopTests(unittest.TestCase):
    def test_stop_button_invalidates_ui_work_and_disables_catalog_actions(self):
        with patch.object(main, "load_config", return_value={}):
            app = main.App(silent_smoke=True)
        self.addCleanup(app.destroy)
        frame = app.main_frame
        frame._logged_in = True
        frame._busy = True
        frame._catalog_busy.add("products")
        frame._product_total_token = object()

        frame._stop_all_operations()

        self.assertTrue(frame._global_stopped)
        self.assertFalse(frame._busy)
        self.assertIsNone(frame._product_total_token)
        self.assertEqual(frame._catalog_busy, set())
        self.assertEqual(str(frame.stop_all_btn.cget("state")), "normal")
        self.assertEqual(str(frame.login_bar.refresh_btn.cget("state")), "normal")
        self.assertEqual(str(frame.product_fetch_btn.cget("state")), "disabled")
        self.assertIn("\u5df2\u505c\u6b62\u5168\u90e8\u64cd\u4f5c", frame.status_var.get())


    def test_refresh_stays_enabled_but_does_not_start_work_after_stop(self):
        with patch.object(main, "load_config", return_value={}):
            app = main.App(silent_smoke=True)
        self.addCleanup(app.destroy)
        frame = app.main_frame
        frame._logged_in = True
        frame._stop_all_operations()
        with patch.object(app.async_runner, "submit") as submit:
            frame._on_refresh()
        submit.assert_not_called()
        self.assertEqual(str(frame.login_bar.refresh_btn.cget("state")), "normal")
        self.assertIn("\u8bf7\u91cd\u65b0\u767b\u5f55\u540e\u7ee7\u7eed", frame.status_var.get())


if __name__ == "__main__":
    unittest.main()
