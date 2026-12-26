"""Real Tk event-loop checks for slow IO-like work and cooperative cancellation."""
from __future__ import annotations

import json
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock

import main
from taste_batch import TasteBatchService, TasteGroup, TasteOption
from taste_group_create import TasteGroupCreateService, TasteGroupDraft, TasteOptionDraft


class IoResponsivenessTests(unittest.TestCase):
    """Ensure simulated slow IO runs away from Tk and can be invalidated."""

    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.runner = main.AsyncRunner(self.root)
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        self.runner.stop()
        self.root.destroy()

    def _pump_until(self, event: threading.Event, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        while not event.is_set() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.002)

    def test_taste_group_create_write_and_readback_run_off_tk_thread(self) -> None:
        heartbeat = threading.Event()
        completed = threading.Event()
        callback_thread: list[int] = []
        main_thread = threading.get_ident()
        self.root.after(20, heartbeat.set)
        client = Mock()
        client.account_origin = "https://beta321.pospal.cn"
        client._raise_if_cancelled.return_value = None

        def slow_request(*_args, **_kwargs):
            time.sleep(0.08)
            response = Mock(status_code=200, url=client.account_origin + "/Product/Tastes")
            if slow_request.calls == 0:
                payload = {"successed": True, "syncStores": []}
            else:
                payload = {"successed": True, "productTasteGroups": [{
                    "uid": "new", "packageName": "group",
                    "productAttributes": [{"uid": "taste", "attributeName": "taste"}],
                }]}
            slow_request.calls += 1
            response.content = json.dumps(payload).encode("utf-8")
            return response

        slow_request.calls = 0
        client._request.side_effect = slow_request
        draft = TasteGroupDraft("group", "single", False, "", "", "",
                                (TasteOptionDraft("taste", "0", "1", "1", "0"),))

        def on_done(_value: str) -> None:
            callback_thread.append(threading.get_ident())
            completed.set()

        self.runner.submit(lambda: TasteGroupCreateService(client).create("store", draft), on_done)
        self._pump_until(heartbeat)
        self.assertTrue(heartbeat.is_set(), "slow create IO blocked Tk heartbeat")
        self._pump_until(completed)
        self.assertTrue(completed.is_set(), "create write/readback did not finish")
        self.assertEqual(callback_thread, [main_thread], "UI callback did not return to Tk thread")
        self.assertEqual(slow_request.calls, 2)

    def test_slow_io_keeps_tk_heartbeat_and_returns_on_main_thread(self) -> None:
        heartbeat = threading.Event()
        result = threading.Event()
        callback_thread: list[int] = []
        main_thread = threading.get_ident()
        self.root.after(20, heartbeat.set)

        def slow_io() -> str:
            time.sleep(0.2)
            return "loaded"

        def on_result(value: str) -> None:
            callback_thread.append(threading.get_ident())
            self.assertEqual(value, "loaded")
            result.set()

        started = time.perf_counter()
        self.runner.submit(slow_io, on_result)
        self._pump_until(heartbeat, 0.15)
        self.assertTrue(heartbeat.is_set(), "slow IO blocked the Tk event loop")
        self.assertLess(time.perf_counter() - started, 0.15)
        self._pump_until(result, 1.0)
        self.assertTrue(result.is_set())
        self.assertEqual(callback_thread, [main_thread])

    def test_taste_batch_slow_network_read_keeps_tk_heartbeat(self) -> None:
        heartbeat = threading.Event()
        result = threading.Event()
        callback_thread: list[int] = []
        main_thread = threading.get_ident()
        response = Mock(status_code=200, url="https://beta321.pospal.cn/Product/LoadStoreProductTasteGroups")
        response.content = b'{"successed":true,"productTasteGroups":[]}'
        client = Mock()
        client.account_origin = "https://beta321.pospal.cn"
        def slow_request(*_args, **_kwargs):
            time.sleep(0.2)
            return response
        client._request.side_effect = slow_request
        service = TasteBatchService(client)
        self.root.after(20, heartbeat.set)

        def on_result(groups) -> None:
            callback_thread.append(threading.get_ident())
            self.assertEqual(groups, ())
            result.set()

        started = time.perf_counter()
        self.runner.submit(lambda: service.load_taste_groups("store-1"), on_result)
        self._pump_until(heartbeat, 0.15)
        self.assertTrue(heartbeat.is_set(), "taste batch network read blocked Tk")
        self.assertLess(time.perf_counter() - started, 0.15)
        self._pump_until(result, 1.0)
        self.assertTrue(result.is_set())
        self.assertEqual(callback_thread, [main_thread])

    def test_slow_taste_edit_read_keeps_tk_heartbeat(self) -> None:
        heartbeat = threading.Event()
        completed = threading.Event()
        main_thread = threading.get_ident()
        callback_threads: list[int] = []
        client = Mock(account_origin="https://beta321.pospal.cn")
        client._raise_if_cancelled.return_value = None
        response = Mock(status_code=200)
        response.content = json.dumps({"successed": True, "package": {
            "uid": "pkg-1", "userId": "store-1", "packageName": "group",
            "productAttributes": []}}).encode()

        def slow_request(*_args, **_kwargs):
            time.sleep(0.2)
            return response

        client._request.side_effect = slow_request
        service = TasteGroupCreateService(client)
        self.root.after(20, heartbeat.set)
        self.runner.submit(lambda: service.load_package("store-1", "pkg-1"),
                           lambda package: (callback_threads.append(threading.get_ident()), completed.set()))
        self._pump_until(heartbeat, 0.15)
        self.assertTrue(heartbeat.is_set(), "taste edit read blocked Tk")
        self._pump_until(completed, 1.0)
        self.assertTrue(completed.is_set())
        self.assertEqual(callback_threads, [main_thread])

    def test_slow_taste_write_keeps_tk_heartbeat(self) -> None:
        heartbeat = threading.Event()
        result = threading.Event()
        client = Mock()
        client.account_origin = "https://beta321.pospal.cn"
        response = Mock(status_code=200, url=client.account_origin + "/Product/ProductBatchUpdateTaste")
        response.content = b'{"successed":true}'
        def slow_request(*_args, **_kwargs):
            time.sleep(0.2)
            return response
        client._request.side_effect = slow_request
        service = TasteBatchService(client)
        groups = (TasteGroup("g1", "sweetness", (TasteOption("o1", "none"),)),)
        self.root.after(20, heartbeat.set)
        self.runner.submit(lambda: service.save("store-1", False, ["u1"], "1", groups,
                                                {"g1": {"o1"}}, {}),
                           lambda _value: result.set())
        started = time.perf_counter()
        self._pump_until(heartbeat, 0.15)
        self.assertTrue(heartbeat.is_set(), "taste write blocked Tk")
        self.assertLess(time.perf_counter() - started, 0.15)
        self._pump_until(result, 1.0)
        self.assertTrue(result.is_set())
        client._request.assert_called_once()

    def test_cancel_suppresses_slow_io_result(self) -> None:
        started = threading.Event()
        release = threading.Event()
        result = threading.Event()

        def slow_io() -> str:
            started.set()
            release.wait(1.0)
            return "must-not-update"

        self.runner.submit(slow_io, lambda _value: result.set())
        self.assertTrue(started.wait(1.0))
        self.runner.cancel_all()
        release.set()
        deadline = time.monotonic() + 0.3
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.002)
        self.assertFalse(result.is_set(), "cancelled IO updated the UI")


if __name__ == "__main__":
    unittest.main()
