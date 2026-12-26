"""Tk native dialogs for batch product-to-taste association."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from taste_batch import BatchProduct, TasteGroup
from ui_scroll import ScrollViewport


class TasteBatchDialog(tk.Toplevel):
    """Select products over server pages, retaining checked UIDs across pages."""

    def __init__(self, owner: Any, *, on_page: Callable[[str, int], None],
                 on_configure: Callable[[list[str]], None], on_close: Callable[[], None]) -> None:
        super().__init__(owner)
        self.owner = owner
        self._on_page = on_page
        self._on_configure = on_configure
        self._on_close = on_close
        self._closed = False
        self._products: dict[str, BatchProduct] = {}
        self._checked: set[str] = set()
        self.groups: tuple[TasteGroup, ...] = ()
        self._request_pending = False
        self._page = 1
        self._total = 0
        self._page_size = 50
        self._search_after_id: str | None = None
        self._queued_search: tuple[str, int] | None = None
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", self._escape_close)
        self._set_status("正在读取口味组和商品列表…")

    def _build(self) -> None:
        self.title("批量关联商品口味")
        self.owner._place_child_window(self, 980, 680)
        self.minsize(820, 560)
        self.transient(self.owner.winfo_toplevel())
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=1)

        top = ttk.Frame(outer)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 7))
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="商品搜索").grid(row=0, column=0, padx=(0, 6))
        self.keyword = tk.StringVar(self)
        self.entry = ttk.Entry(top, textvariable=self.keyword)
        self.entry.grid(row=0, column=1, sticky="ew")
        self.entry.bind("<Return>", lambda _event: self.query())
        self.keyword.trace_add("write", self._schedule_live_search)
        self.query_btn = ttk.Button(top, text="查询", command=self.query)
        self.query_btn.grid(row=0, column=2, padx=(6, 0))
        self.refresh_btn = ttk.Button(top, text="刷新当前页", command=lambda: self._request_page(self._page))
        self.refresh_btn.grid(row=0, column=3, padx=(6, 0))
        ttk.Label(top, text="官方入口：商品设置 / 批量设置 / 商品口味", foreground="#68788a").grid(row=1, column=0, columnspan=4, sticky="w", pady=(5, 0))

        self.summary = tk.StringVar(self, value="")
        ttk.Label(outer, textvariable=self.summary, foreground="#365574").grid(row=1, column=0, sticky="w", pady=(0, 5))

        tablebox = ttk.Frame(outer)
        tablebox.grid(row=2, column=0, sticky="nsew")
        tablebox.rowconfigure(0, weight=1)
        tablebox.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(tablebox, columns=("check", "name", "barcode", "category", "stock"), show="headings", selectmode="extended")
        headings = (("check", "选择", 55), ("name", "商品名称", 250), ("barcode", "条码", 160), ("category", "商品分类", 170), ("stock", "库存", 100))
        for key, title, width in headings:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, minwidth=55 if key == "check" else 80, anchor="center" if key in {"check", "stock"} else "w")
        self.tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(tablebox, orient="vertical", command=self.tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=ybar.set)
        self.tree.bind("<Button-1>", self._toggle_row, add="+")
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._sync_button_state())

        footer = ttk.Frame(outer)
        footer.grid(row=3, column=0, sticky="ew", pady=(7, 0))
        footer.columnconfigure(0, weight=1)
        self.status = tk.StringVar(self, value="")
        ttk.Label(footer, textvariable=self.status, foreground="#536477").grid(row=0, column=0, sticky="w")
        self.prev_btn = ttk.Button(footer, text="上一页", width=8, command=lambda: self._request_page(self._page - 1))
        self.prev_btn.grid(row=0, column=1, padx=2)
        self.next_btn = ttk.Button(footer, text="下一页", width=8, command=lambda: self._request_page(self._page + 1))
        self.next_btn.grid(row=0, column=2, padx=2)
        self.select_page_btn = ttk.Button(footer, text="全选本页", command=self.select_page)
        self.select_page_btn.grid(row=0, column=3, padx=(8, 2))
        self.clear_btn = ttk.Button(footer, text="清空选择", command=self.clear_selection)
        self.clear_btn.grid(row=0, column=4, padx=2)
        self.config_btn = ttk.Button(footer, text="批量设置", style="Primary.TButton", command=self.configure_tastes, state="disabled")
        self.config_btn.grid(row=0, column=5, padx=(10, 2))
        ttk.Button(footer, text="关闭", command=self.close).grid(row=0, column=6, padx=(2, 0))

    def _toggle_row(self, event: Any) -> str | None:
        row_id = self.tree.identify_row(event.y)
        if not row_id:
            return None
        # A row click toggles the checkbox; this makes multi-select usable without Ctrl.
        uid = str(row_id)
        if uid in self._checked:
            self._checked.remove(uid)
        else:
            self._checked.add(uid)
        self._render_checks()
        self._sync_button_state()
        return "break"

    def _render_checks(self) -> None:
        for iid in self.tree.get_children():
            product = self._products.get(str(iid))
            if product is not None:
                values = list(self.tree.item(iid, "values"))
                values[0] = "☑" if product.uid in self._checked else "☐"
                self.tree.item(iid, values=values)

    def _sync_button_state(self) -> None:
        visible = {str(iid) for iid in self.tree.get_children()}
        self.select_page_btn.configure(text="????" if visible and visible.issubset(self._checked) else "????")
        self.config_btn.configure(state="normal" if self._checked and not self._request_pending else "disabled")
        self.summary.set("后台共 %d 个商品 · 当前第 %d 页 · 已选择 %d 个" % (self._total, self._page, len(self._checked)))

    def set_loading(self, loading: bool, text: str = "") -> None:
        if self._closed:
            return
        self._request_pending = bool(loading)
        state = "disabled" if loading else "normal"
        self.query_btn.configure(state=state)
        max_page = max(1, (self._total + self._page_size - 1) // self._page_size)
        self.prev_btn.configure(state="normal" if not loading and self._page > 1 else "disabled")
        self.next_btn.configure(state="normal" if not loading and self._page < max_page else "disabled")
        self.select_page_btn.configure(state=state)
        self.clear_btn.configure(state=state)
        self.refresh_btn.configure(state=state)
        self._sync_button_state()
        if text:
            self._set_status(text)
        if not loading:
            self._flush_queued_search()

    def set_page(self, products: tuple[BatchProduct, ...], total: int, page: int, page_size: int) -> None:
        self._total, self._page, self._page_size = total, page, page_size
        for product in products:
            self._products[product.uid] = product
        self.tree.delete(*self.tree.get_children())
        for product in products:
            self.tree.insert("", "end", iid=product.uid,
                             values=("☑" if product.uid in self._checked else "☐", product.name,
                                     product.barcode, product.category, product.stock))
        max_page = max(1, (total + page_size - 1) // page_size)
        self.set_loading(False)
        self.prev_btn.configure(state="normal" if page > 1 else "disabled")
        self.next_btn.configure(state="normal" if page < max_page else "disabled")
        self._sync_button_state()
        self._set_status("未查询到符合条件的记录" if not products else "已读取第 %d / %d 页" % (page, max_page))

    def set_groups(self, groups: tuple[TasteGroup, ...]) -> None:
        self.groups = groups
        if not groups:
            self._set_status("\u5f53\u524d\u8d26\u53f7\u6ca1\u6709\u53ef\u7528\u53e3\u5473\u7ec4")

    def show_page(self, page: Any) -> None:
        self.set_page(page.products, page.total, page.page, page.page_size)

    def show_error(self, text: str) -> None:
        from tkinter import messagebox
        messagebox.showerror("\u6279\u91cf\u5173\u8054\u5546\u54c1\u5931\u8d25", text, parent=self)

    def _request_page(self, page: int) -> None:
        if self._closed:
            return
        if self._request_pending:
            self._queued_search = (self.keyword.get().strip(), page)
            return
        self._on_page(self.keyword.get().strip(), page)

    def query(self) -> None:
        self._request_page(1)

    def select_page(self) -> None:
        visible = {str(iid) for iid in self.tree.get_children()}
        if visible and visible.issubset(self._checked):
            self._checked.difference_update(visible)
        else:
            self._checked.update(visible)
        self._render_checks()
        self._sync_button_state()
        self.select_page_btn.configure(text="????" if visible and visible.issubset(self._checked) else "????")

    def clear_selection(self) -> None:
        self._checked.clear()
        self._render_checks()
        self._sync_button_state()
        self.select_page_btn.configure(text="????")

    def _schedule_live_search(self, *_args: object) -> None:
        if self._closed:
            return
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
        self._search_after_id = self.after(350, self._run_live_search)

    def _run_live_search(self) -> None:
        self._search_after_id = None
        if self._closed:
            return
        target = (self.keyword.get().strip(), 1)
        if self._request_pending:
            self._queued_search = target
            return
        self._queued_search = None
        self._request_page(target[1])

    def _flush_queued_search(self) -> None:
        if self._closed or self._request_pending or self._queued_search is None:
            return
        keyword, page = self._queued_search
        self._queued_search = None
        if keyword != self.keyword.get().strip():
            return
        if page != self._page or keyword:
            self._request_page(page)

    def _escape_close(self, _event: Any) -> str:
        self.close()
        return "break"

    def configure_tastes(self) -> None:
        if self._checked and not self._request_pending:
            self._on_configure(sorted(self._checked))

    def selected_uids(self) -> list[str]:
        return sorted(self._checked)

    def _set_status(self, text: str) -> None:
        if not self._closed:
            self.status.set(text)

    def force_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
            self._search_after_id = None
        self._queued_search = None
        self._on_close()
        self.destroy()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._search_after_id is not None:
            try:
                self.after_cancel(self._search_after_id)
            except tk.TclError:
                pass
            self._search_after_id = None
        self._queued_search = None
        self._on_close()
        self.destroy()


class TasteBatchConfigDialog(tk.Toplevel):
    """Configure official add/update/delete taste mapping for checked products."""

    def __init__(self, owner: Any, groups: tuple[TasteGroup, ...], product_count: int,
                 on_save: Callable[[str, dict[str, set[str]], dict[str, str], "TasteBatchConfigDialog"], None],
                 on_close: Callable[[], None]) -> None:
        super().__init__(owner)
        self.owner = owner
        self.groups = groups
        self.product_count = product_count
        self._on_save = on_save
        self._on_close = on_close
        self._closed = False
        self._saving = False
        self._uncertain = False
        self._vars: dict[str, dict[str, tk.BooleanVar]] = {}
        self._recommended: dict[str, tk.StringVar] = {}
        self._recommended_uid: dict[str, list[str]] = {}
        self._recommended_combo: dict[str, ttk.Combobox] = {}
        self._recommended_label: dict[str, ttk.Label] = {}
        self._group_vars: dict[str, tk.BooleanVar] = {}
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", self._escape_close)

    def _build(self) -> None:
        self.title("批量设置口味（%d 个商品）" % self.product_count)
        self.owner._place_child_window(self, 780, 650)
        self.minsize(680, 500)
        self.transient(self.owner.winfo_toplevel())
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)
        outer.rowconfigure(1, weight=1)
        outer.columnconfigure(0, weight=1)
        top = ttk.LabelFrame(outer, text="操作", padding=(8, 6))
        top.grid(row=0, column=0, sticky="ew", pady=(0, 7))
        self.action = tk.StringVar(self, value="1")
        self.action.trace_add("write", self._sync_action_controls)
        for value, text in (("1", "\u65b0\u589e\u53e3\u5473"), ("3", "\u66f4\u65b0\u53e3\u5473"), ("2", "\u5220\u9664\u53e3\u5473")):
            ttk.Radiobutton(top, text=text, value=value, variable=self.action).pack(side="left", padx=(0, 18))
        ttk.Label(top, text="\u4ec5\u63d0\u4ea4\u5df2\u52fe\u9009\u5546\u54c1\uff0c\u4e0d\u4f1a\u81ea\u52a8\u6269\u5c55\u8303\u56f4", foreground="#68788a").pack(side="right")

        viewport = ScrollViewport(outer, height=430)
        viewport.grid(row=1, column=0, sticky="nsew")
        body = viewport.body
        body.columnconfigure(1, weight=1)
        for row_index, group in enumerate(self.groups):
            card = ttk.LabelFrame(body, text=group.name, padding=(8, 6))
            card.grid(row=row_index, column=0, columnspan=2, sticky="ew", pady=(0, 7))
            card.columnconfigure(1, weight=1)
            selected: dict[str, tk.BooleanVar] = {}
            self._vars[group.uid] = selected
            group_var = tk.BooleanVar(self, value=False)
            self._group_vars[group.uid] = group_var
            ttk.Checkbutton(card, text="\u5168\u9009\u672c\u7ec4", variable=group_var,
                            command=lambda g=group: self._toggle_group(g)).grid(row=0, column=0, sticky="w", padx=(0, 10))
            recommended = tk.StringVar(self, value="\u4e0d\u8bbe\u7f6e")
            self._recommended[group.uid] = recommended
            label = ttk.Label(card, text="\u63a8\u8350\u53e3\u5473")
            label.grid(row=0, column=1, sticky="e", padx=(8, 4))
            combo = ttk.Combobox(card, state="readonly", width=18, textvariable=recommended,
                                 values=("\u4e0d\u8bbe\u7f6e",))
            combo.grid(row=0, column=2, sticky="e")
            self._recommended_uid[group.uid] = []
            self._recommended_combo[group.uid] = combo
            self._recommended_label[group.uid] = label
            for option_index, option in enumerate(group.options, start=1):
                var = tk.BooleanVar(self, value=False)
                selected[option.uid] = var
                ttk.Checkbutton(card, text=option.name, variable=var,
                                command=lambda g=group: self._sync_group_var(g)).grid(row=1 + (option_index - 1) // 3, column=(option_index - 1) % 3, sticky="w", padx=(0, 18), pady=2)
            self._sync_recommended(group)
        if not self.groups:
            ttk.Label(body, text="当前账号没有可用口味组", foreground="#a94442").grid(row=0, column=0, sticky="w")

        footer = ttk.Frame(outer)
        footer.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        footer.columnconfigure(0, weight=1)
        self.status = tk.StringVar(self, value="请选择口味后保存")
        ttk.Label(footer, textvariable=self.status, foreground="#536477").grid(row=0, column=0, sticky="w")
        self.save_btn = ttk.Button(footer, text="保存", style="Primary.TButton", command=self.save)
        self.save_btn.grid(row=0, column=1, padx=(8, 2))
        self.cancel_btn = ttk.Button(footer, text="\u53d6\u6d88", command=self.close)
        self.cancel_btn.grid(row=0, column=2)

    def _escape_close(self, _event: Any) -> str:
        self.close()
        return "break"

    def _toggle_group(self, group: TasteGroup) -> None:
        value = self._group_vars[group.uid].get()
        for var in self._vars[group.uid].values():
            var.set(value)
        self._sync_recommended(group)

    def _sync_group_var(self, group: TasteGroup) -> None:
        self._group_vars[group.uid].set(all(var.get() for var in self._vars[group.uid].values()))
        self._sync_recommended(group)

    def _sync_recommended(self, group: TasteGroup) -> None:
        combo = self._recommended_combo[group.uid]
        old_uid = ""
        old_index = combo.current()
        if 0 < old_index <= len(self._recommended_uid[group.uid]):
            old_uid = self._recommended_uid[group.uid][old_index - 1]
        selected = [option for option in group.options if self._vars[group.uid][option.uid].get()]
        self._recommended_uid[group.uid] = [option.uid for option in selected]
        combo.configure(values=("\u4e0d\u8bbe\u7f6e",) + tuple(option.name for option in selected))
        try:
            combo.current(self._recommended_uid[group.uid].index(old_uid) + 1 if old_uid else 0)
        except ValueError:
            combo.current(0)

    def _sync_action_controls(self, *_args: object) -> None:
        deleting = self.action.get() == "2"
        for combo in self._recommended_combo.values():
            combo.configure(state="disabled" if deleting else "readonly")

    def _read(self) -> tuple[str, dict[str, set[str]], dict[str, str]]:
        selected = {group_uid: {uid for uid, var in values.items() if var.get()}
                    for group_uid, values in self._vars.items()}
        recommended: dict[str, str] = {}
        for group_uid, variable in self._recommended.items():
            name = variable.get()
            if name and name != "不设置":
                selected_index = self._recommended_combo[group_uid].current() - 1
                if 0 <= selected_index < len(self._recommended_uid[group_uid]):
                    recommended[group_uid] = self._recommended_uid[group_uid][selected_index]
        return self.action.get(), selected, recommended

    def save(self) -> None:
        if self._closed or self._uncertain:
            return
        action, selected, recommended = self._read()
        if not any(selected.values()):
            self.status.set("\u8bf7\u81f3\u5c11\u9009\u62e9\u4e00\u4e2a\u53e3\u5473")
            return
        if self._saving:
            return
        self._saving = True
        self.cancel_btn.configure(state="disabled")
        self.save_btn.configure(state="disabled")
        self.status.set("\u6b63\u5728\u5199\u5165\u540e\u53f0\uff0c\u8bf7\u52ff\u91cd\u590d\u70b9\u51fb\u2026")
        self._on_save(action, selected, recommended, self)

    def finish(self, text: str, *, success: bool, uncertain: bool = False) -> None:
        if self._closed:
            return
        self.status.set(text)
        if success:
            self._saving = False
            self.close()
        elif uncertain:
            self._uncertain = True
            self._saving = False
            self.cancel_btn.configure(state="normal")
            self.save_btn.configure(state="disabled")
            messagebox.showwarning("\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a", text, parent=self)
        else:
            self._saving = False
            self.cancel_btn.configure(state="normal")
            self.save_btn.configure(state="normal")
            messagebox.showerror("\u6279\u91cf\u8bbe\u7f6e\u5931\u8d25", text, parent=self)

    def force_close(self) -> None:
        self._saving = False
        if not self._closed:
            self._closed = True
            self._on_close()
            self.destroy()

    def set_loading(self, loading: bool) -> None:
        if self._closed:
            return
        self._saving = bool(loading)
        self.save_btn.configure(state="disabled" if loading or self._uncertain else "normal")
        self.cancel_btn.configure(state="disabled" if loading else "normal")
        if loading:
            self.status.set("正在写入后台，请勿重复点击…")

    def close(self) -> None:
        if self._closed or self._saving:
            return
        self._closed = True
        self._on_close()
        self.destroy()
