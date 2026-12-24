"""Small incremental panels for backend lists and account-profile editing."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from management import COLUMNS, TITLES, ManagementReader
from profile_edit import ProfileWriter
from profile_binding import BINDING_SAVED
from binding_preload import WarmProfileVerification, binding_snapshot
from mobile_verification import MobileVerification, checked_origin, session_cookies
from cashier_permissions_ui import CashierPermissionsMixin


class BackendPanelMixin(CashierPermissionsMixin):
    """Reuse the host Session, async queue, account generation and child placement."""

    def _build_backend_panel(self) -> None:
        self._profile_browser: MobileVerification | None = None
        self._profile_preloaded: WarmProfileVerification | None = None
        self._management_tokens: dict[str, object] = {}
        self._management_rows: dict[str, list[dict]] = {}
        self._management_widgets: dict[str, dict] = {}
        self._management_jobs: dict[str, str] = {}
        self._profile_windows: list[tk.Toplevel] = []
        self._profile_token: object | None = None
        self._profile_code_times: dict[tuple, float] = {}
        panel = ttk.Frame(self.catalog_pane)
        self.catalog_pane.add(panel, text="后台资料")
        self.backend_pane = ttk.Notebook(panel)
        self.backend_pane.pack(fill="both", expand=True, padx=8, pady=8)
        for kind, title in TITLES.items():
            page = ttk.Frame(self.backend_pane)
            self.backend_pane.add(page, text=title)
            toolbar = ttk.Frame(page, padding=(0, 6))
            toolbar.pack(fill="x")
            button = ttk.Button(toolbar, text="获取" + title, style="Primary.TButton", command=lambda k=kind: self._fetch_management(k))
            button.pack(side="left")
            if kind == "cashiers":
                ttk.Button(toolbar, text="设置收银员权限", style="Primary.TButton", command=self._open_cashier_permissions).pack(side="left", padx=(8, 0))
            search = tk.StringVar(master=self, value="")
            entry = ttk.Entry(toolbar, textvariable=search, width=28)
            entry.pack(side="left", padx=8)
            ttk.Label(toolbar, text="关键词搜索").pack(side="left")
            status = tk.StringVar(master=self, value="尚未获取")
            ttk.Label(toolbar, textvariable=status, foreground="#536477").pack(side="right")
            tablebox = ttk.Frame(page)
            tablebox.pack(fill="both", expand=True)
            columns = COLUMNS[kind]
            tree = ttk.Treeview(tablebox, columns=tuple(k for k, _ in columns), show="headings", height=10, selectmode="browse")
            for key, label in columns:
                tree.heading(key, text=label)
                tree.column(key, width=125, minwidth=75, anchor="w")
            ybar = ttk.Scrollbar(tablebox, orient="vertical", command=tree.yview)
            xbar = ttk.Scrollbar(tablebox, orient="horizontal", command=tree.xview)
            tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
            tree.grid(row=0, column=0, sticky="nsew")
            ybar.grid(row=0, column=1, sticky="ns")
            xbar.grid(row=1, column=0, sticky="ew")
            tablebox.rowconfigure(0, weight=1)
            tablebox.columnconfigure(0, weight=1)
            self._management_widgets[kind] = {"tree": tree, "status": status, "search": search, "button": button}
            search.trace_add("write", lambda *_args, k=kind: self._filter_management(k))
            entry.bind("<Return>", lambda _e, k=kind: self._filter_management(k))
            menu = tk.Menu(tree, tearoff=False)
            menu.add_command(label="查看明细", command=lambda k=kind: self._management_detail(k))
            if kind == "cashiers":
                menu.add_command(label="设置收银员权限", command=self._open_cashier_permissions)
            self._management_widgets[kind]["menu"] = menu
            tree.bind("<Button-3>", lambda event, k=kind: self._management_menu(event, k))
            tree.bind("<Double-1>", lambda event, k=kind: self._management_open_row(event, k))

    def _fetch_management(self, kind: str) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if kind in self._management_tokens:
            return
        self._cancel_management_render(kind)
        tree = self._management_widgets[kind]["tree"]
        tree.delete(*tree.get_children())
        self._management_rows[kind] = []
        token = object()
        self._management_tokens[kind] = token
        account = self._account_key()
        client = self.app.get_client()
        self._management_widgets[kind]["button"].configure(state="disabled")
        self._management_widgets[kind]["status"].set("正在获取…")
        self.app.async_runner.submit_progress(
            lambda progress: ManagementReader(client).fetch(kind, progress),
            lambda rows: self._management_loaded(kind, token, account, rows),
            lambda exc: self._management_failed(kind, token, account, exc),
            lambda msg: self._management_progress(kind, token, account, msg))

    def _management_valid(self, kind: str, token: object, account: str) -> bool:
        return self._logged_in and self._account_key() == account and self._management_tokens.get(kind) is token

    def _management_progress(self, kind: str, token: object, account: str, message: str) -> None:
        if self._management_valid(kind, token, account):
            self._management_widgets[kind]["status"].set(message)

    def _management_loaded(self, kind: str, token: object, account: str, rows: list[dict]) -> None:
        if not self._management_valid(kind, token, account):
            return
        self._management_tokens.pop(kind, None)
        self._management_widgets[kind]["button"].configure(state="normal")
        self._management_rows[kind] = rows
        self._filter_management(kind)

    def _management_failed(self, kind: str, token: object, account: str, exc: Exception) -> None:
        if not self._management_valid(kind, token, account):
            return
        self._management_tokens.pop(kind, None)
        self._management_widgets[kind]["button"].configure(state="normal")
        self._management_widgets[kind]["status"].set("获取失败，请重试")
        # Backend errors can echo private fields. Display no raw exception payload.
        self._set_status("获取" + TITLES[kind] + "失败，请检查网络、登录状态及账号权限后重试", error=True)
        if "登录状态已失效" in str(exc) or "请重新登录" in str(exc):
            self._set_status("登录已失效，请重新登录", error=True)

    def _cancel_management_render(self, kind: str) -> None:
        job = self._management_jobs.pop(kind, None)
        if job:
            self.after_cancel(job)

    def _filter_management(self, kind: str) -> None:
        self._cancel_management_render(kind)
        widgets = self._management_widgets[kind]
        tree = widgets["tree"]
        tree.delete(*tree.get_children())
        rows = self._management_rows.get(kind, [])
        query = widgets["search"].get().strip().casefold()
        matches = [(i, row) for i, row in enumerate(rows) if not query or any(query in str(v).casefold() for v in row.values())]
        widgets["status"].set(f"共 {len(rows)} 条，显示 {len(matches)} 条")
        account = self._account_key()

        def batch(start: int = 0) -> None:
            self._management_jobs.pop(kind, None)
            if not self._logged_in or account != self._account_key():
                return
            for index, row in matches[start:start + 150]:
                tree.insert("", "end", iid=str(index), values=tuple(row.get(key, "-") for key, _label in COLUMNS[kind]))
            if start + 150 < len(matches):
                self._management_jobs[kind] = self.after(1, lambda: batch(start + 150))
        batch()

    def _management_menu(self, event: tk.Event, kind: str) -> str:
        widgets = self._management_widgets[kind]
        row = widgets["tree"].identify_row(event.y)
        if row:
            widgets["tree"].selection_set(row)
            try:
                widgets["menu"].tk_popup(event.x_root, event.y_root)
            finally:
                widgets["menu"].grab_release()
        return "break"

    def _management_open_row(self, event: tk.Event, kind: str) -> str:
        tree = self._management_widgets[kind]["tree"]
        row = tree.identify_row(event.y)
        if row:
            tree.selection_set(row)
            self._management_detail(kind)
        return "break"

    def _management_detail(self, kind: str) -> None:
        selected = self._management_widgets[kind]["tree"].selection()
        if not self._logged_in or not selected:
            return
        index = int(selected[0])
        rows = self._management_rows.get(kind, [])
        if not 0 <= index < len(rows):
            return
        self._open_detail_sections(TITLES[kind] + "明细", {"sections": [{"title": "基本信息", "fields": [(label, rows[index].get(key, "-")) for key, label in COLUMNS[kind]]}]})

    def _clear_backend_data(self) -> None:
        if not hasattr(self, "_management_widgets"):
            return
        self._stop_backend_work()
        self._clear_marketing_data()
        self._management_rows.clear()
        self._profile_code_times.clear()
        for widgets in self._management_widgets.values():
            tree = widgets["tree"]
            tree.delete(*tree.get_children())
            widgets["search"].set("")
            widgets["status"].set("尚未获取")
        for window in self._profile_windows[:]:
            if window.winfo_exists():
                window.destroy()
        self._profile_windows.clear()

    def _stop_backend_work(self) -> None:
        self._stop_marketing_pages()
        self._cancel_mobile_verification()
        self._stop_cashier_permissions()
        self._management_tokens.clear()
        for kind in list(self._management_jobs):
            self._cancel_management_render(kind)
        self._profile_token = None
        for widgets in self._management_widgets.values():
            widgets["button"].configure(state="normal")
        # Discard verification input and avoid stale editor submissions after cancellation.
        for window in self._profile_windows[:]:
            if window.winfo_exists():
                window.destroy()
        self._profile_windows.clear()

    def _cancel_mobile_verification(self) -> None:
        """Close the active backend child window on stop/logout/account switch."""
        form = getattr(self, "_binding_form", None)
        if form is not None:
            form.cancel()
        prepared = getattr(self, "_profile_preloaded", None)
        self._profile_preloaded = None
        if prepared is not None:
            prepared.cancel()
        verification = getattr(self, "_profile_browser", None)
        self._profile_browser = None
        if verification is not None:
            verification.cancel()

    def _refresh_basic_profile(self, info: dict[str, str]) -> None:
        """Apply a binding readback without changing account or catalog state."""
        for key, var in self.profile_vars.items():
            if key in info:
                self.info[key] = info[key]
                var.set(str(info[key] or "未读取"))

    def _open_binding_editor(self, field: str) -> None:
        """Show native inline controls immediately; never open a binding web page."""
        if (getattr(self, "_binding_form", None) is not None or self._profile_browser is not None
                or self._profile_windows or self._profile_token is not None
                or self._busy or self._refresh_token is not None or self._trial_token is not None):
            self._set_status("请先完成或取消当前编辑、刷新或验证", error=True)
            return
        from binding_native_ui import NativeBindingForm
        self._binding_form = NativeBindingForm(self, field, self.app.get_client())

    def _open_profile_direct(self, field: str) -> None:
        """Open the account's official Settings/Info page, not a local fake editor."""
        if (self._profile_browser is not None or self._profile_windows or self._profile_token is not None
                or self._busy or self._refresh_token is not None or self._trial_token is not None):
            self._set_status("请先完成或关闭当前编辑、刷新或验证窗口", error=True)
            return
        account, client = self._account_key(), self.app.get_client()
        # Use settled geometry; draining all pending layout work here stalls clicks.
        root = self.winfo_toplevel()
        bounds = self._profile_browser_bounds(root, 980, 720)
        try:
            context = {"origin": checked_origin(client.account_origin), "mode": "profile",
                       "path": "/Setting/Info?defaultAction=openAddress",
                       "cookies": session_cookies(client),
                       "user_agent": client.UA, "native_direct": True}
            if not context["cookies"]:
                raise ValueError("缺少登录会话")
        except Exception:
            self._set_status("当前登录会话无法确认，请重新登录", error=True)
            return
        self._start_profile_browser(self._take_profile_browser(context, bounds, root.winfo_id()), context,
                                    account, client, field)

    def _warm_profile_browser(self) -> None:
        """Warm one hidden, read-only official page after login or a window close."""
        if (not self._logged_in or self._global_stopped or self._profile_browser is not None
                or self._profile_preloaded is not None):
            return
        try:
            client = self.app.get_client()
            context = {"origin": checked_origin(client.account_origin), "mode": "profile",
                       "path": "/Setting/Info", "cookies": session_cookies(client),
                       "user_agent": client.UA, "native_direct": True}
            if not context["cookies"]:
                return
            root = self.winfo_toplevel()
            browser = WarmProfileVerification(self._profile_browser_bounds(root, 980, 720),
                                               root.winfo_id())
            self._profile_preloaded = browser
            browser.preload(context)
        except Exception:
            # Prewarming is optional; a click can always start a fresh owned helper.
            self._profile_preloaded = None

    def _take_profile_browser(self, context: dict, bounds: tuple[int, int, int, int],
                              owner: int) -> MobileVerification:
        """Claim a warm engine immediately, including one still downloading page assets."""
        browser = self._profile_preloaded
        self._profile_preloaded = None
        if browser is not None:
            if browser.reusable(context):
                browser.bounds, browser.owner = bounds, owner
                return browser
            browser.cancel()
        return MobileVerification(bounds, owner)

    @staticmethod
    def _profile_browser_bounds(root: tk.Misc, width: int, height: int) -> tuple[int, int, int, int]:
        """Center the child window over the current main window."""
        x = max(0, root.winfo_rootx() + (root.winfo_width() - width) // 2)
        y = max(0, root.winfo_rooty() + (root.winfo_height() - height) // 2)
        return x, y, width, height

    def _start_profile_browser(self, verification: MobileVerification, context: dict,
                               account: str, client: object, field: str) -> None:
        """Start WebView and scoped profile readback on the existing async worker."""
        token = object()
        self._profile_token, self._profile_browser, self._busy = token, verification, True
        self._sync_trial_button()
        label = {"bound_mobile": "绑定手机", "bound_email": "绑定邮箱",
                 "contact_address": "联系地址"}.get(field, "后台资料")
        self._set_status("正在打开后台%s直链…" % label)

        def work() -> dict:
            outcome = ""
            run_error = False
            try:
                outcome = verification.run(context)
            except Exception:
                if self._profile_token is not token or not self._logged_in or self._account_key() != account:
                    return {}
                run_error = True
            client._raise_if_cancelled()
            if (self._profile_token is not token or not self._logged_in
                    or self._account_key() != account):
                return {}
            try:
                info = client.get_basic_profile()
            except Exception:
                if context.get("mode") == "binding" and outcome == BINDING_SAVED:
                    return {"info": None, "message": "\u540e\u53f0\u5df2\u63a5\u53d7\u7ed1\u5b9a\u4fdd\u5b58\uff0c\u8d44\u6599\u5237\u65b0\u5931\u8d25\uff0c\u8bf7\u5237\u65b0\u6838\u5bf9", "error": True}
                return {"info": None, "message": "\u540e\u53f0\u9875\u9762\u5df2\u5173\u95ed\uff0c\u4f46\u57fa\u672c\u8d44\u6599\u5237\u65b0\u5931\u8d25\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5", "error": True}
            if run_error and context.get("mode") == "binding":
                return {"info": info, "message": "\u540e\u53f0\u7ed1\u5b9a\u7ed3\u679c\u672a\u80fd\u786e\u8ba4\uff0c\u57fa\u672c\u8d44\u6599\u5df2\u5237\u65b0\uff0c\u8bf7\u6838\u5bf9\u540e\u53f0\u72b6\u6001", "error": True}
            if context.get("mode") == "binding" and outcome == BINDING_SAVED:
                message = "后台已确认绑定保存，基本资料已刷新"
            elif field == "contact_address":
                message = "后台联系地址页面已关闭，基本资料已刷新"
            else:
                message = "后台绑定页面已关闭，基本资料已刷新"
            return {"info": info, "message": message, "error": False}

        def done(result: dict | Exception, failed: bool = False) -> None:
            if self._profile_token is not token or not self._logged_in or self._account_key() != account:
                return
            self._profile_token = None
            self._profile_browser = None
            self._busy = False
            self._sync_trial_button()
            if isinstance(result, dict) and not failed:
                if result.get("info") is not None:
                    self._refresh_basic_profile(result["info"])
                self._set_status(result["message"], error=result.get("error", False))
                self._warm_profile_browser()
            else:
                self._set_status("后台页面无法打开，请检查登录状态或稍后重试", error=True)

        self.app.async_runner.submit(work, lambda result: done(result), lambda exc: done(exc, True))

    def _open_profile_editor(self, field: str) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if getattr(self, "_binding_form", None) is not None:
            self._set_status("请先完成或取消当前绑定编辑", error=True)
            return
        if field in {"bound_mobile", "bound_email"}:
            self._open_binding_editor(field)
            return
        if field == "profile_industry":
            self._enter_edit()
            return
        if field == "contact_address":
            if (self._profile_browser is not None or self._profile_windows or self._profile_token is not None
                    or self._busy or self._refresh_token is not None or self._trial_token is not None):
                self._set_status("请先完成或取消当前操作", error=True)
                return
            from address_native_ui import NativeAddressForm
            self._binding_form = NativeAddressForm(self, self.app.get_client())
            return
        if self._profile_windows or self._profile_browser is not None:
            self._set_status("请先完成或关闭当前资料编辑窗口", error=True)
            return
        title = {"store_name": "店铺名称", "contact_phone": "联系电话", "bound_mobile": "绑定手机", "bound_email": "绑定邮箱", "contact_address": "联系地址"}[field]
        account = self._account_key()
        window = tk.Toplevel(self)
        window.title("编辑" + title)
        self._profile_windows.append(window)
        self._place_child_window(window, 650, 260)
        box = ttk.Frame(window, padding=16)
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="修改后仅在点击保存并确认时提交后台", foreground="#536477").grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
        variables: dict[str, tk.StringVar] = {}
        position = 1

        def entry(key: str, label: str, value: str = "", secret: bool = False) -> None:
            nonlocal position
            var = tk.StringVar(master=window, value=value)
            variables[key] = var
            ttk.Label(box, text=label + "：").grid(row=position, column=0, sticky="e", padx=(0, 8), pady=5)
            ttk.Entry(box, textvariable=var, show="*" if secret else "").grid(row=position, column=1, columnspan=2, sticky="ew", pady=5)
            position += 1

        initial = self.profile_vars[field].get()
        entry("value", "新" + title if field != "contact_address" else "详细地址", initial if field in {"store_name", "contact_phone"} and initial not in {"-", "未读取"} else "")
        if field == "contact_address":
            entry("province", "省份（不含省字）")
            entry("city", "城市（直辖市填区）")
            entry("latitude", "纬度")
            entry("longitude", "经度")
            ttk.Label(box, text="请输入在官网地图核对的新地址坐标，不自动沿用旧定位。", foreground="#536477").grid(row=position, column=0, columnspan=3, sticky="w", pady=5)
            position += 1
        status = tk.StringVar(master=window, value="")
        ttk.Label(box, textvariable=status, foreground="#235b7b", wraplength=560).grid(row=position, column=0, columnspan=3, sticky="w", pady=5)
        position += 1
        actions = ttk.Frame(box)
        actions.grid(row=position, column=0, columnspan=3, sticky="e", pady=10)
        buttons: list[ttk.Button] = []

        def close() -> None:
            if window in self._profile_windows:
                self._profile_windows.remove(window)
            window.destroy()

        def submit(action: Callable[[ProfileWriter], dict | str], saved: bool) -> bool:
            if self._profile_token is not None or self._busy or self._refresh_token is not None or self._trial_token is not None:
                status.set("请等待当前保存或刷新完成")
                return False
            if not self._logged_in or self._account_key() != account:
                status.set("账号已切换，请关闭后重试")
                return False
            token = object()
            self._profile_token = token
            self._busy = True
            self._sync_trial_button()
            for button in buttons:
                button.configure(state="disabled")
            status.set("正在提交…")
            client = self.app.get_client()

            def done(result: dict | str | Exception, failed: bool = False) -> None:
                if self._profile_token is not token or not self._logged_in or self._account_key() != account:
                    return
                self._profile_token = None
                self._busy = False
                self._sync_trial_button()
                if isinstance(result, dict) and not failed:
                    self.refresh(result["info"])
                    self._set_status(result["message"])
                    if window.winfo_exists():
                        close()
                    return
                if failed:
                    message = str(result) if isinstance(result, ValueError) else "请求未完成，请刷新核对后台实际状态，避免重复提交"
                else:
                    message = str(result)
                self._set_status(message, error=failed)
                if window.winfo_exists():
                    status.set(message)
                    for button in buttons:
                        button.configure(state="normal")
            self.app.async_runner.submit(lambda: action(ProfileWriter(client)), lambda result: done(result), lambda exc: done(exc, True))
            return True

        def save() -> None:
            values = {key: var.get() for key, var in variables.items()}
            if messagebox.askyesno("确认保存", f"将修改当前账号的{title}，是否提交后台？", parent=window):
                value = values.pop("value")
                submit(lambda writer: writer.save(field, value, **values), True)

        button = ttk.Button(actions, text="保存到后台", style="Primary.TButton", command=save)
        button.pack(side="left", padx=4)
        buttons.append(button)
        ttk.Button(actions, text="关闭", command=close).pack(side="left", padx=4)
        window.protocol("WM_DELETE_WINDOW", close)
