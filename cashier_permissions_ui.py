"""Compact cashier editor integrated with the host's existing async/cancel lifecycle."""
from __future__ import annotations
from copy import deepcopy
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
from typing import Any
from cashier_permissions import CashierPermissionService, PermissionDocument, PermissionError, PermissionOption, RANGE_LABELS


class PermissionWindow:
    """Main-thread controls only; service calls are submitted through AsyncRunner."""
    def __init__(self, host: Any, row: dict, service: CashierPermissionService) -> None:
        self.host, self.row, self.service = host, row.copy(), service
        self.account, self.token = host._account_key(), object()
        self.doc: PermissionDocument | None = None
        self.busy, self.closed, self.saving = False, False, False
        self._filter_job = None
        self._render_job = None
        self._save_token = None
        self._frozen_controls: dict[tk.Widget, str] = {}
        self._permission_controls: list[tuple[ttk.Checkbutton, PermissionOption]] = []
        self._group_controls: list[tuple[ttk.Button, list[PermissionOption]]] = []
        self._range_controls: dict[str, ttk.Button] = {}
        self.children: list[tk.Toplevel] = []
        self.vars: dict[str, tk.BooleanVar] = {}
        self.param_vars: dict[str, tk.StringVar] = {}
        self.setting_vars: dict[str, tk.StringVar] = {}
        self.window = tk.Toplevel(host)
        self.window.withdraw()
        self.window.title("设置收银员权限")
        self.window.minsize(780, 560)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Destroy>", self._destroyed, add="+")
        outer = ttk.Frame(self.window, padding=14)
        outer.pack(fill="both", expand=True)
        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text="收银员权限设置", font=("Microsoft YaHei UI", 16, "bold")).pack(side="left")
        self.target = tk.StringVar(master=self.window, value=f"工号 {row.get('number', '-')}  ·  {row.get('name', '-')}")
        ttk.Label(header, textvariable=self.target, foreground="#536477").pack(side="left", padx=22)
        self.reload_btn = ttk.Button(header, text="重新读取", command=self.reload)
        self.reload_btn.pack(side="right")
        ttk.Separator(outer).pack(fill="x", pady=(10, 10))
        content = ttk.Frame(outer)
        content.pack(fill="both", expand=True)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(0, weight=1)
        left = ttk.Frame(content, padding=(0, 0, 12, 0))
        left.grid(row=0, column=0, sticky="ns")
        ttk.Label(left, text="权限分类", font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(0, 8))
        self.navigation = ttk.Treeview(left, columns=("count",), show="tree headings", selectmode="browse", height=14)
        self.navigation.heading("count", text="项目")
        self.navigation.column("count", width=84, minwidth=84, stretch=False, anchor="center")
        self.navigation.heading("#0", text="分类")
        self.navigation.column("#0", width=108, minwidth=96, stretch=False)
        self.navigation.pack(fill="both", expand=True)
        self.navigation.bind("<<TreeviewSelect>>", self._category_changed)
        self.navigation.bind("<<ThemeChanged>>", self._fit_navigation_columns, add="+")
        self._fit_navigation_columns()
        right = ttk.Frame(content)
        right.grid(row=0, column=1, sticky="nsew")
        self.search = tk.StringVar(master=self.window, value="")
        searchbar = ttk.Frame(right)
        searchbar.pack(fill="x", pady=(0, 8))
        ttk.Label(searchbar, text="搜索权限").pack(side="left")
        ttk.Entry(searchbar, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(searchbar, text="清空", command=lambda: self.search.set("")).pack(side="left")
        self.search.trace_add("write", self._schedule_filter)
        self.tabbar = ttk.Frame(right)
        self.tabbar.pack(fill="x")
        toolbar = ttk.Frame(right, padding=(0, 8))
        toolbar.pack(fill="x")
        self.category_title = tk.StringVar(master=self.window, value="正在读取…")
        ttk.Label(toolbar, textvariable=self.category_title, font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", pady=(0, 6))
        actions = ttk.Frame(toolbar)
        actions.pack(fill="x")
        self.global_all_btn = ttk.Button(actions, text="全部分类全选", command=lambda: self._all(True, [o for o in self.doc.options] if self.doc else []))
        self.global_all_btn.pack(side="right")
        self.all_btn = ttk.Button(actions, text="本分类全选", command=lambda: self._all(True))
        self.all_btn.pack(side="right")
        self.none_btn = ttk.Button(actions, text="取消本分类全选", command=lambda: self._all(False))
        self.none_btn.pack(side="right", padx=6)
        self.global_none_btn = ttk.Button(actions, text="取消全部分类", command=lambda: self._all(False, [o for o in self.doc.options] if self.doc else []))
        self.global_none_btn.pack(side="right", padx=6)
        box = ttk.Frame(right)
        box.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(box, background="#f4f6f9", highlightthickness=0)
        ybar = ttk.Scrollbar(box, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=ybar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        ybar.pack(side="right", fill="y")
        self.body = ttk.Frame(self.canvas, padding=10)
        self.body_id = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.body_id, width=e.width))
        self.window.bind("<MouseWheel>", self._wheel, add="+")
        self.notice = tk.StringVar(master=self.window, value="正在读取官网权限与参数，请稍候…")
        ttk.Label(right, textvariable=self.notice, foreground="#536477", wraplength=720, padding=(0, 8)).pack(fill="x")
        progress_row = ttk.Frame(outer, padding=(0, 5, 0, 0))
        progress_row.pack(fill="x")
        self.save_progress = tk.IntVar(master=self.window, value=0)
        self.progress_text = tk.StringVar(master=self.window, value="权限更新进度 0% · 等待保存")
        ttk.Label(progress_row, textvariable=self.progress_text, foreground="#315e89").pack(anchor="w")
        self.progress_bar = ttk.Progressbar(progress_row, maximum=100, mode="determinate", variable=self.save_progress)
        self.progress_bar.pack(fill="x", pady=(4, 0))
        ttk.Separator(outer).pack(fill="x", pady=(8, 10))
        bottom = ttk.Frame(outer)
        bottom.pack(fill="x")
        self.summary = tk.StringVar(master=self.window, value="尚未读取")
        ttk.Label(bottom, textvariable=self.summary, foreground="#315e89").pack(side="left")
        self.save_btn = ttk.Button(bottom, text="写入保存", style="Primary.TButton", command=self.save, state="disabled")
        self.save_btn.pack(side="right")
        ttk.Button(bottom, text="关闭", command=self.close).pack(side="right", padx=8)
        self.preview_btn = ttk.Button(bottom, text="查看修改清单", command=self.preview)
        self.preview_btn.pack(side="right")
        self.reset_btn = ttk.Button(bottom, text="恢复已读取状态", command=self.reset)
        self.reset_btn.pack(side="right", padx=8)
        self.category, self.sub = "client", "all"
        width = min(1160, max(780, host.winfo_screenwidth() - 80))
        height = min(820, max(560, host.winfo_screenheight() - 100))
        host._place_child_window(self.window, width, height)
        if not host.app.winfo_ismapped():
            self.window.withdraw()
        else:
            self.window.deiconify()
        self.reload(initial=True)

    def valid(self, token: object) -> bool:
        return (not self.closed and token is self.token and self.host._logged_in
                and self.host._account_key() == self.account and bool(self.window.winfo_exists()))

    def _destroyed(self, event: tk.Event) -> None:
        if event.widget is self.window and not self.closed:
            self.close(force=True)

    def close(self, force: bool = False) -> None:
        if self.closed:
            return
        if not force and (self.saving or self.doc and self.doc.changes()):
            text = "保存可能已提交，关闭并不撤销后台操作。关闭后请重新读取核对。" if self.saving else "尚有未保存的权限修改，确认放弃并关闭？"
            if not messagebox.askyesno("关闭权限设置", text, parent=self.window):
                return
        self.closed = True
        self.token = object()
        self.service.close()
        for job in (self._filter_job, self._render_job):
            if job:
                try:
                    self.window.after_cancel(job)
                except tk.TclError:
                    pass
        for child in self.children[:]:
            if child.winfo_exists():
                child.destroy()
        if self.window.winfo_exists():
            self.window.destroy()
        if getattr(self.host, "_permission_editor", None) is self:
            self.host._permission_editor = None

    def _busy(self, state: bool) -> None:
        self.busy = state
        if state:
            self._freeze_edit_controls(self.body)
        else:
            for widget, previous in self._frozen_controls.items():
                if widget.winfo_exists():
                    widget.configure(state=previous)
            self._frozen_controls.clear()
        self.reload_btn.configure(state="disabled" if state else "normal")
        locked = bool(self.doc and self.doc.locked)
        for button in (self.all_btn, self.none_btn, self.global_all_btn, self.global_none_btn, self.reset_btn):
            button.configure(state="disabled" if state or locked else "normal")
        self.save_btn.configure(state="disabled" if state or not self.doc or self.doc.locked or self.service.uncertain else "normal")
        self._sync_permission_controls()

    def _sync_permission_controls(self) -> None:
        """Apply login/role gates in-place, also to newly rendered batches."""
        if not self.doc:
            return
        for widget, option in self._permission_controls:
            if widget.winfo_exists():
                widget.configure(state="disabled" if self.busy or not self.doc.editable(option) else "normal")
        for widget, options in self._group_controls:
            if widget.winfo_exists():
                enabled = not self.busy and any(self.doc.editable(option) for option in options)
                widget.configure(state="normal" if enabled else "disabled")
        self._sync_range_controls()
        enabled = not self.busy and self.doc.category_editable(self.category)
        for widget in (self.all_btn, self.none_btn):
            widget.configure(state="normal" if enabled else "disabled")

    def _freeze_edit_controls(self, parent: tk.Widget) -> None:
        """Suspend edits during saving without rebuilding or losing lock states."""
        for widget in parent.winfo_children():
            if isinstance(widget, (ttk.Checkbutton, ttk.Radiobutton, ttk.Entry, ttk.Button, ttk.Combobox)):
                self._frozen_controls.setdefault(widget, str(widget.cget("state")))
                widget.configure(state="disabled")
            self._freeze_edit_controls(widget)

    def reload(self, initial: bool = False) -> None:
        if self.busy or self.closed:
            return
        if not initial and self.doc and self.doc.changes() and not messagebox.askyesno("重新读取", "放弃未保存修改并读取后台最新权限？", parent=self.window):
            return
        if not initial:
            self.service.close()
            self.service = CashierPermissionService(self.host.app.get_client())
        self.token = token = object()
        self._busy(True)
        self.notice.set("正在读取官网权限与功能参数…")
        self.host.app.async_runner.submit_progress(
            lambda progress: self.service.load(self.row, progress),
            lambda doc: self._loaded(token, doc), lambda exc: self._error(token, exc),
            lambda text: self.notice.set(text) if self.valid(token) else None)

    def _loaded(self, token: object, doc: PermissionDocument) -> None:
        if not self.valid(token):
            return
        self.doc = deepcopy(doc)
        self.save_progress.set(0)
        self.progress_text.set("权限更新进度 0% · 等待保存")
        self.target.set(f"工号 {doc.number}  ·  {doc.name}  ·  角色：{doc.role}")
        self.vars = {key: tk.BooleanVar(master=self.window, value=value) for key, value in doc.selected.items()}
        self.param_vars = {key: tk.StringVar(master=self.window, value=value) for key, value in doc.values.items()}
        self.setting_vars = {key: tk.StringVar(master=self.window, value=value) for key, value in doc.settings.items()}
        for key, var in self.param_vars.items():
            var.trace_add("write", lambda *_a, k=key: self._parameter(k))
        self.navigation.delete(*self.navigation.get_children())
        for key, title in doc.categories.items():
            category_options = [o for o in doc.options if o.category == key]
            count = len({o.key for o in category_options})
            selected = sum(1 for o in category_options if doc.selected.get(o.key))
            self.navigation.insert("", "end", iid=key, text=title, values=(f"{selected}/{count}",))
        if self.category not in doc.categories:
            self.category = next(iter(doc.categories), "client")
        self.sub = "all"
        self.navigation.selection_set(self.category)
        self._busy(False)
        self.notice.set("\n".join(doc.notices[:2]))
        self._tabs(); self._render(); self._summary()

    def _error(self, token: object, exc: Exception) -> None:
        if self.valid(token):
            was_saving = self.saving
            self.saving = False
            self._save_token = None
            self._busy(False)
            if was_saving:
                self.progress_text.set(f"权限更新进度 {self.save_progress.get()}% · 未完成，请核对提示")
            text = str(exc) if isinstance(exc, PermissionError) else ("权限保存未完成，请重新读取核对" if was_saving else "读取未完成，请检查网络或重新登录")
            self.notice.set(text)
            self.host._set_status(text, error=True)

    def _category_changed(self, _event: tk.Event | None = None) -> None:
        selected = self.navigation.selection()
        if selected and self.doc:
            self.category, self.sub = selected[0], "all"
            self._tabs(); self._render()

    def _tabs(self) -> None:
        for child in self.tabbar.winfo_children():
            child.destroy()
        if not self.doc:
            return
        tabs = self.doc.subtabs.get(self.category, {"all": "全部"})
        present = {o.sub for o in self.doc.options if o.category == self.category} | {p.sub for p in self.doc.parameters if p.category == self.category}
        tabs = {"all": "全部", **{key: value for key, value in tabs.items() if key in present}}
        for i, (key, label) in enumerate(tabs.items()):
            ttk.Button(self.tabbar, text=("● " if self.sub == key else "") + label, command=lambda k=key: self._sub(k)).grid(row=i // 6, column=i % 6, sticky="ew", padx=(0, 4), pady=2)
        for i in range(6):
            self.tabbar.columnconfigure(i, weight=1)

    def _sub(self, key: str) -> None:
        self.sub = key
        self._tabs(); self._render()

    def _schedule_filter(self, *_args: object) -> None:
        if self.closed:
            return
        if self._filter_job:
            self.window.after_cancel(self._filter_job)
        self._filter_job = self.window.after(160, self._filter)

    def _filter(self) -> None:
        if self._filter_job:
            self.window.after_cancel(self._filter_job)
        self._filter_job = None
        if not self.closed:
            self._render()

    def _wheel(self, event: tk.Event) -> str | None:
        if event.widget.winfo_toplevel() is self.window:
            self.canvas.yview_scroll(-int(event.delta / 120), "units")
        return None

    def _fit_navigation_columns(self, _event: tk.Event | None = None) -> None:
        """Reserve space for full counts and labels at the current font/DPI."""
        style = ttk.Style(self.window)
        name = str(self.navigation.cget("style") or "Treeview")
        font = tkfont.Font(root=self.window, font=style.lookup(name, "font") or "TkDefaultFont")
        heading_font = tkfont.Font(root=self.window, font=style.lookup(name + ".Heading", "font") or "TkHeadingFont")
        items = self.navigation.get_children()
        # Tree cells need room for the indentation/indicator in addition to text;
        # count cells need padding even when both sides contain three digits.
        scale = max(1.0, float(self.window.tk.call("tk", "scaling")) / (96 / 72))
        padding = round(24 * scale)
        count_width = max(84, heading_font.measure("项目") + padding,
                          *(font.measure(str(self.navigation.set(item, "count"))) + padding for item in items))
        label_width = max(108, heading_font.measure("分类") + padding,
                          *(font.measure(str(self.navigation.item(item, "text"))) + round(32 * scale) for item in items))
        self.navigation.column("count", width=count_width, minwidth=count_width)
        self.navigation.column("#0", width=label_width, minwidth=label_width)

    def _summary(self) -> None:
        if self.doc:
            total = len(self.doc.selected)
            self.summary.set(f"已勾选 {sum(self.doc.selected.values())}/{total} 项  ·  待保存 {len(self.doc.changes())} 项变更")
            for category in self.doc.categories:
                options = {o.key for o in self.doc.options if o.category == category}
                count = sum(bool(self.doc.selected.get(k)) for k in options)
                if self.navigation.exists(category):
                    self.navigation.set(category, "count", f"{count}/{len(options)}")
            self._fit_navigation_columns()

    def _parameter(self, key: str) -> None:
        if self.doc and not self.busy:
            self.doc.values[key] = self.param_vars[key].get()
            self._summary()

    def _toggle(self, key: str) -> None:
        if not self.doc or self.busy:
            if self.doc:
                self.vars[key].set(self.doc.selected[key])
            return
        notes = self.doc.set_option(key, self.vars[key].get())
        for k, var in self.vars.items():
            var.set(self.doc.selected[k])
        if notes:
            self.notice.set("；".join(notes))
        self._summary()

    def _all(self, checked: bool, leaves: list | None = None) -> None:
        if not self.doc or self.busy:
            return
        leaves = leaves if leaves is not None else [o for o in self.doc.options if o.category == self.category]
        notes = self.doc.select_all(leaves, checked)
        for key, var in self.vars.items():
            var.set(self.doc.selected[key])
        self.notice.set("；".join(notes) or ("已选中全部可编辑权限" if checked else "已取消可编辑权限"))
        self._summary()

    def reset(self) -> None:
        if self.doc and not self.busy:
            self.doc.reset()
            for key, var in self.vars.items():
                var.set(self.doc.selected[key])
            for key, var in self.param_vars.items():
                var.set(self.doc.values[key])
            for key, var in self.setting_vars.items():
                var.set(self.doc.settings[key])
            self._render(); self._summary()

    def _render(self) -> None:
        if self._render_job:
            self.window.after_cancel(self._render_job)
            self._render_job = None
        for child in self.body.winfo_children():
            child.destroy()
        self._permission_controls.clear()
        self._group_controls.clear()
        self._range_controls.clear()
        if not self.doc:
            return
        doc = self.doc
        query = self.search.get().strip().casefold()
        leaves = [o for o in doc.options if o.category == self.category and (self.sub == "all" or self.sub == o.sub)
                  and (not query or query in (o.label + o.group + o.hint).casefold())]
        category_all = [o for o in doc.options if o.category == self.category]
        self.category_title.set(f"{doc.categories.get(self.category, '')} · 显示 {len(leaves)} 项 / 分类 {len(category_all)} 项")
        self.canvas.yview_moveto(0)
        if self.category == "productData":
            card = ttk.LabelFrame(self.body, text="商品数据访问范围", padding=14)
            card.pack(fill="x", pady=6)
            self._setting(card, "limitProductAuth", "限制商品数据", (("不限制", "0"), ("指定分类", "1")))
            self._range_button(card, "CashierProductAuths", "不限制时可访问全部商品；选择“无”表示无分类访问权限。")
        if self.category == "myShop":
            card = ttk.LabelFrame(self.body, text="登录设置", padding=12)
            card.pack(fill="x", pady=6)
            self._setting(card, "allowMyShopLoginAuth", "允许登录我的店铺", (("不允许", "0"), ("允许", "1")))
        if self.category == "client" and self.sub in {"all", "client_cg", "general"}:
            card = ttk.LabelFrame(self.body, text="登录设置", padding=12)
            card.pack(fill="x", pady=6)
            self._setting(card, "clientLoginType", "收银端登录方式", (("仅密码登录", "0"), ("密码或手机号验证码登录", "1"), ("仅手机号验证码登录", "2")))
        groups: dict[tuple, list] = {}
        for o in leaves:
            groups.setdefault((o.sub, o.group), []).append(o)
        cards = []
        for (sub, title), options in groups.items():
            card = ttk.LabelFrame(self.body, text=title, padding=(12, 9))
            card.pack(fill="x", pady=(0, 10))
            actions = ttk.Frame(card)
            actions.pack(fill="x", pady=(0, 5))
            ttk.Label(actions, text=f"{len(options)} 项权限", foreground="#6b7785").pack(side="left")
            for text, checked, width in (("全选", True, 7), ("取消全选", False, 9)):
                button = ttk.Button(actions, text=text, width=width,
                                    command=lambda opts=options, value=checked: self._all(value, opts))
                button.pack(side="right", padx=0 if checked else 6)
                self._group_controls.append((button, options))
            grid = ttk.Frame(card)
            grid.pack(fill="x")
            grid.columnconfigure(0, weight=1, uniform="permission")
            grid.columnconfigure(1, weight=1, uniform="permission")
            cards.append((grid, options))
        # Small batches yield to Tk between large cloud-menu sections.
        work = [(grid, i, option) for grid, options in cards for i, option in enumerate(options)]
        def batch(start: int = 0) -> None:
            self._render_job = None
            if self.closed:
                return
            for grid, i, o in work[start:start + 35]:
                cell = ttk.Frame(grid, padding=(0, 4, 12, 4))
                cell.grid(row=i // 2, column=i % 2, sticky="nsew")
                text = o.label + ("（后台锁定）" if o.disabled else "")
                cb = ttk.Checkbutton(cell, text=text, variable=self.vars[o.key], command=lambda key=o.key: self._toggle(key))
                cb.pack(anchor="w", fill="x")
                self._permission_controls.append((cb, o))
                if not doc.editable(o):
                    cb.configure(state="disabled")
                # Wrap native checkbox text rather than truncate long permission names.
                cb.configure(style="CashierPermission.TCheckbutton")
                if o.hint:
                    ttk.Label(cell, text=o.hint, foreground="#7a8795", wraplength=310).pack(anchor="w", fill="x", padx=(22, 0))
            if self.busy:
                self._freeze_edit_controls(self.body)
            self._sync_permission_controls()
            if start + 35 < len(work):
                self._render_job = self.window.after(1, lambda: batch(start + 35))
        ttk.Style(self.window).configure("CashierPermission.TCheckbutton", wraplength=320)
        batch()
        params = [p for p in doc.parameters if p.category == self.category and (self.sub == "all" or p.sub == self.sub)
                  and (not query or query in p.label.casefold())]
        if params:
            card = ttk.LabelFrame(self.body, text="功能参数", padding=14)
            card.pack(fill="x", pady=6)
            card.columnconfigure(1, weight=1)
            for i, p in enumerate(params):
                ttk.Label(card, text=p.label).grid(row=i, column=0, sticky="w", pady=5, padx=(0, 14))
                entry = ttk.Entry(card, textvariable=self.param_vars[p.key], width=16)
                entry.grid(row=i, column=1, sticky="w", pady=5)
                if doc.locked:
                    entry.configure(state="disabled")
                if p.parent:
                    parent = doc.by_id(p.parent)
                    if parent:
                        ttk.Label(card, text=f"启用“{parent.label}”时填写", foreground="#6b7785").grid(row=i, column=2, sticky="w", padx=10)
        if self.category == "client":
            ranges = []
            if self.sub in {"all", "client_jg"}:
                ranges.append(("GiftProducts", "空范围表示所有已设为可赠送的商品；此处不修改商品本身。"))
            if self.sub in {"all", "client_spyhl"}:
                ranges.append(("OrderHiddenCategoryUids", "空范围表示不额外隐藏商品分类。"))
            if self.sub in {"all", "client_ydgh"}:
                ranges.extend((("AssignPaymentCodes", "空范围表示全部支付方式。"), ("AssignPromotionRules", "空范围表示全部优惠券。")))
            if ranges and not query:
                card = ttk.LabelFrame(self.body, text="功能范围", padding=14)
                card.pack(fill="x", pady=6)
                for key, hint in ranges:
                    self._range_button(card, key, hint)
        if not leaves and not params and self.category not in {"productData", "myShop"}:
            ttk.Label(self.body, text="未找到匹配权限" if query else "当前后台未提供此分类权限", padding=20).pack(anchor="w")

        if self.busy:
            self._freeze_edit_controls(self.body)

    def _setting(self, parent: ttk.Frame, key: str, label: str, choices: tuple) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=5)
        ttk.Label(bar, text=label, width=20).pack(side="left")
        for text, value in choices:
            button = ttk.Radiobutton(bar, text=text, variable=self.setting_vars[key], value=value, command=lambda k=key: self._set_setting(k))
            button.pack(side="left", padx=6)
            if self.doc.locked:
                button.configure(state="disabled")

    def _set_setting(self, key: str) -> None:
        if self.doc and not self.busy:
            self.doc.settings[key] = self.setting_vars[key].get()
            if key == "limitProductAuth":
                self._sync_range_controls()
            if key == "allowMyShopLoginAuth":
                self._sync_permission_controls()
                self.notice.set("已禁止登录我的店铺，下方权限已锁定，保留原勾选状态" if not self.doc.category_editable("myShop")
                                else "已允许登录我的店铺，下方权限可编辑")
            self._summary()

    def _range_button(self, parent: ttk.Frame, key: str, hint: str) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=RANGE_LABELS[key], width=20).pack(side="left")
        count = len(self.doc.ranges.get(key, []))
        unavailable = key in self.doc.unavailable_ranges
        button = ttk.Button(row, text="后台未返回可核对范围" if unavailable else f"选择范围 · 已选 {count} 项",
                            command=lambda: self._choose_range(key))
        button.pack(side="left")
        self._range_controls[key] = button
        self._sync_range_controls()
        ttk.Label(parent, text=hint, foreground="#6b7785", wraplength=650).pack(anchor="w", padx=(0, 0), pady=(0, 5))

    def _range_editable(self, key: str) -> bool:
        """Unlimited product access preserves, but must not edit, stored categories."""
        return bool(self.doc and not self.busy and not self.doc.locked
                    and key not in self.doc.unavailable_ranges
                    and (key != "CashierProductAuths" or self.doc.settings.get("limitProductAuth") == "1"))

    def _sync_range_controls(self) -> None:
        for key, button in self._range_controls.items():
            if button.winfo_exists():
                button.configure(state="normal" if self._range_editable(key) else "disabled")

    def _choose_range(self, key: str) -> None:
        if not self.doc:
            return
        if key in self.doc.unavailable_ranges:
            self.notice.set(f"{RANGE_LABELS[key]}当前后台未返回可核对字段，暂不支持修改")
            return
        if not self._range_editable(key):
            return
        window = tk.Toplevel(self.window)
        window.withdraw()
        window.title(RANGE_LABELS[key])
        self.children.append(window)
        box = ttk.Frame(window, padding=14)
        box.pack(fill="both", expand=True)
        search = tk.StringVar(master=window, value="")
        ttk.Entry(box, textvariable=search).pack(fill="x", pady=(0, 8))
        frame = ttk.Frame(box)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=("selected", "name"), show="headings", selectmode="browse")
        tree.heading("selected", text="选择"); tree.heading("name", text=RANGE_LABELS[key])
        tree.column("selected", width=60, stretch=False); tree.column("name", width=470)
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True); bar.pack(side="right", fill="y")
        choices = dict(self.doc.choices[key])
        selected = set(self.doc.ranges[key])
        range_token, range_document = self.token, self.doc
        state = tk.StringVar(master=window, value="")
        ttk.Label(box, textvariable=state).pack(anchor="w", pady=8)
        def render(*_a: object) -> None:
            tree.delete(*tree.get_children())
            query = search.get().strip().casefold()
            for value, name in choices.items():
                if not query or query in name.casefold():
                    tree.insert("", "end", iid=value, values=("☑" if value in selected else "☐", name))
            state.set(f"已选 {len(selected)} 项 · 点击任意行勾选或取消")
        def toggle(event: tk.Event) -> str:
            value = tree.identify_row(event.y)
            if value:
                if value in selected:
                    selected.remove(value)
                else:
                    if key == "CashierProductAuths":
                        selected.clear() if value == "0" else selected.discard("0")
                    selected.add(value)
                render()
            return "break"
        tree.bind("<Button-1>", toggle)
        search.trace_add("write", render)
        buttons = ttk.Frame(box); buttons.pack(fill="x")
        def all_values() -> None:
            selected.update(v for v in choices if key != "CashierProductAuths" or v != "0")
            if key == "CashierProductAuths":
                selected.discard("0")
            render()
        ttk.Button(buttons, text="全选", command=all_values).pack(side="left")
        ttk.Button(buttons, text="清空", command=lambda: (selected.clear(), render())).pack(side="left", padx=6)
        def apply() -> None:
            if self.valid(range_token) and self._range_editable(key) and self.doc is range_document:
                self.doc.ranges[key] = sorted(selected)
                self._render(); self._summary()
            window.destroy()
        ttk.Button(buttons, text="确定", command=apply).pack(side="right")
        ttk.Button(buttons, text="取消", command=window.destroy).pack(side="right", padx=6)
        if key == "GiftProducts":
            def load_products() -> None:
                if self.busy:
                    return
                self._busy(True)
                state.set("正在只读加载商品目录…")
                token = self.token
                def loaded(products: list) -> None:
                    if not self.valid(token):
                        return
                    self._busy(False)
                    if not window.winfo_exists():
                        return
                    for row in products:
                        value = row.get("product_uid", "")
                        if value and value != "-":
                            choices[str(value)] = row.get("name", "-") + " / " + row.get("barcode", "-")
                    self.doc.choices[key] = list(choices.items())
                    # Add only observed products; never call the official UpdateIsGift write.
                    self.service.document.choices[key] = list(choices.items())
                    render()
                self.host.app.async_runner.submit(lambda: self.service.client.get_products(), loaded, lambda exc: self._error(token, exc))
            ttk.Button(buttons, text="读取商品目录", command=load_products).pack(side="left", padx=6)
        render()
        self._place_subwindow(window, 660, 520)

    def _place_subwindow(self, window: tk.Toplevel, width: int, height: int) -> None:
        window.transient(self.window)
        self.window.update_idletasks()
        x = self.window.winfo_rootx() + max(0, (self.window.winfo_width() - width) // 2)
        y = self.window.winfo_rooty() + max(0, (self.window.winfo_height() - height) // 2)
        window.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        if self.window.winfo_ismapped():
            window.deiconify()

    def preview(self, confirm: bool = False) -> None:
        if self.busy or not self.doc:
            return
        lines = self.doc.changes()
        if confirm and not lines:
            self.notice.set("没有需要保存的变更")
            return
        window = tk.Toplevel(self.window)
        window.withdraw()
        window.title("确认写入权限" if confirm else "权限修改清单")
        self.children.append(window)
        frame = ttk.Frame(window, padding=16); frame.pack(fill="both", expand=True)
        ttk.Label(frame, text=f"目标工号：{self.doc.number}  ·  {self.doc.name}", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w")
        ttk.Label(frame, text=f"共 {len(lines)} 项变更。仅写入此工号；保留密码、基础资料与关联角色。", wraplength=600, padding=(0, 10)).pack(anchor="w")
        box = ttk.Frame(frame); box.pack(fill="both", expand=True)
        text = tk.Text(box, wrap="word", font=("Microsoft YaHei UI", 10), relief="solid", borderwidth=1)
        bar = ttk.Scrollbar(box, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=bar.set)
        text.pack(side="left", fill="both", expand=True); bar.pack(side="right", fill="y")
        text.insert("1.0", "\n\n".join(lines) if lines else "没有未保存修改")
        text.configure(state="disabled")
        bottom = ttk.Frame(frame, padding=(0, 12, 0, 0)); bottom.pack(fill="x")
        if confirm:
            snapshot = self.doc.snapshot()
            preview_token, preview_service = self.token, self.service
            def commit() -> None:
                window.destroy()
                if (not self.valid(preview_token) or self.service is not preview_service
                        or not self.doc or self.doc.snapshot() != snapshot):
                    self.notice.set("权限已重新读取或修改，请重新预览并确认后保存")
                    return
                self._commit(snapshot)
            ttk.Button(bottom, text="确认写入后台", style="Primary.TButton", command=commit).pack(side="right")
        ttk.Button(bottom, text="取消" if confirm else "关闭", command=window.destroy).pack(side="right", padx=8)
        self._place_subwindow(window, 700, 540)

    def save(self) -> None:
        if not self.doc or self.busy:
            return
        if not self.doc.changes():
            self.notice.set("权限与上一次无差异")
            return
        try:
            self.doc.validate()
        except PermissionError as exc:
            self.notice.set(str(exc)); return
        self._commit(self.doc.snapshot())

    def _save_progress_changed(self, token: object, save_token: object, event: tuple[int, str]) -> None:
        """Apply worker phase notifications on Tk's main thread, never by timer."""
        if not self.valid(token) or not self.saving or save_token is not self._save_token:
            return
        percent, text = event
        self.save_progress.set(max(self.save_progress.get(), min(100, max(0, percent))))
        self.progress_text.set(f"权限更新进度 {self.save_progress.get()}% · {text}")

    def _commit(self, snapshot: dict) -> None:
        if self.closed or self.busy or not self.valid(self.token):
            return
        if not self.doc or not self.doc.changes():
            self.notice.set("权限与上一次无差异")
            return
        self.saving = True
        self._save_token = save_token = object()
        self.save_progress.set(0)
        self.progress_text.set("权限更新进度 0% · 正在校验修改")
        self._busy(True)
        self.notice.set("正在核对最新工号并写入权限，随后自动回读验证…")
        token = self.token
        service = self.service
        def saved(text: str) -> None:
            if not self.valid(token) or save_token is not self._save_token:
                return
            self.saving = False
            self._save_token = None
            # Keep existing controls, scroll position and focus after successful save.
            self.doc = deepcopy(service.document)
            self._busy(False)
            self._summary()
            self.save_progress.set(100)
            self.progress_text.set("权限更新进度 100% · 写入成功，回读核对一致")
            self.notice.set(text)
            self.host._set_status(text)
        self.host.app.async_runner.submit_progress(
            lambda progress: service.save(snapshot, progress), saved,
            lambda exc: self._error(token, exc) if save_token is self._save_token else None,
            lambda event: self._save_progress_changed(token, save_token, event))



class CashierPermissionsMixin:
    """Toolbar/context menu entrypoint and account-lifecycle cleanup."""
    def _open_cashier_permissions(self) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        editor = getattr(self, "_permission_editor", None)
        if editor and not editor.closed:
            self._set_status("请先完成或关闭当前收银员权限窗口")
            return
        selected = self._management_widgets["cashiers"]["tree"].selection()
        rows = self._management_rows.get("cashiers", [])
        if not selected or not selected[0].isdigit() or not 0 <= int(selected[0]) < len(rows):
            self._set_status("请先选择需要设置权限的收银员工号", error=True)
            return
        row = rows[int(selected[0])]
        if not row.get("_cashier_id") or not row.get("_user_id"):
            self._set_status("当前行缺少后台标识，请重新获取收银员资料", error=True)
            return
        service = CashierPermissionService(self.app.get_client())
        self._permission_editor = PermissionWindow(self, row, service)

    def _stop_cashier_permissions(self) -> None:
        editor = getattr(self, "_permission_editor", None)
        if editor:
            editor.close(force=True)
