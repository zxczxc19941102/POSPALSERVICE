"""Tk mini-app configuration tab; all network work stays in AsyncRunner."""
from __future__ import annotations

from collections.abc import Callable
import tkinter as tk
import time
from tkinter import ttk

from miniapp import MiniAppSnapshot, PaymentConfig


class MiniAppPanelMixin:
    """New UI isolated from the existing product/member/promotion panels."""

    def _build_miniapp_panel(self) -> None:
        self._miniapp_snapshot: MiniAppSnapshot | None = None
        self._miniapp_token: object | None = None
        self._miniapp_busy = False
        self._miniapp_poll_after: str | None = None
        self._miniapp_poll_token: object | None = None
        self._miniapp_poll_busy = False
        self._miniapp_poll_account = ""
        self._miniapp_countdown_after: str | None = None
        self._miniapp_countdown_deadline: float | None = None
        self._miniapp_countdown_message = ""
        self._miniapp_windows: list[tk.Toplevel] = []
        self._miniapp_release_tooltip_after: str | None = None
        self._miniapp_release_tooltip: tk.Toplevel | None = None
        self._miniapp_release_tooltip_target: tuple[str, str] | None = None
        self.miniapp_panel = panel = ttk.Frame(self.catalog_pane, padding=6)
        self.catalog_pane.add(panel, text="小程序装修")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1, minsize=100, uniform="miniapp_tables")
        panel.rowconfigure(4, weight=1, minsize=100, uniform="miniapp_tables")
        toolbar = ttk.Frame(panel)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 2))
        toolbar.columnconfigure(1, weight=1)
        self.miniapp_fetch_btn = ttk.Button(toolbar, text="获取小程序配置", style="Primary.TButton", command=self._on_fetch_miniapp)
        self.miniapp_fetch_btn.grid(row=0, column=0, sticky="w")
        self.miniapp_status_var = tk.StringVar(master=self, value="请先登录")
        status_label = ttk.Label(toolbar, textvariable=self.miniapp_status_var)
        status_label.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        status_label.bind("<Configure>", lambda e: status_label.configure(wraplength=max(100, e.width)))
        self.miniapp_origin_var = tk.StringVar(master=self, value="装修地址：登录后动态读取")
        address = ttk.Label(panel, textvariable=self.miniapp_origin_var)
        address.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        address.bind("<Configure>", lambda e: address.configure(wraplength=max(220, e.width)))

        payments = ttk.LabelFrame(panel, text="支付配置（右键查看参数，密钥默认隐藏）", padding=4)
        payments.grid(row=2, column=0, sticky="nsew", pady=(0, 3))
        self.miniapp_pay_tree = self._miniapp_table(payments, (
            ("config_id", "配置ID", 100), ("app_id", "小程序ID(AppID)", 260),
            ("app_type", "AppType", 90), ("secret", "密钥(AppSecret)", 180)), height=3)
        self.miniapp_pay_menu = tk.Menu(self.miniapp_pay_tree, tearoff=False)
        self.miniapp_pay_menu.add_command(label="查看支付参数", command=self._show_miniapp_payment)
        self.miniapp_pay_tree.bind("<Button-3>", self._miniapp_payment_menu)
        self.miniapp_pay_tree.bind("<Double-1>", lambda e: self._miniapp_open_row(e, self._show_miniapp_payment))
        ttk.Label(toolbar, text="仅查询，不保存或发布", foreground="#666666").grid(
            row=0, column=2, sticky="e", padx=(8, 0))
        releases = ttk.LabelFrame(panel, text="发布配置（右键查看明细和接口识别结果）", padding=4)
        releases.grid(row=4, column=0, sticky="nsew")
        self.miniapp_release_tree = self._miniapp_table(releases, (
            ("operations", "操作", 180), ("status", "状态", 140), ("submit_version", "提审版本", 120),
            ("name", "小程序名称", 220), ("online_version", "线上版本", 120),
            ("published_at", "最近发布时间", 170), ("app_id", "小程序ID", 200),
            ("app_type", "APPTYPE", 80)), height=5)
        self.miniapp_release_menu = tk.Menu(self.miniapp_release_tree, tearoff=False)
        self.miniapp_release_menu.add_command(label="\u914d\u7f6e", command=self._show_miniapp_release)
        self.miniapp_release_menu.add_command(label="\u63d0\u4ea4\u5ba1\u6838", command=self._show_miniapp_submit_help)
        self.miniapp_release_menu.add_separator()
        self.miniapp_release_menu.add_command(label="\u67e5\u770b\u53d1\u5e03\u660e\u7ec6", command=self._show_miniapp_release)
        self.miniapp_release_tree.bind("<Motion>", self._miniapp_release_motion)
        self.miniapp_release_tree.bind("<Leave>", self._hide_miniapp_release_tooltip)
        self.miniapp_release_tree.bind("<Button-3>", self._miniapp_release_context_menu)
        self.miniapp_release_tree.bind("<Double-1>", lambda e: self._miniapp_open_row(e, self._show_miniapp_release))

    def _miniapp_table(self, parent: ttk.Frame, columns: tuple, *, height: int) -> ttk.Treeview:
        """Independent horizontal/vertical scrollbars for each configuration list."""
        tree = ttk.Treeview(parent, columns=tuple(c[0] for c in columns), show="headings", height=height, selectmode="browse")
        tree.bind("<Button-1>", self._miniapp_toggle_selection)
        for key, title, width in columns:
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=70, stretch=True, anchor="w")
        ybar = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(parent, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        parent.rowconfigure(0, weight=1)
        parent.columnconfigure(0, weight=1)
        return tree

    def _miniapp_toggle_selection(self, event: tk.Event) -> str | None:
        """Toggle a clicked row without interfering with headings or column resizing."""
        tree = event.widget
        if tree.identify_region(event.x, event.y) not in ("cell", "tree"):
            return None
        row = tree.identify_row(event.y)
        if row and row != "empty":
            if tree is getattr(self, "miniapp_release_tree", None) and tree.identify_column(event.x) == "#1":
                tree.selection_set(row)
                tree.focus(row)
                self._show_miniapp_release()
                return "break"
            tree.focus_set()
            tree.focus(row)
            if row in tree.selection():
                tree.selection_remove(row)
            else:
                tree.selection_set(row)
        # Suppress the class binding, which would immediately select it again.
        return "break"

    @staticmethod
    def _miniapp_open_row(event: tk.Event, show_detail: Callable[[], None]) -> str | None:
        """Double-click opens the clicked row even if the first click deselected it."""
        tree = event.widget
        if tree.identify_region(event.x, event.y) not in ("cell", "tree"):
            return None
        row = tree.identify_row(event.y)
        if row and row != "empty":
            tree.selection_set(row)
            tree.focus(row)
            show_detail()
        return "break"

    def _sync_miniapp_button(self) -> None:
        if hasattr(self, "miniapp_fetch_btn"):
            self.miniapp_fetch_btn.configure(state="normal" if self._logged_in and not self._miniapp_busy else "disabled")

    def _stop_miniapp_polling(self) -> None:
        """Stop release polling when the tab is hidden or account state changes."""
        if self._miniapp_poll_after is not None:
            try:
                self.after_cancel(self._miniapp_poll_after)
            except tk.TclError:
                pass
            self._miniapp_poll_after = None
        if self._miniapp_countdown_after is not None:
            try:
                self.after_cancel(self._miniapp_countdown_after)
            except tk.TclError:
                pass
            self._miniapp_countdown_after = None
        self._miniapp_countdown_deadline = None
        self._miniapp_countdown_message = ""
        self._miniapp_poll_token = None
        self._miniapp_poll_busy = False
        self._miniapp_poll_account = ""

    def _activate_miniapp_panel(self) -> None:
        """Refresh immediately on entry, then poll only while this tab is visible."""
        if not self._logged_in or not self._miniapp_snapshot:
            return
        self._stop_miniapp_polling()
        token = self._miniapp_poll_token = object()
        self._miniapp_poll_account = self._account_key()
        self._schedule_miniapp_poll(token, delay_ms=0)

    def _schedule_miniapp_poll(self, token: object, *, delay_ms: int = 5000) -> None:
        if token is not self._miniapp_poll_token or not self._logged_in:
            return
        if self._account_key() != self._miniapp_poll_account:
            self._stop_miniapp_polling()
            return
        delay_ms = max(0, delay_ms)
        if self._miniapp_poll_after is not None:
            try:
                self.after_cancel(self._miniapp_poll_after)
            except tk.TclError:
                pass
        self._miniapp_poll_after = self.after(delay_ms, lambda: self._poll_miniapp_releases(token))
        self._miniapp_countdown_message = self.miniapp_status_var.get().split("\uff1b", 1)[0]
        self._miniapp_countdown_deadline = time.monotonic() + delay_ms / 1000
        if delay_ms > 0:
            self._update_miniapp_refresh_countdown(token)

    def _update_miniapp_refresh_countdown(self, token: object) -> None:
        """Render a one-second countdown without changing the five-second poll cadence."""
        if (token is not self._miniapp_poll_token or not self._logged_in
                or self._miniapp_countdown_deadline is None):
            self._miniapp_countdown_after = None
            return
        remaining = max(0, int((self._miniapp_countdown_deadline - time.monotonic()) + 0.999))
        self.miniapp_status_var.set(
            f"{self._miniapp_countdown_message}\uff1b{remaining}\u79d2\u540e\u81ea\u52a8\u5237\u65b0")
        if remaining == 0:
            self._miniapp_countdown_after = None
            return
        self._miniapp_countdown_after = self.after(
            min(1000, max(1, int((self._miniapp_countdown_deadline - time.monotonic()) * 1000))),
            lambda: self._update_miniapp_refresh_countdown(token))

    def _poll_miniapp_releases(self, token: object) -> None:
        self._miniapp_poll_after = None
        if self._miniapp_countdown_after is not None:
            try:
                self.after_cancel(self._miniapp_countdown_after)
            except tk.TclError:
                pass
            self._miniapp_countdown_after = None
        self._miniapp_countdown_deadline = None
        if token is not self._miniapp_poll_token or not self._logged_in or not self._miniapp_snapshot:
            return
        if self._account_key() != self._miniapp_poll_account:
            self._stop_miniapp_polling()
            return
        if self._miniapp_poll_busy or self._miniapp_busy:
            self._schedule_miniapp_poll(token)
            return
        client = self.app.get_client()
        account = self._account_key()
        self.miniapp_status_var.set("\u6b63\u5728\u5237\u65b0\u53d1\u5e03\u914d\u7f6e\u2026")
        self._miniapp_poll_busy = True
        next_due = time.monotonic() + 5.0
        def schedule_next() -> None:
            delay_ms = max(0, int((next_due - time.monotonic()) * 1000))
            self._schedule_miniapp_poll(token, delay_ms=delay_ms)
        def current() -> bool:
            matches = (token is self._miniapp_poll_token and self._logged_in
                       and account == self._account_key() and self.app.get_client() is client)
            if not matches and token is self._miniapp_poll_token:
                self._stop_miniapp_polling()
            return matches
        def success(rows: list[dict[str, str]]) -> None:
            if current():
                self._miniapp_poll_busy = False
                self._miniapp_snapshot.releases = rows
                self._render_miniapp_releases(self._miniapp_snapshot)
                self.miniapp_status_var.set(
                    f"\u652f\u4ed8\u914d\u7f6e\uff1a{len(self._miniapp_snapshot.payments)} \u6761"
                    f"\uff1b\u53d1\u5e03\u914d\u7f6e\uff1a{len(rows)} \u6761")
                schedule_next()
        def failure(_exc: Exception) -> None:
            if current():
                self._miniapp_poll_busy = False
                self.miniapp_status_var.set("\u53d1\u5e03\u914d\u7f6e\u5237\u65b0\u5931\u8d25\uff0c\u4fdd\u7559\u4e0a\u6b21\u7ed3\u679c")
                schedule_next()
        self.app.async_runner.submit(client.refresh_miniapp_releases, success, failure)

    def _render_miniapp_releases(self, snapshot: MiniAppSnapshot) -> None:
        """Replace only release rows and preserve a still-valid selection."""
        self._hide_miniapp_release_tooltip()
        tree = self.miniapp_release_tree
        selected = tree.selection()
        if tree.get_children():
            tree.delete(*tree.get_children())
        columns = tree["columns"]
        for index, row in enumerate(snapshot.releases):
            tree.insert("", "end", iid=str(index), values=tuple(row.get(c, "-") for c in columns))
        if not snapshot.releases:
            tree.insert("", "end", iid="empty", values=("?",) * len(columns))
        if selected and selected[0] != "empty" and tree.exists(selected[0]):
            tree.selection_set(selected[0])

    def _clear_miniapp_data(self) -> None:
        """Forget secrets and close sensitive windows at every account boundary."""
        if not hasattr(self, "miniapp_pay_tree"):
            return
        self._miniapp_snapshot = None
        self._miniapp_token = None
        self._miniapp_busy = False
        self._hide_miniapp_release_tooltip()
        self._stop_miniapp_polling()
        for window in self._miniapp_windows[:]:
            if window.winfo_exists():
                window.destroy()
        self._miniapp_windows.clear()
        for tree in (self.miniapp_pay_tree, self.miniapp_release_tree):
            if tree.get_children():
                tree.delete(*tree.get_children())
        self.miniapp_origin_var.set("装修地址：登录后动态读取")
        self.miniapp_status_var.set("尚未读取" if self._logged_in else "请先登录")
        self._sync_miniapp_button()

    def _on_fetch_miniapp(self) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if self._miniapp_busy:
            return
        self._clear_miniapp_data()
        client = self.app.get_client()
        token = self._miniapp_token = object()
        account = self._account_key()
        self._miniapp_busy = True
        self._sync_miniapp_button()
        self.miniapp_status_var.set("正在识别装修地址…")

        def current() -> bool:
            return self._logged_in and token is self._miniapp_token and account == self._account_key() and self.app.get_client() is client

        def progress(message: str) -> None:
            if current():
                self.miniapp_status_var.set(message)

        def success(snapshot: MiniAppSnapshot) -> None:
            if current():
                self._miniapp_busy = False
                self._miniapp_token = None
                self._miniapp_snapshot = snapshot
                self._render_miniapp(snapshot)
                self._sync_miniapp_button()

        def failure(_exc: Exception) -> None:
            if current():
                self._miniapp_busy = False
                self._miniapp_token = None
                # Error details are intentionally not echoed: SSO failures can
                # carry a token-bearing URL from requests or a server message.
                message = "读取失败，请检查登录状态、账号权限或网络后重试"
                self.miniapp_status_var.set(message)
                self._set_status("小程序配置" + message, error=True)
                self._sync_miniapp_button()

        self.app.async_runner.submit_progress(client.get_miniapp_configuration, success, failure, progress)

    def _render_miniapp(self, snapshot: MiniAppSnapshot) -> None:
        """Never insert a secret into a tree cell, status label or raw JSON view."""
        self.miniapp_origin_var.set("装修地址：" + snapshot.origin + "/wkbv2")
        for index, config in enumerate(snapshot.payments):
            secret = "已读取（右键查看）" if config.app_secret else "无" if config.editable else "未检测到编辑入口"
            self.miniapp_pay_tree.insert("", "end", iid=str(index), values=(config.config_id, config.app_id, config.app_type, secret))
        if not snapshot.payments:
            self.miniapp_pay_tree.insert("", "end", iid="empty", values=("无", "无", "无", "无"))
        self._render_miniapp_releases(snapshot)
        self.miniapp_status_var.set(f"\u652f\u4ed8\u914d\u7f6e\uff1a{len(snapshot.payments)} \u6761\uff1b\u53d1\u5e03\u914d\u7f6e\uff1a{len(snapshot.releases)} \u6761")
        if self.catalog_pane.select() == str(self.miniapp_panel):
            self._activate_miniapp_panel()

    def _miniapp_payment_menu(self, event: tk.Event) -> None:
        self._miniapp_context_menu(event, self.miniapp_pay_tree, self.miniapp_pay_menu)

    def _miniapp_release_context_menu(self, event: tk.Event) -> None:
        self._miniapp_context_menu(event, self.miniapp_release_tree, self.miniapp_release_menu)

    def _miniapp_release_motion(self, event: tk.Event) -> None:
        """Show observed audit metadata while hovering a failed or in-progress audit cell."""
        tree = self.miniapp_release_tree
        row_id = tree.identify_row(event.y)
        if (tree.identify_region(event.x, event.y) != "cell"
                or tree.identify_column(event.x) != "#2" or not row_id or row_id == "empty"
                or self._miniapp_snapshot is None):
            self._hide_miniapp_release_tooltip()
            return
        try:
            row = self._miniapp_snapshot.releases[int(row_id)]
        except (ValueError, IndexError):
            self._hide_miniapp_release_tooltip()
            return
        content = row.get("audit_tooltip", "")
        if not content:
            self._hide_miniapp_release_tooltip()
            return
        target = (row_id, content)
        if target == self._miniapp_release_tooltip_target:
            return
        self._hide_miniapp_release_tooltip()
        self._miniapp_release_tooltip_target = target
        x_root, y_root = event.x_root, event.y_root
        self._miniapp_release_tooltip_after = tree.after(
            350, lambda: self._show_miniapp_release_tooltip(target, x_root, y_root))

    def _show_miniapp_release_tooltip(self, target: tuple[str, str], x_root: int, y_root: int) -> None:
        self._miniapp_release_tooltip_after = None
        if (target != self._miniapp_release_tooltip_target or not self._logged_in
                or self._miniapp_snapshot is None):
            return
        tooltip = tk.Toplevel(self.winfo_toplevel())
        tooltip.withdraw()
        tooltip.overrideredirect(True)
        tooltip.transient(self.winfo_toplevel())
        label = tk.Label(
            tooltip, text=target[1], justify="left", anchor="w", wraplength=460,
            background="#FFFDF7", foreground="#303133", relief="solid", borderwidth=1,
            padx=12, pady=10, font=("Microsoft YaHei UI", 9))
        label.pack(fill="both", expand=True)
        tooltip.update_idletasks()
        width = tooltip.winfo_reqwidth()
        height = tooltip.winfo_reqheight()
        screen_width = tooltip.winfo_screenwidth()
        screen_height = tooltip.winfo_screenheight()
        x = min(max(4, x_root + 14), max(4, screen_width - width - 4))
        y = min(max(4, y_root + 18), max(4, screen_height - height - 4))
        tooltip.geometry(f"+{x}+{y}")
        tooltip.deiconify()
        self._miniapp_release_tooltip = tooltip

    def _hide_miniapp_release_tooltip(self, _event: tk.Event | None = None) -> None:
        """Cancel pending hover work and destroy only the tooltip window."""
        tree = getattr(self, "miniapp_release_tree", None)
        if self._miniapp_release_tooltip_after and tree is not None:
            try:
                tree.after_cancel(self._miniapp_release_tooltip_after)
            except tk.TclError:
                pass
        self._miniapp_release_tooltip_after = None
        self._miniapp_release_tooltip_target = None
        tooltip = self._miniapp_release_tooltip
        self._miniapp_release_tooltip = None
        if tooltip is not None:
            try:
                if tooltip.winfo_exists():
                    tooltip.destroy()
            except tk.TclError:
                pass

    @staticmethod
    def _miniapp_context_menu(event: tk.Event, tree: ttk.Treeview, menu: tk.Menu) -> None:
        row = tree.identify_row(event.y)
        if not row or row == "empty":
            return
        tree.selection_set(row)
        tree.focus(row)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _selected_miniapp_payment(self) -> PaymentConfig | None:
        selection = self.miniapp_pay_tree.selection()
        if not self._logged_in or not self._miniapp_snapshot or not selection or selection[0] == "empty":
            return None
        index = int(selection[0])
        return self._miniapp_snapshot.payments[index] if index < len(self._miniapp_snapshot.payments) else None

    def _show_miniapp_payment(self) -> None:
        config = self._selected_miniapp_payment()
        if config is None:
            return
        window = tk.Toplevel(self)
        window.title("支付配置参数（只读）")
        self._miniapp_windows.append(window)
        body = ttk.Frame(window, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        for index, (label, value) in enumerate((("配置ID", config.config_id), ("小程序ID(AppID)", config.app_id), ("AppType", config.app_type))):
            ttk.Label(body, text=label).grid(row=index, column=0, sticky="w", pady=7, padx=(0, 12))
            entry = ttk.Entry(body, width=48)
            entry.insert(0, value)
            entry.configure(state="readonly")
            entry.grid(row=index, column=1, sticky="ew")
        ttk.Label(body, text="密钥(AppSecret)").grid(row=3, column=0, sticky="w", pady=7, padx=(0, 12))
        secret = ttk.Entry(body, width=48, show="●")
        secret.insert(0, config.app_secret if config.app_secret else "无")
        secret.configure(state="readonly")
        secret.grid(row=3, column=1, sticky="ew")
        revealed = tk.BooleanVar(master=window, value=False)

        def copy_secret(_event: tk.Event | None = None) -> str:
            """Recheck visibility at execution time, not only when opening the menu."""
            if revealed.get() and not secret.cget("show") and config.app_secret:
                try:
                    secret.clipboard_clear()
                    secret.clipboard_append(config.app_secret)
                except tk.TclError:
                    self._set_status("复制失败，请稍后重试", error=True)
            return "break"

        copy_menu = tk.Menu(secret, tearoff=False)
        copy_menu.add_command(label="复制密钥", command=copy_secret)

        def show_copy_menu(event: tk.Event) -> str:
            enabled = revealed.get() and not secret.cget("show") and bool(config.app_secret)
            copy_menu.entryconfigure(0, state="normal" if enabled else "disabled")
            try:
                copy_menu.tk_popup(event.x_root, event.y_root)
            finally:
                copy_menu.grab_release()
            return "break"

        secret.bind("<Button-3>", show_copy_menu)
        secret.bind("<<Copy>>", copy_secret)
        secret.bind("<<Cut>>", lambda _event: "break")
        ttk.Checkbutton(body, text="显示密钥（仅本次窗口）", variable=revealed,
                        command=lambda: secret.configure(show="" if revealed.get() else "●")).grid(row=4, column=1, sticky="w", pady=8)
        ttk.Label(body, text="不写入配置或日志；复制后请妥善保管剪贴板。", foreground="#666666").grid(row=5, column=0, columnspan=2, sticky="w", pady=8)
        self._place_child_window(window, 620, 300)

    def _show_miniapp_release(self) -> None:
        """Open an account-scoped native detail window with its own refresh loop."""
        selection = self.miniapp_release_tree.selection()
        snapshot = self._miniapp_snapshot
        if not self._logged_in or not snapshot or not selection or selection[0] == "empty":
            return
        index = int(selection[0])
        if index >= len(snapshot.releases):
            return
        row = dict(snapshot.releases[index])
        app_id, store_token = row.get("app_id", ""), row.get("store_token", "")
        if app_id in ("", "-") or store_token in ("", "-"):
            self._set_status("\u540e\u53f0\u672a\u8fd4\u56de\u8be6\u60c5\u8def\u7531\u53c2\u6570\uff0c\u672a\u6253\u5f00\u914d\u7f6e\u7a97\u53e3", error=True)
            return
        self._open_miniapp_release_window(row, snapshot.origin, app_id, store_token)

    def _open_miniapp_release_window(self, row: dict[str, str], origin: str,
                                     app_id: str, store_token: str) -> None:
        """Create an independent native window; all network work stays off Tk."""
        client = self.app.get_client()
        account = self._account_key()
        token = object()
        window = tk.Toplevel(self)
        window.title("\u5c0f\u7a0b\u5e8f\u53d1\u5e03\u914d\u7f6e - " + row.get("name", ""))
        self._miniapp_windows.append(window)
        state = {"after": None, "busy": False, "closed": False, "sequence": 0}

        body = ttk.Frame(window, padding=14)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        ttk.Label(body, text="\u53d1\u5e03\u914d\u7f6e\u8be6\u60c5", font=("Microsoft YaHei UI", 12, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        labels = (("\u5c0f\u7a0b\u5e8f\u540d\u79f0", "name", row.get("name", "-")), ("\u5c0f\u7a0b\u5e8fID", "app_id", app_id),
                  ("\u5f53\u524d\u72b6\u6001", "status", row.get("status", "-")),
                  ("\u63d0\u5ba1\u7248\u672c", "submit_version", row.get("submit_version", "-")),
                  ("\u7ebf\u4e0a\u7248\u672c", "online_version", row.get("online_version", "-")),
                  ("\u6700\u8fd1\u53d1\u5e03\u65f6\u95f4", "published_at", row.get("published_at", "-")))
        values: dict[str, ttk.Label] = {}
        for index, (label, key, value) in enumerate(labels, 1):
            ttk.Label(body, text=label + "\uff1a").grid(row=index, column=0, sticky="w", pady=4)
            value_label = ttk.Label(body, text=value, wraplength=430)
            value_label.grid(row=index, column=1, sticky="w", pady=4)
            values[key] = value_label

        detail_frame = ttk.LabelFrame(body, text="\u914d\u7f6e\u8be6\u60c5", padding=8)
        detail_frame.grid(row=7, column=0, columnspan=2, sticky="nsew", pady=(8, 4))
        detail_frame.columnconfigure(1, weight=1)
        detail_values: dict[str, ttk.Label] = {}
        for index, (key, title) in enumerate((("authorization", "\u8d26\u53f7\u6388\u6743"),
                                               ("privacy", "\u9690\u79c1\u4fdd\u62a4"),
                                               ("interfaces", "\u5df2\u6388\u6743\u63a5\u53e3"))):
            ttk.Label(detail_frame, text=title + "\uff1a").grid(row=index, column=0, sticky="nw", padx=(0, 8), pady=3)
            label = ttk.Label(detail_frame, text="\u6b63\u5728\u8bfb\u53d6\u2026", wraplength=455, justify="left")
            label.grid(row=index, column=1, sticky="w", pady=3)
            detail_values[key] = label
        status_line = tk.StringVar(value="\u6b63\u5728\u8bfb\u53d6\u53d1\u5e03\u914d\u7f6e\u2026")
        ttk.Label(body, textvariable=status_line, foreground="#666666").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(6, 8))
        buttons = ttk.Frame(body)
        buttons.grid(row=9, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="\u63d0\u4ea4\u5ba1\u6838", command=lambda: self._show_miniapp_submit_help(window)).pack(
            side="left", padx=(0, 8))
        ttk.Button(buttons, text="\u5237\u65b0", command=lambda: refresh(0)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="\u5173\u95ed", command=lambda: close()).pack(side="left")

        def current() -> bool:
            return (not state["closed"] and window.winfo_exists()
                    and token is not None and account == self._account_key()
                    and self._logged_in and self.app.get_client() is client)

        def close() -> None:
            if state["closed"]:
                return
            state["closed"] = True
            if state["after"] is not None:
                try:
                    window.after_cancel(state["after"])
                except tk.TclError:
                    pass
                state["after"] = None
            if window in self._miniapp_windows:
                self._miniapp_windows.remove(window)
            if window.winfo_exists():
                window.destroy()

        def schedule() -> None:
            if current() and state["after"] is None:
                state["after"] = window.after(5000, lambda: refresh(0))

        def work() -> tuple[list[dict[str, str]], dict[str, str]]:
            return client.refresh_miniapp_releases(), client.get_miniapp_release_detail(app_id, store_token)

        def refresh(_delay: int = 0) -> None:
            if not current() or state["busy"]:
                return
            if state["after"] is not None:
                try:
                    window.after_cancel(state["after"])
                except tk.TclError:
                    pass
                state["after"] = None
            state["busy"] = True
            state["sequence"] += 1
            request_id = state["sequence"]
            status_line.set("\u6b63\u5728\u8bfb\u53d6\u540e\u53f0\u53d1\u5e03\u72b6\u6001\u2026")

            def success(result: tuple[list[dict[str, str]], dict[str, str]]) -> None:
                if not current() or request_id != state["sequence"]:
                    return
                state["busy"] = False
                rows, detail = result
                latest = next((item for item in rows if item.get("app_id") == app_id), None)
                if latest is None:
                    status_line.set("\u540e\u53f0\u672a\u8fd4\u56de\u5f53\u524d\u5c0f\u7a0b\u5e8f\uff0c\u4fdd\u7559\u7a97\u53e3\u5e76\u7ee7\u7eed\u68c0\u67e5")
                else:
                    row.update(latest)
                    for key, label in values.items():
                        label.configure(text=latest.get(key, "-"))
                    status_line.set("\u5df2\u540c\u6b65\u540e\u53f0\u72b6\u6001\uff1b\u7a97\u53e3\u6253\u5f00\u671f\u95f4\u6bcf5\u79d2\u5237\u65b0")
                for key, label in detail_values.items():
                    label.configure(text=detail.get(key, "-"))
                schedule()

            def failure(_exc: Exception) -> None:
                if not current() or request_id != state["sequence"]:
                    return
                state["busy"] = False
                status_line.set("\u5237\u65b0\u5931\u8d25\uff0c\u4fdd\u7559\u4e0a\u6b21\u7ed3\u679c\uff1b5\u79d2\u540e\u91cd\u8bd5")
                schedule()

            self.app.async_runner.submit(work, success, failure)

        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Escape>", lambda _event: close())
        self._place_child_window(window, 700, 510)
        refresh(0)

    def _show_miniapp_submit_help(self, parent: tk.Misc | None = None) -> None:
        """Match the official list action: show guidance; it does not submit data."""
        window = tk.Toplevel(parent or self)
        window.title("\u63d0\u4ea4\u5ba1\u6838")
        self._miniapp_windows.append(window)
        body = ttk.Frame(window, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="\u63d0\u4ea4\u5ba1\u6838\u8bf4\u660e", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(0, 10))
        ttk.Label(body, text=(
            "\u4e3a\u4e86\u66f4\u5feb\u901f\u901a\u8fc7\u5ba1\u6838\uff0c\u8bf7\u63d0\u4f9b\u94f6\u8c79\u8d26\u53f7\u7b49\u76f8\u5173\u4fe1\u606f\uff0c\n"
            "\u5fae\u4fe1\u626b\u7801\u8054\u7cfb\u94f6\u8c79\u552e\u540e\u534f\u52a9\u5904\u7406\uff0c\u8c22\u8c22\uff01\n\n"
            "\u540e\u53f0\u5f53\u524d\u201c\u63d0\u4ea4\u5ba1\u6838\u201d\u5165\u53e3\u53ea\u663e\u793a\u6b64\u8bf4\u660e\uff0c\u4e0d\u4f1a\u63d0\u4ea4\u5ba1\u6838\u8bf7\u6c42\u3002"),
            justify="left", wraplength=440).pack(fill="x", anchor="w")
        ttk.Button(body, text="\u77e5\u9053\u4e86", command=lambda: close_help()).pack(anchor="e", pady=(14, 0))

        def close_help(_event: tk.Event | None = None) -> str:
            if window in self._miniapp_windows:
                self._miniapp_windows.remove(window)
            if window.winfo_exists():
                window.destroy()
            return "break"

        window.protocol("WM_DELETE_WINDOW", lambda: close_help())
        window.bind("<Escape>", close_help)
        self._place_child_window(window, 500, 220)
