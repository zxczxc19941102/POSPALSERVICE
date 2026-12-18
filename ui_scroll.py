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
