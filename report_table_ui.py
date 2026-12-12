"""A virtualized, read-only table for the website's multiline report cells.

Only the viewport is painted; all requests and HTML parsing belong to workers.
This intentionally does not execute server HTML, scripts, links or write actions.
"""
from __future__ import annotations

from bisect import bisect_right
import tkinter as tk
from tkinter import font as tkfont
from typing import Any

EMPTY_REPORT_TEXT = "未查询到符合条件的记录"


class ReportTable(tk.Canvas):
    """Canvas table with variable row heights and the small Treeview API we use."""

    def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
        kwargs.pop("show", None)
        kwargs.pop("selectmode", None)
        kwargs.pop("height", None)
        super().__init__(master, background="#ffffff", highlightthickness=0,
                         borderwidth=0, takefocus=True, height=180, **kwargs)
        scale = max(1.0, float(self.tk.call("tk", "scaling")) / (96 / 72))
        self._scale = scale
        self._font = tkfont.nametofont("TkDefaultFont", root=self).copy()
        self._font.configure(size=-round(12 * scale))
        # A conservative upper bound avoids a Tcl font roundtrip per numeric
        # cell. Long/multiline/non-numeric values still use exact wrapping.
        self._numeric_chars = frozenset('0123456789-/:. ')
        self._numeric_width = max(self._font.measure(c) for c in self._numeric_chars) + 1
        self._head_font = self._font.copy()
        self._head_font.configure(weight="bold")
        self._line = self._font.metrics("linespace") + round(3 * scale)
        self._header_height = round(38 * scale)
        self._columns: tuple[str, ...] = ()
        self._headings: dict[str, str] = {}
        self._col_options: dict[str, dict] = {}
        self._rows: dict[str, tuple[str, ...]] = {}
        self._order: list[str] = []
        self._row_index: dict[str, int] = {}
        self._cell_options: dict[str, tuple[dict, ...]] = {}
        self._heights: list[int] = []
        self._offsets: list[int] = [self._header_height]
        self._selected: tuple[str, ...] = ()
        self._hover = ""
        self._empty = ""
        self._paint_job: str | None = None
        self._rendered_rows = 0
        self.bind("<Configure>", lambda _e: self._schedule())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda _e: self._motion(None))
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda _e: self.yview_scroll(-3, "units"))
        self.bind("<Button-5>", lambda _e: self.yview_scroll(3, "units"))
        self.bind("<Destroy>", self._destroyed, add="+")
        self.bind("<Up>", lambda _e: self._move(-1))
        self.bind("<Down>", lambda _e: self._move(1))
        super().configure(yscrollincrement=self._line, xscrollincrement=24)

    def configure(self, cnf: Any = None, **kwargs: Any) -> Any:
        """Accept the report caller's column configuration without native widgets."""
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        columns = kwargs.pop("columns", None)
        if columns is not None:
            self._columns = tuple(columns)
            self._headings = {}
            self._col_options = {}
            self._empty = ""
            self._schedule()
        return super().configure(cnf, **kwargs)

    config = configure

    def heading(self, key: str, **kwargs: Any) -> None:
        self._headings[key] = str(kwargs.get("text", ""))
        self._schedule()

    def column(self, key: str, **kwargs: Any) -> None:
        self._col_options[key] = kwargs
        self._schedule()

    def prepare_columns(self) -> None:
        """Wrap long website headings without truncating them or moving filters."""
        lines = max((len(self._wrap(self._headings.get(key, ""), width - round(20*self._scale)))
                     for key, width in zip(self._columns, self._widths())), default=1)
        self._header_height = max(round(38*self._scale), lines*self._line + round(12*self._scale))
        self._offsets = [self._header_height]
        self._wrap_cache.clear()
        self._schedule()

    def insert(self, parent: str, index: str, *, iid: str, values: tuple,
               cell_options: tuple[dict, ...] = ()) -> str:
        """Append one already-formatted row; paint is coalesced across a batch."""
        if iid in self._rows:
            raise ValueError("Duplicate report row")
        self._row_index[iid] = len(self._order)
        self._order.append(iid)
        self._rows[iid] = tuple(str(v) for v in values)
        self._cell_options[iid] = cell_options
        height = self._height_for(values)
        self._heights.append(height)
        self._offsets.append(self._offsets[-1] + height)
        self._schedule()
        return iid

    def delete(self, *items: str) -> None:
        if not items:
            return
        if len(items) == len(self._order) and set(items) == set(self._order):
            self._rows.clear()
            self._order.clear()
            self._cell_options.clear()
        else:
            for iid in items:
                self._rows.pop(iid, None)
                self._cell_options.pop(iid, None)
            self._order = [iid for iid in self._order if iid in self._rows]
        self._row_index = {iid: i for i, iid in enumerate(self._order)}
        self._selected = ()
        self._hover = ""
        self._heights = [self._height_for(self._rows[iid]) for iid in self._order]
        self._offsets = [self._header_height]
        for height in self._heights:
            self._offsets.append(self._offsets[-1] + height)
        self._schedule()

    def get_children(self, item: str = "") -> tuple[str, ...]:
        return tuple(self._order)

    def item(self, iid: str, option: str = "values") -> Any:
        values = self._rows[iid]
        return values if option == "values" else {"values": values}

    def selection(self) -> tuple[str, ...]:
        return self._selected

    def selection_set(self, iid: str) -> None:
        self._selected = (iid,) if iid in self._rows else ()
        self._schedule()

    def identify_row(self, y: int) -> str:
        if y < self._header_height:
            return ""
        index = bisect_right(self._offsets, self.canvasy(y)) - 1
        return self._order[index] if 0 <= index < len(self._order) else ""

    def show_empty(self, text: str = "") -> None:
        """Not a selectable data row, so detail and record counts stay correct."""
        self._empty = text
        self._schedule()

    def yview(self, *args: Any) -> Any:
        result = super().yview(*args)
        if args:
            self._schedule()
        return result

    def xview(self, *args: Any) -> Any:
        result = super().xview(*args)
        if args:
            self._schedule()
        return result

    def yview_scroll(self, number: int, what: str) -> None:
        super().yview_scroll(number, what)
        self._schedule()

    def yview_moveto(self, fraction: float) -> None:
        super().yview_moveto(fraction)
        self._schedule()

    def _widths(self) -> list[int]:
        return [max(40, round(self._col_options.get(key, {}).get("width", 110) * self._scale))
                for key in self._columns]

    def _height_for(self, values: tuple) -> int:
        heights = []
        for value, width in zip(values, self._widths()):
            # Text measurements and wrapping are cached by value and width. Only
            # a page/batch is processed at a time; drawing remains viewport-only.
            lines = self._wrap(str(value), width - round(20 * self._scale))
            heights.append(len(lines) * self._line + round(12 * self._scale))
        return max(round(36 * self._scale), max(heights, default=0))

    def _wrap(self, value: str, width: int) -> tuple[str, ...]:
        if set(value) <= self._numeric_chars and len(value) * self._numeric_width <= width:
            return (value,)
        cache = getattr(self, "_wrap_cache", None)
        if cache is None:
            self._wrap_cache: dict[tuple[str, int], tuple[str, ...]] = {}
            cache = self._wrap_cache
        key = (value, width)
        if key in cache:
            return cache[key]
        output = []
        for paragraph in value.split("\n"):
            rest = paragraph
            while rest and self._font.measure(rest) > width:
                low, high = 1, len(rest)
                while low < high:
                    middle = (low + high + 1) // 2
                    if self._font.measure(rest[:middle]) <= width:
                        low = middle
                    else:
                        high = middle - 1
                # Prefer the start of an ASCII token over breaking 0.00 into
                # separate lines. CJK text may still wrap at each character.
                token_chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_./:%+-"
                boundary = low
                if low < len(rest) and rest[low] in token_chars and rest[low-1] in token_chars:
                    while boundary > 0 and rest[boundary-1] in token_chars:
                        boundary -= 1
                    if boundary > 0:
                        low = boundary
                output.append(rest[:low].rstrip())
                rest = rest[low:].lstrip()
            output.append(rest)
        result = tuple(output)
        # Bound memory for full-stock indexes; cached values contain no credentials.
        if len(cache) > 4096:
            cache.clear()
        cache[key] = result
        return result

    def _schedule(self) -> None:
        if self._paint_job is None:
            self._paint_job = self.after_idle(self._paint)

    def _paint(self) -> None:
        self._paint_job = None
        super().delete("all")
        widths = self._widths()
        total_width = max(sum(widths), self.winfo_width())
        height = max(self._offsets[-1], self.winfo_height())
        super().configure(scrollregion=(0, 0, total_width, height))
        top, bottom = self.canvasy(0), self.canvasy(self.winfo_height())
        first = max(0, bisect_right(self._offsets, top + self._header_height) - 1)
        last = min(len(self._order), bisect_right(self._offsets, bottom) + 1)
        self._rendered_rows = last - first
        for index in range(first, last):
            iid = self._order[index]
            y, row_height = self._offsets[index], self._heights[index]
            fill = "#eaf3ff" if iid in self._selected else "#f6f8fa" if iid == self._hover else "#ffffff"
            self.create_rectangle(0, y, total_width, y + row_height, fill=fill, outline="#e5e5e5")
            x = 0
            for col_index, (value, width) in enumerate(zip(self._rows[iid], widths)):
                self._paint_cell(iid, col_index, value, x, y, width, row_height)
                x += width
        # Paint the header last and at the viewport top, like the website fixed header.
        self.create_rectangle(0, top, total_width, top + self._header_height,
                              fill="#f5f5f5", outline="#dddddd")
        x = 0
        for key, width in zip(self._columns, widths):
            self.create_text(x + width / 2, top + self._header_height / 2,
                             text="\n".join(self._wrap(self._headings.get(key, ""), width-round(20*self._scale))), font=self._head_font,
                             fill="#333333", anchor="center")
            x += width
        if not self._order and self._empty:
            # Anchor to the viewport, not the off-screen center of a very wide table.
            left = self.canvasx(0)
            self.create_text(left + self.winfo_width() / 2, top + self._header_height + round(28*self._scale),
                             text=self._empty, font=self._font, fill="#666666", anchor="center")

    def _paint_cell(self, iid: str, col_index: int, value: str, x: int, y: int,
                    width: int, row_height: int) -> None:
        """Draw an inert text cell; subclasses may add explicit link hit targets."""
        style = self._cell_options.get(iid, ())
        anchor = style[col_index].get("anchor", "w") if col_index < len(style) else "w"
        if col_index >= len(style):
            anchor = self._col_options.get(self._columns[col_index], {}).get("anchor", "w")
        lines = "\n".join(self._wrap(value, width - round(20 * self._scale)))
        pad = round(10 * self._scale)
        tx = x + width - pad if anchor == "e" else x + width / 2 if anchor == "center" else x + pad
        self.create_text(tx, y + row_height / 2, text=lines, font=self._font,
                         anchor=anchor, justify="right" if anchor == "e" else "center" if anchor == "center" else "left",
                         fill="#333333")

    def _click(self, event: tk.Event) -> None:
        self.focus_set()
        self.selection_set(self.identify_row(event.y))

    def _motion(self, event: tk.Event | None) -> None:
        iid = self.identify_row(event.y) if event else ""
        if iid != self._hover:
            self._hover = iid
            self._schedule()

    def _wheel(self, event: tk.Event) -> str:
        self.yview_scroll(-int(event.delta / 120) * 3, "units")
        return "break"

    def _move(self, delta: int) -> str:
        if self._order:
            index = self._row_index.get(self._selected[0], 0) if self._selected else 0
            index = max(0, min(len(self._order) - 1, index + delta))
            self.selection_set(self._order[index])
            self.yview_moveto(max(0, self._offsets[index] - self._header_height) / max(1, self._offsets[-1]))
        return "break"

    def _destroyed(self, event: tk.Event) -> None:
        if event.widget is self and self._paint_job is not None:
            self.after_cancel(self._paint_job)
            self._paint_job = None
