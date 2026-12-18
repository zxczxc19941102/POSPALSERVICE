"""Small local Tk calendar; no network, filesystem, browser or extra dependency."""
from __future__ import annotations

import calendar
from datetime import date
import tkinter as tk
from tkinter import ttk
from typing import Callable


class DateInput(ttk.Frame):
    """ISO date entry and bounded calendar with an owner-managed popup lifecycle."""

    def __init__(self, master: tk.Misc, variable: tk.StringVar, minimum: str = "", maximum: str = "",
                 on_open: Callable | None = None, on_close: Callable | None = None) -> None:
        super().__init__(master)
        self.variable = variable
        self.minimum = date.fromisoformat(minimum) if minimum else date(1900, 1, 1)
        self.maximum = date.fromisoformat(maximum) if maximum else date(9999, 12, 31)
        self.on_open, self.on_close = on_open, on_close
        self.popup: tk.Toplevel | None = None
        self.disabled = False
        self.columnconfigure(0, weight=1)
        self.entry = ttk.Entry(self, textvariable=variable)
        self.entry.grid(row=0, column=0, sticky="ew")
        self.button = ttk.Button(self, text="选择日期", command=self.open_calendar, width=9)
        self.button.grid(row=0, column=1, padx=(4, 0))
        self.bind("<Destroy>", self._destroyed, add="+")

    def _destroyed(self, event: tk.Event) -> None:
        if event.widget is self:
            self.close_calendar()

    def configure(self, cnf: dict | None = None, **kwargs):
        options = dict(cnf or {}, **kwargs)
        state = options.pop("state", None)
        if state is not None:
            self.disabled = state == "disabled"
            self.entry.configure(state=state)
            self.button.configure(state="disabled" if self.disabled else "normal")
            if self.disabled:
                self.close_calendar()
        return super().configure(**options) if options or state is None else None

    config = configure

    def set_invalid(self, invalid: bool) -> None:
        self.entry.configure(style="Invalid.TEntry" if invalid else "TEntry")

    def close_calendar(self) -> None:
        popup, self.popup = self.popup, None
        if popup is not None:
            if self.on_close:
                self.on_close(popup)
            try:
                popup.destroy()
            except tk.TclError:
                pass

    def select_day(self, year: int, month: int, day: int) -> None:
        chosen = date(year, month, day)
        if not self.disabled and self.minimum <= chosen <= self.maximum:
            self.variable.set(chosen.isoformat())
            self.close_calendar()

    def open_calendar(self) -> None:
        if self.disabled or self.popup is not None:
            return
        popup = self.popup = tk.Toplevel(self)
        popup.title("选择日期")
        popup.transient(self.winfo_toplevel())
        popup.resizable(False, False)
        x, y = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height()
        popup.geometry(f"+{max(0, min(x, self.winfo_screenwidth() - 330))}+{max(0, min(y, self.winfo_screenheight() - 310))}")
        popup.protocol("WM_DELETE_WINDOW", self.close_calendar)
        popup.bind("<Escape>", lambda _e: (self.close_calendar(), "break")[1])
        if self.on_open:
            self.on_open(popup)
        try:
            initial = date.fromisoformat(self.variable.get())
        except ValueError:
            initial = date.today()
        initial = max(self.minimum, min(initial, self.maximum))
        header = ttk.Frame(popup, padding=8)
        header.pack(fill="x")
        self.year = tk.StringVar(master=popup, value=str(initial.year))
        self.month = tk.StringVar(master=popup, value=f"{initial.month:02d}")
        # Numeric year avoids materializing thousands of combobox options.
        year_input = ttk.Spinbox(header, from_=self.minimum.year, to=self.maximum.year,
                                textvariable=self.year, width=6, command=self.render_calendar)
        year_input.pack(side="left", padx=4)
        year_input.bind("<Return>", lambda _e: self.render_calendar())
        year_input.bind("<FocusOut>", lambda _e: self.render_calendar())
        month_input = ttk.Combobox(header, textvariable=self.month, state="readonly", width=4,
                                  values=[f"{m:02d}" for m in range(1, 13)])
        month_input.pack(side="left", padx=4)
        month_input.bind("<<ComboboxSelected>>", lambda _e: self.render_calendar())
        ttk.Button(header, text="取消", command=self.close_calendar).pack(side="right")
        self.days = ttk.Frame(popup, padding=8)
        self.days.pack()
        self.render_calendar()

    def render_calendar(self) -> None:
        if self.popup is None:
            return
        try:
            year, month = int(self.year.get()), int(self.month.get())
            if not self.minimum.year <= year <= self.maximum.year or not 1 <= month <= 12:
                return
        except ValueError:
            return
        for child in self.days.winfo_children():
            child.destroy()
        for column, text in enumerate("一二三四五六日"):
            ttk.Label(self.days, text=text, anchor="center", width=4).grid(row=0, column=column)
        for row, week in enumerate(calendar.monthcalendar(year, month), start=1):
            for column, day in enumerate(week):
                if day:
                    enabled = self.minimum <= date(year, month, day) <= self.maximum
                    ttk.Button(self.days, text=str(day), width=3,
                               state="normal" if enabled else "disabled",
                               command=lambda d=day: self.select_day(year, month, d)).grid(row=row, column=column, padx=1, pady=1)
