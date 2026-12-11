"""Silent real-Tk checks for width-driven marketing filter wrapping."""
from __future__ import annotations

import os
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

import main
from marketing import PAGES
from marketing_ui import MarketingFilterBar
from ui_themes import PALETTES


@unittest.skipUnless(os.environ.get("POSPAL_TEST_DESKTOP"), "requires isolated Windows desktop")
class MarketingFilterLayoutTests(unittest.TestCase):
    """Exercise actual mapped controls without displaying them on the user's desktop."""

    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.errors: list = []
        self.app.report_callback_exception = lambda *args: self.errors.append(args)
        self.app.deiconify()
        self.frame = self.app.main_frame
        self.frame.pack_forget()
        self.frame.place(x=0, y=0, width=1600, height=800)
        self.frame.catalog_pane.select(self.frame.marketing_pane.master)
        self.app.geometry("1600x800")
        self.app.update()
        self.addCleanup(self.close)

    def close(self) -> None:
        for job in self.app.tk.call("after", "info"):
            self.app.after_cancel(job)
        self.app._on_close()
        self.assertEqual(self.errors, [])

    def show(self, kind: str, width: int) -> MarketingFilterBar:
        self.frame.marketing_pane.select(list(PAGES).index(kind))
        self.frame.place_configure(width=width)
        self.app.geometry(f"{width}x800")
        self.app.update()
        return self.frame._marketing_widgets[kind]["toolbar"]

    def assert_layout(self, bar: MarketingFilterBar) -> int:
        """Verify minimal greedy rows, intact field pairs, containment and stable gaps."""
        self.assertIsInstance(bar, MarketingFilterBar)
        x, row_top, row_height, row_count = 0, 0, 0, 1
        for item in bar._items:
            width, height = item.winfo_reqwidth(), item.winfo_reqheight()
            self.assertLessEqual(width, bar.winfo_width())
            if x and x + bar.GAP + width > bar.winfo_width():
                row_top += row_height + bar.ROW_GAP
                x, row_height = 0, 0
                row_count += 1
            if x:
                x += bar.GAP
            self.assertEqual(item.winfo_x(), x)
            self.assertGreaterEqual(item.winfo_y(), row_top)
            self.assertTrue(item.winfo_ismapped())
            self.assertEqual(item.winfo_width(), width)
            self.assertLessEqual(item.winfo_x() + item.winfo_width(), bar.winfo_width())
            self.assertLessEqual(item.winfo_y() + item.winfo_height(), bar.winfo_height())
            row_height = max(row_height, height)
            children = item.winfo_children() if isinstance(item, ttk.Frame) else []
            for child in children:
                self.assertGreaterEqual(child.winfo_x(), 0)
                self.assertLessEqual(child.winfo_x() + child.winfo_width(), item.winfo_width())
            x += width
        self.assertEqual(bar.winfo_height(), max(28, row_top + row_height))
        return row_count

    def test_coupon_is_one_row_if_it_fits_and_wraps_only_when_needed(self) -> None:
        wide = self.show("coupon", 1600)
        self.assertEqual(self.assert_layout(wide), 1)
        single_height = wide.winfo_height()
        narrow = self.show("coupon", 960)
        required = sum(item.winfo_reqwidth() for item in narrow._items) + narrow.GAP * (len(narrow._items) - 1)
        rows = self.assert_layout(narrow)
        self.assertEqual(rows > 1, required > narrow.winfo_width())
        wide = self.show("coupon", 1600)
        self.assertEqual(self.assert_layout(wide), 1)
        self.assertEqual(wide.winfo_height(), single_height)

    def test_all_seven_modules_and_every_theme_fit_wide_and_minimum_windows(self) -> None:
        for theme in PALETTES:
            self.app.theme_manager.apply(theme)
            for kind in PAGES:
                for width in (1600, 960):
                    with self.subTest(theme=theme, kind=kind, width=width):
                        bar = self.show(kind, width)
                        self.assert_layout(bar)
                        self.assertGreater(self.frame._marketing_widgets[kind]["tree"].winfo_height(), 60)

    def test_entry_values_choices_and_return_binding_survive_repeated_reflow(self) -> None:
        widgets = self.frame._marketing_widgets["prepaid"]
        originals = dict(widgets["filters"])
        values = {"keyword": "test", "begin": "2026-12-01", "end": "2026-12-11", "card_number": "000123"}
        for key, value in values.items():
            originals[key].set(value)
        original_button = widgets["button"]
        original_command = original_button.cget("command")
        for width in (960, 1600, 1100, 960, 1600):
            self.assert_layout(self.show("prepaid", width))
        self.assertIs(original_button, widgets["button"])
        self.assertEqual(widgets["button"].cget("command"), original_command)
        for key, variable in originals.items():
            self.assertIs(widgets["filters"][key], variable)
            self.assertEqual(variable.get(), values[key])
        entries = [child for group in widgets["toolbar"]._items
                   for child in group.winfo_children() if isinstance(child, ttk.Entry) and not isinstance(child, ttk.Combobox)]
        self.assertEqual(len(entries), 4)
        self.assertTrue(all(entry.bind("<Return>") for entry in entries))

    def test_boundary_width_has_no_unnecessary_row_and_resize_requests_are_coalesced(self) -> None:
        bar = self.show("coupon", 1600)
        required = sum(item.winfo_reqwidth() for item in bar._items) + bar.GAP * (len(bar._items) - 1)
        page = bar.master
        saved = page.grid_info()
        page.grid_remove()
        page.place(x=0, y=0, width=required + 16, height=400)
        self.app.update()
        self.assertEqual(bar.winfo_width(), required)
        self.assertEqual(self.assert_layout(bar), 1)
        page.place_configure(width=required + 15)
        self.app.update()
        self.assertEqual(bar.winfo_width(), required - 1)
        self.assertEqual(self.assert_layout(bar), 2)
        with patch.object(bar, "_layout_items", wraps=bar._layout_items) as layout:
            for _ in range(100):
                bar._schedule_layout()
            self.app.update()
            self.assertEqual(layout.call_count, 1)
        page.place_forget()
        page.grid(**saved)

    def test_resize_is_nonblocking_and_leaves_no_callback_after_destroy(self) -> None:
        bar = self.show("coupon", 960)
        # Isolate the filter bar's resize path from unrelated account/report redraws.
        bar.grid_remove()
        bar.place(x=0, y=0, width=900, height=100)
        self.app.update()
        ticks: list[float] = []
        jobs: list[str] = []
        running = True

        def beat() -> None:
            ticks.append(time.monotonic())
            if running:
                jobs[:] = [self.app.after(10, beat)]

        def resize(index: int = 0) -> None:
            if index < 20:
                bar.place_configure(width=900 if index % 2 else 1400)
                jobs.append(self.app.after(15, resize, index + 1))

        beat()
        resize()
        deadline = time.monotonic() + .5
        try:
            while time.monotonic() < deadline:
                self.app.update()
                time.sleep(.002)
            self.assertGreater(len(ticks), 3)
            gap = max(b - a for a, b in zip(ticks, ticks[1:]))
            self.assertLess(gap, .15)
            print(f"Marketing filter resize: heartbeat max gap={gap:.3f}s")
        finally:
            running = False
            for job in jobs:
                self.app.after_cancel(job)
        bar._schedule_layout()
        pending = bar._layout_job
        bar.destroy()
        self.assertNotIn(pending, self.app.tk.call("after", "info"))
        self.app.update()


if __name__ == "__main__":
    unittest.main()
