"""Tk-only pass-card editor; HTTP never executes from UI callbacks."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterator

from ui_icons import trash_images
from pass_editor import PassDraft, PassEditError, PassEditorService, PassSaveUncertain

TIME_OPTIONS = (("不限制", 0), ("限制使用天数", 1), ("固定使用日期", 2), ("限制使用时长（分钟）", 3))
USAGE_OPTIONS = (("不限制", 0), ("每日限制次数", 1), ("每周限制次数", 2), ("每月限制次数", 3))
COMMISSION_OPTIONS = (("无提成", 0), ("按金额", 1), ("按比例（%）", 2), ("销售价 × 导购员提成百分比", 3), ("导购员提成百分比 × 倍率", 4))


class PassEditorWindow:
    """A cancellable native window opens immediately, then loads its real fields."""

    def __init__(self, host: tk.Misc, client: object, query: object, action: object,
                 valid: Callable[[], bool], closed: Callable[[bool], None]) -> None:
        self.host, self.client, self.query, self.action = host, client, query, action
        self.valid, self.on_closed = valid, closed
        self.service = PassEditorService(client)
        self.window = tk.Toplevel(host)
        self.window.title("编辑次卡")
        self.window.minsize(640, 500)
        host._place_child_window(self.window, 760, 700)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _event: self.close())
        self.status = tk.StringVar(master=self.window, value="正在读取后台次卡详情…")
        self.progress = tk.IntVar(master=self.window, value=0)
        self.vars: dict[str, tk.Variable] = {}
        self.basic_vars: dict[str, tk.StringVar] = {}
        self.combos: dict[str, tuple[ttk.Combobox, tuple]] = {}
        self.inputs: dict[str, tk.Widget] = {}
        self.store_vars: list[tuple[str, tk.IntVar]] = []
        self.draft: PassDraft | None = None
        self.dead = False
        self.busy = False
        self.saved = False
        self.epoch = 0
        form = ttk.Frame(self.window)
        form.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(form, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(form, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas, padding=12)
        body_item = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.body.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(body_item, width=event.width))
        self.window.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta / 120), "units"))
        self.loading = ttk.Label(self.body, text="正在读取后台数据，请稍候…")
        self.loading.pack(expand=True)
        footer = ttk.Frame(self.window, padding=(12, 6, 12, 12))
        footer.pack(fill="x")
        ttk.Label(footer, textvariable=self.status, wraplength=700).pack(fill="x")
        ttk.Progressbar(footer, variable=self.progress, maximum=100).pack(fill="x", pady=6)
        buttons = ttk.Frame(footer)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="关闭", command=self.close).pack(side="right")
        self._trash_images = trash_images(self.window)
        self.delete_button = ttk.Button(buttons, text="删除", command=self.delete,
                                        image=(self._trash_images[0], "disabled", self._trash_images[1]), compound="left",
                                        style="Danger.TButton", state="disabled")
        self.delete_button.pack(side="right", padx=8)
        self.save_button = ttk.Button(buttons, text="保存并写入", command=self.save, style="Primary.TButton", state="disabled")
        self.save_button.pack(side="right", padx=(0, 8))
        self.reload_button = ttk.Button(buttons, text="重新读取", command=self.load, state="disabled")
        self.reload_button.pack(side="right", padx=(0, 8))

    def active(self) -> bool:
        return not self.dead and self.valid() and bool(self.window.winfo_exists())

    def load(self) -> None:
        if self.busy or not self.active():
            return
        self.busy = True
        self.epoch += 1
        epoch = self.epoch
        if self.service.uncertain or self.service.accepted:
            self.service.cancel()
            self.service = PassEditorService(self.client)
        self.save_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        self.status.set("正在读取后台次卡详情…")
        service = self.service

        def done(draft: PassDraft) -> None:
            if not self.active() or self.epoch != epoch:
                return
            self.draft = draft
            def rendered() -> None:
                self.busy = False
                self.progress.set(0)
                self.status.set("\u8d44\u6599\u5df2\u8bfb\u53d6\uff0c\u4fee\u6539\u540e\u70b9\u51fb\u4fdd\u5b58\u5e76\u5199\u5165")
                self.save_button.configure(state="normal")
                self.delete_button.configure(state="normal")
                self.reload_button.configure(state="normal")
            self.build(draft, rendered)

        def failed(_error: Exception) -> None:
            if not self.active() or self.epoch != epoch:
                return
            self.busy = False
            self.status.set("读取失败，请检查网络、登录状态和次卡编辑权限后重新读取")
            self.reload_button.configure(state="normal")

        self.host.app.async_runner.submit_progress(lambda _notify: service.load(self.query, self.action),
                                                   done, failed, lambda _text: None)

    def build(self, draft: PassDraft, completed: Callable[[], None]) -> None:
        steps = self._build_steps(draft)
        epoch = self.epoch
        def batch() -> None:
            if not self.active() or epoch != self.epoch:
                return
            try:
                next(steps)
            except StopIteration:
                completed()
                return
            self.window.after(1, batch)
        batch()

    def _build_steps(self, draft: PassDraft) -> Iterator[None]:
        for child in self.body.winfo_children():
            child.destroy()
        self.vars.clear()
        self.basic_vars.clear()
        self.combos.clear()
        self.inputs.clear()
        self.store_vars.clear()
        d = draft.detail
        base = draft.payload()
        self.body.columnconfigure(0, weight=1)
        self.body.columnconfigure(1, weight=1)
        yield
        basic = ttk.LabelFrame(self.body, text="次卡信息", padding=10)
        basic.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        basic.columnconfigure(1, weight=1)
        for row, (label, value) in enumerate((("次卡名称", d["description"]), ("消费商品", d.get("productName", "-")),
                  ("可用次数", "不限制" if d.get("timeLimitable") == 0 else d["times"]),
                  ("销售价格", d["price"]), ("次卡类型", "套餐次卡" if d.get("passProductType") == 1 else "商品次卡"))):
            ttk.Label(basic, text=label + "：").grid(row=row, column=0, sticky="e", padx=(0, 8), pady=2)
            var = tk.StringVar(master=self.window, value=str(value))
            # Tk keeps only the Tcl variable name; retain the Python variable for this window.
            self.basic_vars[label] = var
            ttk.Entry(basic, textvariable=var, state="readonly").grid(row=row, column=1, sticky="ew", pady=2)
            yield
        limits = ttk.LabelFrame(self.body, text="有效期与使用限制", padding=10)
        limits.grid(row=1, column=0, sticky="nsew", padx=(0, 4))
        switches = ttk.LabelFrame(self.body, text="销售与其他设置", padding=10)
        switches.grid(row=1, column=1, sticky="nsew", padx=(4, 0))
        limits.columnconfigure(1, weight=1)
        switches.columnconfigure(1, weight=1)

        def entry(parent: ttk.Frame, row: int, key: str, label: str, initial: object) -> None:
            ttk.Label(parent, text=label + "：").grid(row=row, column=0, sticky="e", padx=(0, 6), pady=3)
            self.vars[key] = tk.StringVar(master=self.window, value=str(initial))
            widget = ttk.Entry(parent, textvariable=self.vars[key], width=17)
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            self.inputs[key] = widget

        def combo(parent: ttk.Frame, row: int, key: str, label: str, options: tuple) -> None:
            ttk.Label(parent, text=label + "：").grid(row=row, column=0, sticky="e", padx=(0, 6), pady=3)
            widget = ttk.Combobox(parent, values=[text for text, _ in options], state="readonly", width=17)
            value = d.get(key, 0) or 0
            index = next((i for i, (_, v) in enumerate(options) if v == value), 0)
            widget.current(index)
            widget.grid(row=row, column=1, sticky="ew", pady=3)
            self.combos[key] = widget, options
            widget.bind("<<ComboboxSelected>>", lambda _e: self.sync_fields())

        combo(limits, 0, "timeLimitType", "有效期限", TIME_OPTIONS if draft.duration_minutes else TIME_OPTIONS[:3])
        yield
        entry(limits, 1, "durationInDays", "有效天数", d.get("durationInDays", ""))
        yield
        combo(limits, 2, "durationActivateMode", "生效方式", (("购买当天生效", 0), ("首次使用生效", 1)))
        yield
        entry(limits, 3, "limitBeginDateTime", "开始日期", str(d.get("limitBeginDateTime") or "")[:10])
        yield
        entry(limits, 4, "limitEndDateTime", "结束日期", str(d.get("limitEndDateTime") or "")[:10])
        yield
        entry(limits, 5, "durationInMinutes", "时长（分钟）", "" if d.get("durationInMinutes") == -1 else d.get("durationInMinutes", ""))
        yield
        combo(limits, 6, "usageLimitType", "使用次数限制", USAGE_OPTIONS)
        yield
        entry(limits, 7, "usageLimitTimes", "限制次数", d.get("usageLimitTimes", ""))
        yield
        for row, (key, label) in enumerate((("showInEshop", "是否在线上销售"), ("showInRShop", "是否在收银端销售"),
                     ("selfrefundable", "过期自动退回余额"), ("usageLimitInCreated", "是否只在购卡门店使用"),
                     ("passProductPromotion", "参与促销"))):
            value = bool(base[key]) if key == "passProductPromotion" else int(base[key])
            var = tk.IntVar(master=self.window, value=int(value))
            self.vars[key] = var
            button = ttk.Checkbutton(switches, text=label, variable=var, command=self.sync_fields)
            button.grid(row=row, column=0, columnspan=2, sticky="w", pady=4)
            self.inputs[key] = button
        combo(switches, 5, "commissionType", "导购提成", COMMISSION_OPTIONS)
        yield
        entry(switches, 6, "commissionValue", "提成参数", d.get("commissionValue", ""))
        yield
        ttk.Label(switches, text="日期格式：YYYY-MM-DD", foreground="#909399").grid(row=7, column=0, columnspan=2, sticky="w", pady=5)
        row = 2
        if draft.stores:
            stores = ttk.LabelFrame(self.body, text="适用门店", padding=8)
            stores.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(8, 0))
            # Keep a long chain-store list inside its own scrollable area.
            canvas = tk.Canvas(stores, height=64, highlightthickness=0)
            scroll = ttk.Scrollbar(stores, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=scroll.set)
            canvas.pack(side="left", fill="both", expand=True)
            scroll.pack(side="right", fill="y")
            inner = ttk.Frame(canvas)
            canvas.create_window((0, 0), window=inner, anchor="nw")
            inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
            selected = {str(value) for value in base["assignUserIds"]}
            for i, (label, value) in enumerate(draft.stores):
                var = tk.IntVar(master=self.window, value=int(value in selected))
                self.store_vars.append((value, var))
                ttk.Checkbutton(inner, text=label, variable=var).grid(row=i // 3, column=i % 3, sticky="w", padx=6, pady=2)
            row += 1
        notes = ttk.LabelFrame(self.body, text="使用说明", padding=6)
        notes.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        self.body.rowconfigure(row, weight=1)
        self.notes = tk.Text(notes, height=3, wrap="word", undo=True)
        self.notes.pack(fill="both", expand=True)
        self.notes.insert("1.0", base["instructions"])
        self.sync_fields()


    def choice(self, key: str) -> int:
        combo, options = self.combos[key]
        return options[combo.current()][1]

    def sync_fields(self) -> None:
        if self.draft is None or not self.combos:
            return
        kind = self.choice("timeLimitType")
        for key, enabled in (("durationInDays", kind == 1), ("limitBeginDateTime", kind == 2),
                   ("limitEndDateTime", kind == 2), ("durationInMinutes", kind == 3),
                   ("usageLimitTimes", self.choice("usageLimitType") != 0)):
            self.inputs[key].configure(state="normal" if enabled else "disabled")
        self.combos["durationActivateMode"][0].configure(state="readonly" if kind == 1 else "disabled")
        refund = bool(kind and (self.vars["showInEshop"].get() or self.vars["showInRShop"].get()))
        self.inputs["selfrefundable"].configure(state="normal" if refund else "disabled")
        self.inputs["passProductPromotion"].configure(state="normal" if self.draft.promotion_enabled else "disabled")
        self.combos["commissionType"][0].configure(state="readonly" if self.draft.legacy_commission else "disabled")
        self.inputs["commissionValue"].configure(state="normal" if self.draft.legacy_commission and self.choice("commissionType") in (1, 2, 4) else "disabled")

    def changes(self) -> dict:
        result = {key: self.choice(key) for key in self.combos}
        result.update({key: var.get() for key, var in self.vars.items()})
        result["passProductPromotion"] = {"enable": 1} if result["passProductPromotion"] else None
        result["instructions"] = self.notes.get("1.0", "end-1c")
        if not self.draft.legacy_commission:
            result.pop("commissionType", None)
            result.pop("commissionValue", None)
        if self.draft.stores:
            result["assignUserIds"] = [int(value) for value, var in self.store_vars if var.get()]
        return result

    def save(self) -> None:
        if self.busy or not self.active() or self.draft is None:
            return
        from pass_editor import build_payload
        changes = self.changes()
        try:
            build_payload(self.draft, changes)
        except PassEditError as exc:
            self.status.set(str(exc))
            return
        self.busy = True
        self.epoch += 1
        epoch = self.epoch
        self.save_button.configure(state="disabled")
        self.delete_button.configure(state="disabled")
        self.reload_button.configure(state="disabled")
        # Freeze only the form while a snapshot is in flight; close/cancel stays usable.
        frozen = []
        def freeze(widget: tk.Misc) -> None:
            for child in widget.winfo_children():
                try:
                    frozen.append((child, child.cget("state")))
                    child.configure(state="disabled")
                except tk.TclError:
                    pass
                freeze(child)
        freeze(self.body)
        self.progress.set(0)
        self.status.set("0% · 开始核对修改内容")

        def valid() -> bool:
            return self.active() and self.epoch == epoch

        def progress(text: str) -> None:
            if valid():
                try:
                    self.progress.set(int(text.split("%", 1)[0]))
                except ValueError:
                    pass
                self.status.set(text)

        def done(result: str) -> None:
            if not valid():
                return
            self.busy = False
            if result == "no_change":
                for widget, state in frozen:
                    widget.configure(state=state)
                self.sync_fields()
                self.save_button.configure(state="normal")
                self.delete_button.configure(state="normal")
                self.reload_button.configure(state="normal")
                self.status.set("与上一次读取无差异，无需写入")
            else:
                self.saved = True
                self.close()

        def failed(exc: Exception) -> None:
            if not valid():
                return
            self.busy = False
            for widget, state in frozen:
                widget.configure(state=state)
            self.sync_fields()
            self.status.set(str(exc) if isinstance(exc, PassEditError) else "操作未完成，请重新读取核对后台结果")
            self.reload_button.configure(state="normal")
            self.save_button.configure(state="disabled" if self.service.uncertain or self.service.accepted else "normal")
            self.delete_button.configure(state="disabled" if self.service.uncertain or self.service.accepted else "normal")

        self.host.app.async_runner.submit_progress(
            lambda notify: self.service.save(self.draft, changes, notify), done, failed, progress)

    def delete(self) -> None:
        if self.busy or not self.active() or self.draft is None or self.service.uncertain or self.service.accepted:
            return
        self.busy = True; self.epoch += 1; epoch = self.epoch
        self.delete_button.configure(state='disabled'); self.save_button.configure(state='disabled')
        self.reload_button.configure(state='disabled'); self.progress.set(0)
        self.status.set('0% · 正在读取后台删除限制')

        def valid() -> bool:
            return self.active() and self.epoch == epoch

        def progress(text: str) -> None:
            if valid():
                try: self.progress.set(int(text.split('%',1)[0]))
                except ValueError: pass
                self.status.set(text)

        def checked(warning: str) -> None:
            if not valid(): return
            self.busy = False; self.reload_button.configure(state='normal')
            from tkinter import messagebox
            if not messagebox.askyesno('确认删除次卡', warning, parent=self.window, icon='warning'):
                self.delete_button.configure(state='normal'); self.save_button.configure(state='normal')
                self.status.set('已取消删除，后台次卡未变更')
                return
            if not valid():
                return
            self.busy=True; self.epoch+=1; new_epoch=self.epoch
            self.delete_button.configure(state='disabled'); self.save_button.configure(state='disabled')
            self.reload_button.configure(state='disabled'); self.progress.set(50)
            self.status.set('50% · 正在再次核对并删除')
            def write_valid() -> bool: return self.active() and self.epoch == new_epoch
            def write_progress(text: str) -> None:
                if write_valid():
                    try: self.progress.set(max(self.progress.get(), int(text.split('%', 1)[0])))
                    except ValueError: pass
                    self.status.set(text)
            def deleted(_result: str) -> None:
                if write_valid(): self.saved=True; self.close()
            def failed(exc: Exception) -> None:
                if not write_valid(): return
                self.busy=False; self.reload_button.configure(state='normal')
                self.status.set(str(exc) if isinstance(exc,PassEditError) else '删除结果不确定，请重新读取后台核对')
                if self.service.uncertain or self.service.accepted:
                    self.delete_button.configure(state='disabled'); self.save_button.configure(state='disabled')
                else:
                    self.delete_button.configure(state='normal'); self.save_button.configure(state='normal')
            self.host.app.async_runner.submit_progress(
                lambda notify:self.service.delete(self.draft,notify), deleted, failed, write_progress)

        def failed(exc: Exception) -> None:
            if not valid(): return
            self.busy=False; self.reload_button.configure(state='normal')
            self.delete_button.configure(state='normal'); self.save_button.configure(state='normal')
            self.status.set(str(exc) if isinstance(exc,PassEditError) else '删除条件读取失败，请重新查询')
        self.host.app.async_runner.submit_progress(
            lambda notify:self.service.check_delete(self.draft,notify), checked, failed, progress)

    def cancel(self) -> None:
        self.close()

    def close(self) -> None:
        if self.dead:
            return
        self.dead = True
        self.epoch += 1
        self.service.cancel()
        self.window.destroy()
        self.on_closed(self.saved)
