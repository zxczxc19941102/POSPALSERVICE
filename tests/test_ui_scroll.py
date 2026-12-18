"""Silent Tk regression tests for app-wide wheel routing."""
from __future__ import annotations

from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest

from ui_scroll import install_mousewheel_support, route_wheel, wheel_units


class WheelUnitTests(unittest.TestCase):
    def test_windows_deltas_and_x11_buttons_map_to_three_lines(self) -> None:
        self.assertEqual(wheel_units(SimpleNamespace(delta=120)), -3)
        self.assertEqual(wheel_units(SimpleNamespace(delta=-120)), 3)
        self.assertEqual(wheel_units(SimpleNamespace(delta=240)), -6)
        self.assertEqual(wheel_units(SimpleNamespace(delta=0, num=4)), -3)
        self.assertEqual(wheel_units(SimpleNamespace(delta=0, num=5)), 3)
        self.assertEqual(wheel_units(SimpleNamespace(delta=0, num=2)), 0)


class TkWheelRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.geometry('360x240')
        install_mousewheel_support(self.root)
        self.outer = tk.Canvas(self.root, width=320, height=180)
        self.outer.pack()
        self.body = ttk.Frame(self.outer)
        self.outer.create_window(0, 0, anchor='nw', window=self.body)
        for index in range(40):
            ttk.Label(self.body, text=f'row {index}').pack()
        self.body.update_idletasks()
        self.outer.configure(scrollregion=self.outer.bbox('all'))
        self.root.update_idletasks()
        self.root.update()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_wheel_from_nested_child_scrolls_nearest_canvas(self) -> None:
        self.outer.yview = lambda: (0.0, 0.5)
        moved = []
        self.outer.yview_scroll = lambda units, mode: moved.append((units, mode))
        before = self.outer.yview()
        result = route_wheel(SimpleNamespace(widget=self.body, delta=-120))
        self.assertEqual(result, 'break')
        self.assertEqual(moved, [(3, 'units')])

    def test_wheel_from_nested_toplevel_descendant_routes_to_its_canvas(self) -> None:
        popup = tk.Toplevel(self.root)
        canvas = tk.Canvas(popup, width=100, height=60)
        canvas.pack()
        content = ttk.Frame(canvas)
        canvas.create_window(0, 0, anchor='nw', window=content)
        for index in range(30):
            ttk.Label(content, text=str(index)).pack()
        content.update_idletasks()
        canvas.configure(scrollregion=canvas.bbox('all'))
        popup.update_idletasks()
        child = ttk.Label(content, text='wheel target')
        child.pack()
        child.update_idletasks()
        popup.update_idletasks()
        canvas.yview = lambda: (0.0, 0.5)
        moved = []
        canvas.yview_scroll = lambda units, mode: moved.append((units, mode))
        result = route_wheel(SimpleNamespace(widget=child, delta=-120))
        self.assertEqual(result, 'break')
        self.assertEqual(moved, [(3, 'units')])

    def test_scrollable_treeview_receives_wheel_directly(self) -> None:
        tree = ttk.Treeview(self.root, height=4)
        tree.pack()
        for index in range(50):
            tree.insert('', 'end', text=str(index))
        tree.update_idletasks()
        tree.yview = lambda: (0.0, 0.5)
        moved = []
        tree.yview_scroll = lambda units, mode: moved.append((units, mode))
        result = route_wheel(SimpleNamespace(widget=tree, delta=-120))
        self.assertEqual(result, 'break')
        self.assertEqual(moved, [(3, 'units')])

    def test_wheel_over_non_scrollable_canvas_falls_through(self) -> None:
        small = tk.Canvas(self.root, width=100, height=60)
        small.pack()
        small.configure(scrollregion=(0, 0, 100, 60))
        self.root.update_idletasks()
        small.yview = lambda: (0.0, 1.0)
        self.assertIsNone(route_wheel(SimpleNamespace(widget=small, delta=-120)))

    def test_mousewheel_and_x11_events_are_bound_globally(self) -> None:
        self.assertTrue(self.root.bind_all('<MouseWheel>'))
        self.assertTrue(self.root.bind_all('<Button-4>'))
        self.assertTrue(self.root.bind_all('<Button-5>'))

    def test_install_is_idempotent(self) -> None:
        original = self.root.bind_all
        calls: list[tuple] = []
        self.root.bind_all = lambda *args, **kwargs: calls.append(args)
        try:
            self.root._pospal_mousewheel_installed = False
            install_mousewheel_support(self.root)
            install_mousewheel_support(self.root)
        finally:
            self.root.bind_all = original
        self.assertEqual(len(calls), 3)


if __name__ == '__main__':
    unittest.main()
