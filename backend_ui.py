"""Small incremental panels for backend lists and account-profile editing."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from management import COLUMNS, TITLES, ManagementReader
from profile_edit import ProfileWriter
from cashier_permissions_ui import CashierPermissionsMixin


class BackendPanelMixin(CashierPermissionsMixin):
    """Reuse the host Session, async queue, account generation and child placement."""

    def _build_backend_panel(self) -> None:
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
            button = ttk.Button(toolbar, text="获取" + title, command=lambda k=kind: self._fetch_management(k))
            button.pack(side="left")
            if kind == "cashiers":
                ttk.Button(toolbar, text="设置收银员权限", command=self._open_cashier_permissions).pack(side="left", padx=(8, 0))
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

    def _open_profile_editor(self, field: str) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if field == "profile_industry":
            self._enter_edit()
            return
        if self._profile_windows:
            self._set_status("请先完成或关闭当前资料编辑窗口", error=True)
            return
        title = {"store_name": "店铺名称", "contact_phone": "联系电话", "bound_mobile": "绑定手机", "bound_email": "绑定邮箱", "contact_address": "联系地址"}[field]
        account = self._account_key()
        window = tk.Toplevel(self)
        window.title("编辑" + title)
        self._profile_windows.append(window)
        self._place_child_window(window, 650, 480 if field in {"bound_email", "bound_mobile", "contact_address"} else 260)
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
        method = tk.StringVar(master=window, value="mobileNO" if field == "bound_mobile" else "email")
        if field in {"bound_mobile", "bound_email"}:
            entry("password", "账号密码", secret=True)
            ttk.Label(box, text="原绑定验证：").grid(row=position, column=0, sticky="e")
            choice = ttk.Combobox(box, textvariable=method, values=("email", "mobileNO"), state="readonly", width=14)
            choice.grid(row=position, column=1, sticky="w")
            if field == "bound_mobile":
                choice.configure(state="disabled")
            position += 1
            entry("old_code", "原绑定验证码")
            entry("new_code", "新手机/邮箱验证码")
            ttk.Label(box, text="email=邮箱，mobileNO=手机。先获取原验证码、验证身份，再获取新验证码并保存。\n短信需在官网完成人机验证；浏览器可能需重新登录，验证码是否适用于本会话由后台裁定。", foreground="#536477", wraplength=560).grid(row=position, column=0, columnspan=3, sticky="w", pady=5)
            position += 1
        elif field == "contact_address":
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

        def submit(action: Callable[[ProfileWriter], dict | str], saved: bool) -> None:
            if self._profile_token is not None or self._busy or self._refresh_token is not None or self._trial_token is not None:
                status.set("请等待当前保存或刷新完成")
                return
            if not self._logged_in or self._account_key() != account:
                status.set("账号已切换，请关闭后重试")
                return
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

        def save() -> None:
            values = {key: var.get() for key, var in variables.items()}
            if messagebox.askyesno("确认保存", f"将修改当前账号的{title}，是否提交后台？", parent=window):
                value = values.pop("value")
                verification_method = method.get()
                submit(lambda writer: writer.save(field, value, method=verification_method, **values), True)

        def code(old: bool) -> None:
            target = method.get() if old else ("mobileNO" if field == "bound_mobile" else "email")
            key = (account, target, old)
            if time.monotonic() < self._profile_code_times.get(key, 0):
                status.set("请等待120秒后再发送验证码")
                return
            if target == "mobileNO":
                status.set("请在官网账号管理页完成人机验证并获取短信验证码，然后填回本窗口")
                return
            # Reserve before submission; retries after timeout cannot accidentally send repeated codes.
            self._profile_code_times[key] = time.monotonic() + 120
            value = variables["value"].get()
            submit(lambda writer: writer.send_code(target, value, old=old), False)

        def authorize() -> None:
            verification_method = method.get()
            password = variables["password"].get()
            old_code = variables["old_code"].get()
            submit(lambda writer: writer.authorize(verification_method, password, old_code), False)

        def official() -> None:
            import webbrowser
            webbrowser.open(self.app.get_client().INFO_URL)

        if field in {"bound_mobile", "bound_email"}:
            for label, callback in (("获取原验证码", lambda: code(True)), ("验证身份", authorize),
                                    ("获取新验证码", lambda: code(False)), ("官网验证", official)):
                button = ttk.Button(actions, text=label, command=callback)
                button.pack(side="left", padx=4)
                buttons.append(button)
        button = ttk.Button(actions, text="保存到后台", command=save)
        button.pack(side="left", padx=4)
        buttons.append(button)
        ttk.Button(actions, text="关闭", command=close).pack(side="left", padx=4)
        window.protocol("WM_DELETE_WINDOW", close)
