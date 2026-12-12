"""Viewport-only marketing operation links; no per-record native button widgets."""
from __future__ import annotations

import tkinter as tk
from typing import Any, Callable

from marketing_actions import MarketingAction
from report_table_ui import ReportTable


class MarketingTable(ReportTable):
    """Draw only known actions and dispatch the exact visible record/control."""

    def __init__(self, master: tk.Misc, command: Callable, **kwargs: Any) -> None:
        self._actions: dict[str, tuple[MarketingAction, ...]] = {}
        self._hits: list[tuple[float, float, float, float, str, MarketingAction]] = []
        self._context_menu: tk.Menu | None = None
        self._command = command
        super().__init__(master, **kwargs)
        self.bind('<Button-3>', self._menu)
        self.bind('<Return>', self._keyboard)

    def set_actions(self, iid: str, actions: tuple[MarketingAction, ...]) -> None:
        self._actions[iid] = actions
        self._schedule()

    def delete(self, *items: str) -> None:
        if self._context_menu is not None:
            self._context_menu.destroy()
            self._context_menu = None
        for iid in items:
            self._actions.pop(iid, None)
        self._hits.clear()
        super().delete(*items)

    def _paint(self) -> None:
        self._hits.clear()
        super()._paint()

    def _paint_cell(self, iid: str, col_index: int, value: str, x: int, y: int,
                    width: int, row_height: int) -> None:
        if self._headings.get(self._columns[col_index]) != '操作':
            return super()._paint_cell(iid, col_index, value, x, y, width, row_height)
        actions = self._actions.get(iid, ())
        if not actions:
            return
        # A sufficiently wide operation column keeps official links on one line.
        position = x + round(10 * self._scale)
        center = y + row_height / 2
        if center - self._line / 2 < self.canvasy(0) + self._header_height:
            return
        for action in actions:
            length = self._font.measure(action.label)
            if position + length > x + width:
                break
            self.create_text(position, center, text=action.label, anchor='w', font=self._font,
                             fill='#d04444' if action.control in {'btnDeleteRule', 'deleteGroup'} else '#337ab7')
            self._hits.append((position, center - self._line / 2,
                               position + length, center + self._line / 2, iid, action))
            position += length + round(16 * self._scale)

    def _hit(self, event: tk.Event) -> tuple[str, MarketingAction] | None:
        if event.y < self._header_height:
            return None
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        for left, top, right, bottom, iid, action in self._hits:
            if (left <= x <= right and top <= y <= bottom and iid in self._rows
                    and self.identify_row(event.y) == iid):
                return iid, action
        return None

    def _click(self, event: tk.Event) -> None:
        super()._click(event)
        hit = self._hit(event)
        if hit:
            self._command(*hit)

    def _motion(self, event: tk.Event | None) -> None:
        super()._motion(event)
        self.configure(cursor='hand2' if event and self._hit(event) else '')

    def _menu(self, event: tk.Event) -> None:
        iid = self.identify_row(event.y)
        if not iid:
            return
        self.selection_set(iid)
        actions = self._actions.get(iid, ())
        if not actions:
            return
        if self._context_menu is not None:
            self._context_menu.destroy()
        menu = self._context_menu = tk.Menu(self, tearoff=False)
        for action in actions:
            menu.add_command(label=action.label, command=lambda a=action: self._invoke_menu(iid, a))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            # tk_popup returns before selection. Keep Tcl callbacks alive until
            # the next popup or owner destruction, otherwise Edit never fires.

    def _invoke_menu(self, iid: str, action: MarketingAction) -> None:
        """Discard stale popup selections after query/account changes."""
        if iid in self._rows and action in self._actions.get(iid, ()):
            self._command(iid, action)

    def _keyboard(self, _event: tk.Event) -> str:
        selected = self.selection()
        actions = self._actions.get(selected[0], ()) if selected else ()
        # Enter opens the first non-destructive entry, never a delete confirmation.
        if actions and actions[0].control not in {'btnDeleteRule', 'deleteGroup'}:
            self._command(selected[0], actions[0])
        return 'break'
