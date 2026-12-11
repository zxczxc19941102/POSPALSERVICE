"""Real Tk event-loop checks for slow IO-like work and cooperative cancellation."""
from __future__ import annotations

import threading
import time
import tkinter as tk
import unittest

import main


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
