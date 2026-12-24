"""Inline Tk binding controls; IO and official challenge waits stay off the Tk thread."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Callable, Any

from binding_native import BindingError, NativeBinding
from mobile_verification import MobileVerification


class NativeBindingForm:
    """A single account-scoped three-step form within the existing basic-profile area."""

    def __init__(self, host: Any, field: str, client: Any) -> None:
        self.host, self.client, self.account = host, client, host._account_key()
        host._binding_form = self
        self.flow = NativeBinding(client, field)
        self.closed = self.busy = False
        self.phase = 1
        self.worker: MobileVerification | None = None
        self.job: str | None = None
        self.deadlines: dict[bool, float] = {}
        self.blocked_sends: set[bool] = set()
        self.token: object | None = None
        self.parent = getattr(host, "profile_body", host.profile_frame)
        self.hidden = list(self.parent.grid_slaves())
        for child in self.hidden:
            child.grid_remove()
        self.frame = ttk.Frame(self.parent)
        self.frame.grid(row=0, column=0, columnspan=3, rowspan=8, sticky="nsew")
        self.frame.columnconfigure(0, weight=1)
        self.title = "修改绑定邮箱" if field == "bound_email" else "绑定手机号"
        top = ttk.Frame(self.frame)
        top.grid(row=0, column=0, sticky="ew")
        ttk.Label(top, text=self.title).pack(side="left")
        ttk.Button(top, text="取消", command=self.cancel).pack(side="right")
        self.steps = tk.StringVar(master=self.frame)
        ttk.Label(self.frame, textvariable=self.steps, foreground="#C98930", wraplength=300).grid(row=1, column=0, sticky="w", pady=(6, 4))
        self.body = ttk.Frame(self.frame)
        self.body.grid(row=2, column=0, sticky="ew")
        self.body.columnconfigure(1, weight=1)
        self.password = tk.StringVar(master=self.frame)
        self.old_code = tk.StringVar(master=self.frame)
        self.value = tk.StringVar(master=self.frame)
        self.code = tk.StringVar(master=self.frame)
        self.status = tk.StringVar(master=self.frame, value="正在读取后台验证方式…")
        self.status_label = ttk.Label(self.frame, textvariable=self.status, foreground="#c62828", wraplength=300)
        self.status_label.grid(row=3, column=0, sticky="ew", pady=5)
        self.frame.bind("<Configure>", lambda event: self.status_label.configure(wraplength=max(80, event.width - 8)))
        self.next = ttk.Button(self.frame, text="下一步", style="Primary.TButton", command=self.advance)
        self.next.grid(row=4, column=0, sticky="e", pady=(3, 5))
        self.send: ttk.Button | None = None
        self.inputs: list[ttk.Entry] = []
        self._render()
        self.submit(self.flow.load, self._loaded)

    def valid(self) -> bool:
        return (not self.closed and self.host._logged_in and self.host._account_key() == self.account
                and getattr(self.host, "_binding_form", self) is self)

    def submit(self, action: Callable[[], Any], done: Callable[[Any], None], *, sending: bool | None = None) -> None:
        if self.busy or not self.valid():
            return
        self.busy = True
        token = self.token = object()
        self.host._profile_token = token
        self._sync()

        def finish(result: Any, failed: bool = False) -> None:
            if not self.valid() or self.token is not token:
                return
            self.busy = False
            self.token = None
            if self.host._profile_token is token:
                self.host._profile_token = None
            if failed:
                if isinstance(result, BindingError):
                    message = str(result)
                    if result.uncertain and sending is not None:
                        self.blocked_sends.add(sending)
                else:
                    message = "请求未完成，请核对后台状态；软件不会自动重试"
                    if sending is not None:
                        self.blocked_sends.add(sending)
                self.status.set(message)
            else:
                done(result)
            if self.valid():
                self._sync()
        def work() -> Any:
            self.flow.check()
            if self.host._account_key() != self.account or not self.host._logged_in:
                raise BindingError("账号已切换，已停止操作")
            return action()
        self.host.app.async_runner.submit(work, lambda value: finish(value), lambda exc: finish(exc, True))

    def _loaded(self, _data: dict) -> None:
        self.status.set("请验证身份后继续")
        self._render()

    def _entry(self, row: int, label: str, var: tk.StringVar, *, secret: bool = False) -> None:
        ttk.Label(self.body, text=label).grid(row=row, column=0, sticky="e", padx=(0, 8), pady=3)
        entry = ttk.Entry(self.body, textvariable=var, show="*" if secret else "")
        entry.grid(row=row, column=1, sticky="ew", pady=3)
        self.inputs.append(entry)
        entry.bind("<Return>", lambda _e: self.advance())

    def _render(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()
        self.inputs, self.send = [], None
        self.steps.set("① 验证身份  →  ② 输入并验证新%s  →  ③ 修改成功" % ("邮箱" if self.flow.method == "email" else "号码"))
        if self.phase == 1:
            self._entry(0, "账户密码", self.password, secret=True)
            if self.flow.ready and self.flow.requires_old:
                original = self.flow.original
                if self.flow.method == "mobileNO":
                    original = original[:3] + "****" + original[-4:]
                ttk.Label(self.body, text="已绑定：" + original, wraplength=320).grid(row=1, column=0, columnspan=2, sticky="w", pady=3)
                self._entry(2, "原邮箱验证码" if self.flow.method == "email" else "原手机验证码", self.old_code)
                self.send = ttk.Button(self.body, command=lambda: self.send_code(old=True))
                self.send.grid(row=3, column=1, sticky="e", pady=3)
        elif self.phase == 2:
            self._entry(0, "新邮箱" if self.flow.method == "email" else "新手机号码", self.value)
            self._entry(1, "邮箱验证码" if self.flow.method == "email" else "短信验证码", self.code)
            self.send = ttk.Button(self.body, command=self.send_code)
            self.send.grid(row=2, column=1, sticky="e", pady=3)
        else:
            ttk.Label(self.body, text="新邮箱绑定成功" if self.flow.method == "email" else "新号码绑定成功", foreground="#C98930").grid(row=0, column=0, columnspan=2, pady=10)
            self.next.configure(text="完成", command=self.cancel)
        self._sync()

    def _sync(self) -> None:
        if self.closed:
            return
        enabled = not self.busy and self.flow.ready and not self.flow.uncertain
        self.next.configure(state="normal" if enabled or self.phase == 3 else "disabled")
        for entry in self.inputs:
            entry.configure(state="disabled" if self.busy else "normal")
        if self.send is not None:
            old = self.phase == 1
            remaining = max(0, int(self.deadlines.get(old, 0) - time.monotonic() + 0.999))
            text = "%d秒后重发" % remaining if remaining else ("发送验证邮件" if self.flow.method == "email" else "获取验证码")
            self.send.configure(text=text, state="normal" if enabled and not remaining and old not in self.blocked_sends else "disabled")

    def advance(self) -> None:
        if self.busy or not self.flow.ready or self.closed or self.flow.uncertain:
            return
        if self.phase == 1:
            password, old = self.password.get(), self.old_code.get()
            if not password.strip() or (self.flow.requires_old and not old.strip()):
                self.status.set("请输入账户密码" if not password.strip() else "请输入原绑定验证码")
                return
            self.status.set("正在验证身份…")
            def authorized(message: str) -> None:
                self.password.set("")
                self.old_code.set("")
                self.phase = 2
                self.status.set(message)
                self._render()
            self.submit(lambda: self.flow.authorize(password, old), authorized)
        elif self.phase == 2:
            try:
                value = self.flow.validate_target(self.value.get())
                code = self.code.get().strip()
                if not code:
                    raise BindingError("请输入邮箱验证码" if self.flow.method == "email" else "请输入短信验证码")
            except BindingError as exc:
                self.status.set(str(exc))
                return
            self.status.set("正在校验验证码并提交绑定，请勿重复操作…")
            def saved(result: dict) -> None:
                self.phase = 3
                self.code.set("")
                if result.get("info") is not None:
                    self.host._refresh_basic_profile(result["info"])
                self.status.set(result["message"])
                self._render()
            self.submit(lambda: self.flow.save(value, code), saved)

    def send_code(self, *, old: bool = False) -> None:
        if (self.closed or self.busy or not self.flow.ready or old in self.blocked_sends
                or time.monotonic() < self.deadlines.get(old, 0)):
            return
        value = self.value.get().strip()
        if not old:
            try:
                value = self.flow.validate_target(value)
            except BindingError as exc:
                self.status.set(str(exc))
                return
        self.status.set("正在发送验证邮件…" if self.flow.method == "email" else "请手动完成官方安全验证，后台确认后才会发送短信")
        if self.flow.method == "email":
            action = lambda: self.flow.send_email(value, old=old)
        else:
            root = self.host.winfo_toplevel()
            self.worker = MobileVerification(self.host._profile_browser_bounds(root, 700, 530), root.winfo_id())
            worker = self.worker
            def action() -> str:
                context = self.flow.sms_context(value, old=old)
                self.flow.check()
                result = worker.run(context)
                if result != "官方滑块及后台校验通过，短信验证码已发送，请填写验证码继续":
                    raise BindingError("安全验证未确认短信发送；若已申请，请核对手机后再试", uncertain=True)
                self.flow.check()
                return result
        def sent(message: str) -> None:
            self.worker = None
            self.status.set(message)
            self.deadlines[old] = time.monotonic() + 120
            self._tick()
        self.submit(action, sent, sending=old)

    def _tick(self) -> None:
        if self.closed:
            return
        if self.job is not None:
            self.host.after_cancel(self.job)
            self.job = None
        self._sync()
        if any(deadline > time.monotonic() for deadline in self.deadlines.values()):
            self.job = self.host.after(250, self._tick)

    def cancel(self) -> None:
        """Close without waiting on a network request; late work cannot mutate this UI."""
        if self.closed:
            return
        self.closed = True
        self.flow.cancel()
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
        if self.job is not None:
            self.host.after_cancel(self.job)
            self.job = None
        if self.token is not None and self.host._profile_token is self.token:
            self.host._profile_token = None
        for var in (self.password, self.old_code, self.value, self.code):
            var.set("")
        self.frame.destroy()
        for child in self.hidden:
            if child.winfo_exists():
                child.grid()
        if getattr(self.host, "_binding_form", None) is self:
            self.host._binding_form = None
