"""Native, responsive dialog for creating a taste group."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from taste_group_create import TasteGroupDraft, TasteOptionDraft


class TasteGroupCreateDialog(tk.Toplevel):
    """Render a native creation form and delegate all I/O to the host worker."""

    def __init__(self, parent: tk.Misc,
                 on_submit: Callable[[TasteGroupDraft, "TasteGroupCreateDialog"], None],
                 on_close: Callable[[], None], initial_package: dict | None = None) -> None:
        super().__init__(parent.winfo_toplevel())
        self._on_submit = on_submit
        self._on_close = on_close
        self._closing = False
        self._pending = False
        self._scope_ready = False
        self._items: list[dict[str, tk.Widget]] = []
        self.initial_package = initial_package
        self.editing = initial_package is not None
        self.title("\u7f16\u8f91\u53e3\u5473\u7ec4" if self.editing else "\u65b0\u589e\u53e3\u5473\u7ec4")
        self.geometry("900x650")
        self.minsize(760, 500)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _event: self.close())
        self._center(parent.winfo_toplevel())

        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        outer.rowconfigure(1, weight=1)
        outer.columnconfigure(0, weight=1)
        ttk.Label(outer, text="\u7f16\u8f91\u53e3\u5473\u7ec4" if self.editing else "\u65b0\u589e\u53e3\u5473\u7ec4", style="Heading.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 8))

        body = ttk.Frame(outer)
        body.grid(row=1, column=0, sticky="nsew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.content = ttk.Frame(self.canvas, padding=(2, 1, 4, 8))
        self._canvas_window = self.canvas.create_window((0, 0), window=self.content, anchor="nw")
        self.content.bind("<Configure>", self._update_scrollregion)
        self.canvas.bind("<Configure>", self._resize_content)

        self._build_form()
        if self.initial_package is not None:
            self._populate_package(self.initial_package)
        actions = ttk.Frame(outer)
        actions.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        actions.columnconfigure(0, weight=1)
        self.status = tk.StringVar(master=self, value="\u6b63\u5728\u8bfb\u53d6\u95e8\u5e97\u4e0a\u4e0b\u6587\u2026")
        ttk.Label(actions, textvariable=self.status, foreground="#909399").grid(
            row=0, column=0, sticky="w")
        self.cancel_button = ttk.Button(actions, text="\u53d6\u6d88", command=self.close)
        self.cancel_button.grid(row=0, column=1, padx=(6, 0))
        self.save_button = ttk.Button(actions, text="\u4fdd\u5b58\u5230\u540e\u53f0", style="Primary.TButton",
                                      command=self.submit, state="disabled")
        self.save_button.grid(row=0, column=2, padx=(6, 0))
        self._bind_wheel(self)
        self.grab_set()
        self.focus_set()

    def _center(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        width, height = 900, 650
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - width) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - height) // 2)
        self.geometry("%dx%d+%d+%d" % (width, height, x, y))

    def _build_form(self) -> None:
        basics = ttk.LabelFrame(self.content, text="\u53e3\u5473\u7ec4\u4fe1\u606f", padding=8)
        basics.pack(fill="x", pady=(0, 8))
        basics.columnconfigure(1, weight=1)
        basics.columnconfigure(3, weight=1)
        self.name = tk.StringVar(master=self)
        self.display_name = tk.StringVar(master=self)
        self.remark = tk.StringVar(master=self)
        self.sort_value = tk.StringVar(master=self)
        self.group_type = tk.StringVar(master=self, value="\u5355\u9009")
        self.required = tk.BooleanVar(master=self, value=False)
        self.one_ingredient = tk.BooleanVar(master=self, value=False)
        self.enjoy_discount = tk.BooleanVar(master=self, value=False)
        self.min_tastes = tk.StringVar(master=self, value="1")
        self.max_tastes = tk.StringVar(master=self, value="2")

        ttk.Label(basics, text="\u53e3\u5473\u7ec4\u540d\u79f0 *").grid(row=0, column=0, sticky="w", padx=(0, 5), pady=3)
        ttk.Entry(basics, textvariable=self.name).grid(row=0, column=1, sticky="ew", pady=3)
        ttk.Label(basics, text="\u663e\u793a\u540d\u79f0").grid(row=0, column=2, sticky="w", padx=(12, 5), pady=3)
        ttk.Entry(basics, textvariable=self.display_name).grid(row=0, column=3, sticky="ew", pady=3)
        ttk.Label(basics, text="\u5907\u6ce8").grid(row=1, column=0, sticky="w", padx=(0, 5), pady=3)
        ttk.Entry(basics, textvariable=self.remark).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Label(basics, text="\u6392\u5e8f\u503c").grid(row=1, column=2, sticky="w", padx=(12, 5), pady=3)
        ttk.Entry(basics, textvariable=self.sort_value, width=10).grid(row=1, column=3, sticky="w", pady=3)
        ttk.Label(basics, text="\u9009\u62e9\u65b9\u5f0f").grid(row=2, column=0, sticky="w", padx=(0, 5), pady=3)
        kind = ttk.Combobox(basics, textvariable=self.group_type, state="readonly",
                            values=("\u5355\u9009", "\u591a\u9009"), width=12)
        kind.grid(row=2, column=1, sticky="w", pady=3)
        kind.bind("<<ComboboxSelected>>", lambda _event: self._sync_type_fields())
        ttk.Checkbutton(basics, text="\u5fc5\u9009\u53e3\u5473\u7ec4", variable=self.required).grid(
            row=2, column=2, columnspan=2, sticky="w", padx=(12, 0), pady=3)
        ttk.Checkbutton(basics, text="\u4e00\u6599\u591a\u83dc", variable=self.one_ingredient).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(basics, text="\u53c2\u4e0e\u6298\u6263\uff1a\u4e0d\u53c2\u4e0e   \u53e3\u5473\u56fe\u7247\uff1a\u5173\u95ed\uff08\u4fdd\u6301\u540e\u53f0\u9ed8\u8ba4\uff09",
                  foreground="#909399").grid(row=3, column=2, columnspan=2, sticky="w", padx=(12, 0), pady=3)
        self.multi_frame = ttk.Frame(basics)
        self.multi_frame.grid(row=4, column=0, columnspan=4, sticky="w", pady=(5, 0))
        ttk.Label(self.multi_frame, text="\u6700\u5c11\u9009\u62e9\u53e3\u5473\u6570\u91cf").pack(side="left")
        ttk.Entry(self.multi_frame, textvariable=self.min_tastes, width=7).pack(side="left", padx=(5, 14))
        ttk.Label(self.multi_frame, text="\u6700\u591a\u9009\u62e9\u53e3\u5473\u6570\u91cf").pack(side="left")
        ttk.Entry(self.multi_frame, textvariable=self.max_tastes, width=7).pack(side="left", padx=5)
        self._sync_type_fields()

        options = ttk.LabelFrame(self.content, text="\u53e3\u5473\u9009\u9879", padding=8)
        options.pack(fill="x", pady=(0, 8))
        options.columnconfigure(0, weight=1)
        ttk.Label(options, text="\u6bcf\u9879\u5305\u542b\u540d\u79f0\u3001\u4ef7\u683c\u3001\u6392\u5e8f\u3001\u9650\u8d2d\u4efd\u6570\u548c\u8d77\u552e\u91cf\uff1b\u540d\u79f0\u4e0d\u5f97\u8d85\u8fc7 24 \u5b57\u7b26",
                  foreground="#909399").grid(row=0, column=0, sticky="w")
        ttk.Button(options, text="+ \u6dfb\u52a0\u53e3\u5473", command=self._add_item).grid(row=1, column=0, sticky="w", pady=(5, 3))
        self.items_frame = ttk.Frame(options)
        self.items_frame.grid(row=2, column=0, sticky="ew")
        self._add_item()

        limits = ttk.LabelFrame(self.content, text="\u5f53\u524d\u672a\u9009\u62e9\u7684\u540e\u53f0\u9ad8\u7ea7\u9879", padding=8)
        limits.pack(fill="x")
        ttk.Label(limits, text="\u56fa\u5b9a\u4ef7\u548c\u8d77\u552e\u91cf\u4f1a\u53d7\u540e\u53f0\u8d26\u53f7\u6743\u9650\u63a7\u5236\uff1b\u4fc3\u9500/\u4f18\u60e0\u5238\u9002\u7528\u89c4\u5219\u3001\u5c0f\u7a0b\u5e8f\u53e3\u5473\u56fe\u7247\u4e0a\u4f20\u548c\u5546\u54c1/\u95e8\u5e97\u6279\u91cf\u5173\u8054\u672a\u9002\u914d\uff0c\u4fdd\u6301\u540e\u53f0\u9ed8\u8ba4\u503c\u3002",
                  foreground="#909399", wraplength=820, justify="left").pack(anchor="w")

    def _add_item(self) -> None:
        row = ttk.LabelFrame(self.items_frame, text="\u53e3\u5473\u9879 %d" % (len(self._items) + 1), padding=6)
        row.pack(fill="x", pady=3)
        fields: dict[str, tk.Widget] = {"frame": row, "uid": "0"}
        specs = (("name", "\u540d\u79f0 *", 24), ("price", "\u4ef7\u683c *", 8),
                 ("sort", "\u6392\u5e8f", 6), ("limit", "\u9650\u8d2d", 6),
                 ("minimum", "\u8d77\u552e\u91cf", 6))
        for column, (key, label, width) in enumerate(specs):
            cell = ttk.Frame(row)
            cell.grid(row=0, column=column, sticky="ew", padx=(0, 5))
            ttk.Label(cell, text=label).pack(anchor="w")
            variable = tk.StringVar(master=self, value="0" if key == "price" else "1" if key == "limit" else "0" if key == "minimum" else "")
            entry = ttk.Entry(cell, textvariable=variable, width=width)
            entry.pack(fill="x")
            fields[key] = variable
            fields[key + "_entry"] = entry
        ttk.Button(row, text="\u79fb\u9664", command=lambda item=row: self._remove_item(item)).grid(
            row=0, column=len(specs), sticky="e", padx=(2, 0))
        self._items.append(fields)
        row.columnconfigure(0, weight=2)
        self._bind_wheel(row)
        self._update_scrollregion()

    def _populate_package(self, package: dict) -> None:
        """Populate the native editor from one strictly validated backend package."""
        self.name.set(str(package.get("packageName") or ""))
        self.display_name.set(str(package.get("packageDisplayName") or ""))
        self.remark.set(str(package.get("remark") or ""))
        self.sort_value.set(str(package.get("sortValue") or ""))
        package_type = str(package.get("packageType", ""))
        # Enum mapping follows the verified payload mapping in build_taste_group_payload.
        self.group_type.set("\u591a\u9009" if package_type in {"1", "3"} else "\u5355\u9009")
        self.required.set(package_type in {"3", "4"})
        self.enjoy_discount.set(str(package.get("enjoyDiscount", "0")) in {"1", "true", "True"})
        self.one_ingredient.set(str(package.get("isOneIngredientMultiDish", "0")) in {"1", "true", "True"})
        self.min_tastes.set(str(package.get("minTastes", "1")))
        self.max_tastes.set(str(package.get("maxTastes", "2")))
        self._sync_type_fields()
        for item in tuple(self._items):
            item["frame"].destroy()
        self._items.clear()
        for raw in package.get("productAttributes", []):
            if not isinstance(raw, dict):
                continue
            self._add_item()
            item = self._items[-1]
            item["uid"] = str(raw.get("uid") or "0")
            for key, source_key in (("name", "attributeName"), ("price", "attributeValue"),
                                    ("sort", "sortValue"), ("limit", "limitForSell"),
                                    ("minimum", "minSellQuantity")):
                item[key].set(str(raw.get(source_key, "") if raw.get(source_key) is not None else ""))
        if not self._items:
            raise ValueError("backend package has no editable taste options")
        self._update_scrollregion()

    def _remove_item(self, frame: ttk.LabelFrame) -> None:
        if len(self._items) <= 1:
            self.status.set("\u81f3\u5c11\u4fdd\u7559\u4e00\u9879\u53e3\u5473")
            return
        self._items = [item for item in self._items if item["frame"] is not frame]
        frame.destroy()
        for index, item in enumerate(self._items, start=1):
            item["frame"].configure(text="\u53e3\u5473\u9879 %d" % index)
        self._update_scrollregion()

    def _sync_type_fields(self) -> None:
        if self.group_type.get() == "\u591a\u9009":
            self.multi_frame.grid()
        else:
            self.multi_frame.grid_remove()

    def set_scope_ready(self, ready: bool, message: str = "\u540e\u53f0\u95e8\u5e97\u5df2\u5c31\u7eea") -> None:
        self._scope_ready = ready
        if not self._pending:
            self.save_button.configure(state="normal" if ready else "disabled")
        self.status.set(message)

    def set_loading(self, loading: bool, message: str = "\u6b63\u5728\u63d0\u4ea4\u5230\u540e\u53f0\uff0c\u8bf7\u52ff\u91cd\u590d\u64cd\u4f5c\u2026") -> None:
        self._pending = loading
        if loading:
            self.save_button.configure(state="disabled")
            self.cancel_button.configure(state="disabled")
            self.status.set(message)
        else:
            self.cancel_button.configure(state="normal")
            self.save_button.configure(state="normal" if self._scope_ready else "disabled")
            self.status.set("\u5c1a\u672a\u63d0\u4ea4")

    def show_error(self, message: str) -> None:
        self.status.set(message)

    def submit(self) -> None:
        if self._pending or not self._scope_ready:
            return
        options = tuple(TasteOptionDraft(
            name=str(item["name"].get()), price=str(item["price"].get()),
            sort_value=str(item["sort"].get()), limit_for_sell=str(item["limit"].get()),
            min_sell_quantity=str(item["minimum"].get()), uid=str(item.get("uid", "0"))) for item in self._items)
        draft = TasteGroupDraft(
            name=self.name.get(), group_type="multiple" if self.group_type.get() == "\u591a\u9009" else "single", required=self.required.get(),
            sort_value=self.sort_value.get(), min_tastes=self.min_tastes.get(),
            max_tastes=self.max_tastes.get(), options=options,
            display_name=self.display_name.get(), remark=self.remark.get(),
            one_ingredient_multi_dish=self.one_ingredient.get(),
            enjoy_discount=self.enjoy_discount.get())
        self._on_submit(draft, self)

    def close(self, force: bool = False) -> None:
        if self._closing or (self._pending and not force):
            return
        self._closing = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self._on_close()
        finally:
            if self.winfo_exists():
                self.destroy()

    def _update_scrollregion(self, _event: tk.Event | None = None) -> None:
        if self.canvas.winfo_exists():
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _resize_content(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._canvas_window, width=event.width)

    def _bind_wheel(self, widget: tk.Misc) -> None:
        widget.bind("<MouseWheel>", self._wheel, add="+")
        for child in widget.winfo_children():
            self._bind_wheel(child)

    def _wheel(self, event: tk.Event) -> str:
        if self.canvas.winfo_exists():
            units = -int(event.delta / 120) or (-1 if event.delta > 0 else 1)
            self.canvas.yview_scroll(units, "units")
        return "break"
