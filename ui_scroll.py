"""Shared mouse-wheel routing for every Tk window in the application."""
from __future__ import annotations

import tkinter as tk
from typing import Any


def wheel_units(event: Any) -> int:
    """Return Tk scrolling units for Windows/macOS wheel and X11 buttons."""
    delta = int(getattr(event, "delta", 0) or 0)
    if delta:
        return -max(1, abs(delta) // 120 * 3) if delta > 0 else max(1, abs(delta) // 120 * 3)
    num = int(getattr(event, "num", 0) or 0)
    if num == 4:
        return -3
    if num == 5:
        return 3
    return 0


def _as_widget(root: tk.Misc, path: str) -> tk.Misc | None:
    try:
        return root.nametowidget(path)
    except (KeyError, tk.TclError, AttributeError):
        return None


def _scrollable(widget: tk.Misc) -> bool:
    """A widget is scrollable only when it has content outside its viewport."""
    if not callable(getattr(widget, "yview_scroll", None)) or not callable(getattr(widget, "yview", None)):
        return False
    try:
        first, last = widget.yview()
        return float(first) > 0.0001 or float(last) < 0.9999
    except (tk.TclError, TypeError, ValueError):
        return False


def _ancestors(widget: tk.Misc):
    current: tk.Misc | None = widget
    while current is not None:
        yield current
        try:
            parent_path = current.winfo_parent()
        except (tk.TclError, AttributeError):
            return
        if not parent_path or parent_path == str(current):
            return
        current = _as_widget(widget._root(), parent_path)


def route_wheel(event: Any) -> str | None:
    """Scroll the nearest active canvas/tree/text/list widget without focus stealing."""
    units = wheel_units(event)
    if not units:
        return None
    widget = getattr(event, "widget", None)
    if not isinstance(widget, tk.Misc):
        return None
    for candidate in _ancestors(widget):
        if _scrollable(candidate):
            try:
                candidate.yview_scroll(units, "units")
            except tk.TclError:
                return None
            return "break"
    return None


def install_mousewheel_support(root: tk.Misc) -> None:
    """Install one application-wide handler; child windows inherit the bind tag."""
    if getattr(root, "_pospal_mousewheel_installed", False):
        return
    root._pospal_mousewheel_installed = True
    root.bind_all("<MouseWheel>", route_wheel, add="+")
    root.bind_all("<Button-4>", route_wheel, add="+")
    root.bind_all("<Button-5>", route_wheel, add="+")


class ScrollViewport(tk.Frame):
    """Keep geometry local: oversized content scrolls instead of resizing ancestors."""

    def __init__(self, master: tk.Misc, *, height: int = 1, stretch: bool = True, min_content_height: int = 0) -> None:
        from tkinter import ttk
        super().__init__(master, borderwidth=0, highlightthickness=0, height=height)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, height=height, highlightthickness=0, borderwidth=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.bar.grid(row=0, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self.bar.set)
        self.body = ttk.Frame(self.canvas)
        self.item = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.min_content_height = min_content_height
        self.stretch = stretch
        self._last_layout = None
        self.canvas.bind("<Configure>", self._layout)
        self.body.bind("<Configure>", self._content_changed)

    def _content_changed(self, _event: object = None) -> None:
        self._layout()

    def _layout(self, _event: object = None) -> None:
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        wanted = self.min_content_height or self.body.winfo_reqheight()
        layout = (max(1, width), max(height, wanted))
        if layout != self._last_layout:
            self._last_layout = layout
            self.canvas.itemconfigure(self.item, width=layout[0], height=layout[1] if self.stretch else 0)
            self.canvas.configure(scrollregion=(0, 0, *layout))
        if wanted <= height and self.canvas.yview()[0] > 0:
            self.canvas.yview_moveto(0)
