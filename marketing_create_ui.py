"""Native account-scoped create dialogs. Opening never launches a browser or writes."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from marketing_create import CreateDraft, CreateField, MarketingCreateService
from marketing_native import NativeError
from marketing_query import MarketingQuery
from ui_dates import DateInput


class NativeMarketingCreateWindow:
    """Independent create lifecycle, with immediate loading state and cancellable IO."""
    def __init__(self, host: Any, client: Any, kind: str, query: MarketingQuery,
                 valid: Callable[[], bool], closed: Callable[[bool], None], service: MarketingCreateService | None = None) -> None:
        self.host, self.client, self.kind = host, client, kind
        self.valid, self.closed = valid, closed
        self.account = host._account_key()
        self.service = service or MarketingCreateService(client, kind, query.store)
        self.alive, self.busy, self.epoch = True, False, 0
        self.changed = False
        self.draft: CreateDraft | None = None
        self.fields: dict[str, CreateField] = {}
        self.variables: dict[str, tk.StringVar] = {}
        self.picked: dict[str, list[str]] = {}
        self.choices: dict[str, tuple] = {}
        self.controls: dict[str, Any] = {}
        self.rows: dict[str, Any] = {}
        self.field_labels: dict[str, ttk.Label] = {}
        self.validation_labels: dict[str, ttk.Label] = {}
        self.child_windows: set[tk.Toplevel] = set()
        self.after_ids: set[str] = set()
        self.window = tk.Toplevel(host)
        self.window.title('营销 · 新增')
        host._place_child_window(self.window, 780, 720)
        self.window.minsize(640, 500)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(self.window)
        style.configure('Invalid.TEntry', foreground='#F56C6C', fieldbackground='#FFF5F5',
                        bordercolor='#F56C6C', lightcolor='#F56C6C', darkcolor='#F56C6C')
        style.map('Invalid.TEntry', bordercolor=[('focus', '#F56C6C')],
                  lightcolor=[('focus', '#F56C6C')], darkcolor=[('focus', '#F56C6C')])
        style.configure('Invalid.TCombobox', foreground='#F56C6C', fieldbackground='#FFF5F5',
                        bordercolor='#F56C6C', lightcolor='#F56C6C', darkcolor='#F56C6C')
        style.map('Invalid.TCombobox', bordercolor=[('focus', '#F56C6C')],
                  lightcolor=[('focus', '#F56C6C')], darkcolor=[('focus', '#F56C6C')])
        self.window.bind('<Escape>', lambda _e: self.close() or 'break')
        self.status = tk.StringVar(master=self.window, value='正在读取官方新增权限与表单…')
        self.progress = tk.DoubleVar(master=self.window, value=0)
        footer = ttk.Frame(self.window, padding=10)
        footer.pack(side='bottom', fill='x')
        ttk.Label(footer, textvariable=self.status, wraplength=700).pack(fill='x')
        ttk.Progressbar(footer, maximum=100, variable=self.progress).pack(fill='x', pady=6)
        bar = ttk.Frame(footer)
        bar.pack(fill='x')
        ttk.Button(bar, text='取消', command=self.close).pack(side='right')
        self.save_button = ttk.Button(bar, text='保存并新增', style='Primary.TButton',
                                      command=self.save, state='disabled')
        self.save_button.pack(side='right', padx=8)
        container = ttk.Frame(self.window)
        container.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(container, highlightthickness=0)
        scroll = ttk.Scrollbar(container, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.canvas.pack(side='left', fill='both', expand=True)
        self.body = ttk.Frame(self.canvas, padding=12)
        item = self.canvas.create_window(0, 0, anchor='nw', window=self.body)
        self.body.bind('<Configure>', lambda _: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda event: self.canvas.itemconfigure(item, width=event.width))

    def active(self) -> bool:
        return (self.alive and self.host._logged_in and not self.host._global_stopped
                and self.valid() and self.host._account_key() == self.account)

    def later(self, callback: Callable[[], None], delay: int = 1) -> None:
        holder: list[str] = []
        def invoke() -> None:
            self.after_ids.discard(holder[0])
            if self.active():
                callback()
        holder.append(self.window.after(delay, invoke))
        self.after_ids.add(holder[0])

    def start(self) -> None:
        self.job(lambda _notify: self.service.load(), self.loaded)

    def job(self, work: Callable, done: Callable, *, write: bool = False) -> None:
        if not self.active() or self.busy:
            return
        self.busy = True
        self.epoch += 1
        epoch = self.epoch
        self.sync_states()
        def current() -> bool:
            return self.active() and self.epoch == epoch
        def progress(text: str) -> None:
            if current():
                self.status.set(text)
                try:
                    self.progress.set(float(text.split('%')[0]))
                except ValueError:
                    pass
        def ok(value: Any) -> None:
            if not current():
                return
            self.busy = False
            self.sync_states()
            done(value)
        def bad(exc: Exception) -> None:
            if not current():
                return
            self.busy = False
            self.sync_states()
            self.status.set(str(exc) if isinstance(exc, NativeError) else '后台读取未完成，请重新登录或查询')
            # The status label is persistent; no automatic retry or popup storm.
        self.host.app.async_runner.submit_progress(work, ok, bad, progress)

    def loaded(self, draft: CreateDraft) -> None:
        self.draft = draft
        self.window.title(draft.label)
        for widget in self.body.winfo_children():
            widget.destroy()
        store_name = next((label for label, value in draft.stores if str(value) == draft.store), '当前门店')
        ttk.Label(self.body, text=('所属门店：' if self.kind == 'pass' else '制卡门店：') + store_name).pack(anchor='w', pady=(0, 8))
        if draft.write_block:
            ttk.Label(self.body, text=draft.write_block, wraplength=700, foreground='#b45309').pack(fill='x', pady=(0, 8))
        for text in draft.boundaries:
            ttk.Label(self.body, text=text, wraplength=700).pack(fill='x', pady=(0, 6))
        if draft.write_block and self.kind in ('coupon', 'privilege'):
            # No speculative editable controls for an unverified rule type.
            title = ttk.LabelFrame(self.body, text='官方新增表单字段核对（未适配项不可保存）', padding=10)
            title.pack(fill='x', pady=8)
            text = tk.Text(title, wrap='word', height=20, borderwidth=0)
            text.insert('1.0', draft.official_summary or '后台没有返回可核验的新增字段；禁止提交。')
            text.configure(state='disabled')
            text.pack(fill='both', expand=True)
            self.status.set(draft.write_block)
            self.sync_states()
            return
        groups: dict[str, Any] = {}
        fields = iter(draft.fields)
        def batch() -> None:
            deadline = time.perf_counter() + .006
            for _ in range(8):
                try:
                    field = next(fields)
                except StopIteration:
                    self.status.set(draft.write_block or '表单已读取；只有点击保存并新增才会写入后台。')
                    self.sync_states()
                    return
                group = groups.get(field.section)
                if group is None:
                    group = ttk.LabelFrame(self.body, text=field.section, padding=10)
                    group.columnconfigure(1, weight=1)
                    group.pack(fill='x', pady=(0, 9))
                    groups[field.section] = group
                self.add_field(group, field)
                if time.perf_counter() >= deadline:
                    break
            self.later(batch)
        batch()

    def add_field(self, group: Any, field: CreateField) -> None:
        self.fields[field.key] = field
        row = ttk.Frame(group)
        row.pack(fill='x', pady=4)
        row.columnconfigure(1, weight=1)
        self.rows[field.key] = row
        label = ttk.Label(row, text=('* ' if field.required else '') + field.label, width=23, anchor='e')
        label.grid(row=0, column=0, padx=(0, 12), sticky='ne')
        self.field_labels[field.key] = label
        var = tk.StringVar(master=self.window)
        self.variables[field.key] = var
        if field.kind == 'choice':
            choices = field.choices
            if field.required and not any(value == field.default for _, value in choices):
                choices = (('\u8bf7\u9009\u62e9' + field.label, ''), *choices)
            self.choices[field.key] = choices
            var.set(next((label for label, value in choices if value == field.default), ''))
            control = ttk.Combobox(row, textvariable=var, state='readonly', values=[label for label, _ in choices])
        elif field.kind in ('stores','product','category','categories'):
            self.picked[field.key] = []
            var.set('未选择' if field.kind != 'category' else '无')
            control = ttk.Button(row, textvariable=var, command=lambda key=field.key: self.select_options(key))
        elif field.kind == 'multiline':
            control = tk.Text(row, height=4, wrap='word')
            control.insert('1.0', str(field.default or ''))
            def modified(_event: Any) -> None:
                if control.edit_modified():
                    control.edit_modified(False)
                    self.sync_states()
            control.edit_modified(False)
            control.bind('<<Modified>>', modified)
        elif field.kind == 'date':
            var.set(str(field.default))
            control = DateInput(row, var, field.date_min, field.date_max,
                                self.child_windows.add, self.child_windows.discard)
        else:
            var.set(str(field.default))
            control = ttk.Entry(row, textvariable=var)
        control.grid(row=0, column=1, sticky='ew')
        self.controls[field.key] = control
        warning = ttk.Label(row, text='', foreground='#F56C6C')
        warning.grid(row=1, column=1, sticky='w', pady=(3, 0))
        self.validation_labels[field.key] = warning
        var.trace_add('write', lambda *_: self.sync_states())
        self.sync_states()

    def values(self) -> dict:
        values: dict = {}
        for key, field in self.fields.items():
            var = self.variables[key]
            value: Any = var.get().strip()
            if field.kind == 'choice':
                value = next((item for text, item in self.choices[key] if text == value), '')
            elif field.kind == 'stores' or field.kind == 'categories':
                value = self.picked[key][:]
            elif field.kind == 'product':
                value = self.picked[key][0] if self.picked[key] else ''
            elif field.kind == 'category':
                value = '' if not self.picked[key] else var.get()
            elif field.kind == 'multiline':
                value = self.controls[key].get('1.0', 'end-1c').strip()
            values[key] = value
        return values

    def sync_states(self) -> None:
        values = self.values()
        blocked = not self.draft or bool(self.draft.write_block)
        unsupported_coupon = self.kind == 'coupon' and values.get('couponType') not in ('', '10')
        locked = self.busy or self.service.state not in ('idle', 'rejected')
        missing = self.service.field_errors(self.draft, values) if self.draft else {}
        for key, field in self.fields.items():
            warning = self.validation_labels.get(key)
            label = self.field_labels.get(key)
            if warning is not None:
                warning.configure(text=missing.get(key, ''))
            if label is not None:
                label.configure(foreground='#F56C6C' if key in missing else '')
            control = self.controls.get(key)
            if isinstance(control, DateInput):
                control.set_invalid(key in missing)
            if control is not None and key in missing and isinstance(control, (ttk.Entry, ttk.Combobox)):
                control.configure(style='Invalid.TCombobox' if field.kind == 'choice' else 'Invalid.TEntry')
            elif control is not None and isinstance(control, (ttk.Entry, ttk.Combobox)):
                control.configure(style='TCombobox' if field.kind == 'choice' else 'TEntry')
        ready = not missing and not locked and not blocked and not unsupported_coupon and self.draft is not None and len(self.fields) == len(self.draft.fields)
        self.save_button.configure(state='normal' if ready else 'disabled')
        if missing and not self.busy:
            self.status.set('\u8bf7\u5148\u5b8c\u5584\u6807\u7ea2\u5b57\u6bb5\u540e\u518d\u4fdd\u5b58')
        elif unsupported_coupon and not self.busy:
            self.status.set('\u5f53\u524d\u4ec5\u652f\u6301\u5df2\u6838\u9a8c\u7684\u5168\u573a\u62b5\u73b0\u5238\uff0c\u6240\u9009\u5238\u7c7b\u578b\u7684\u65b0\u589e\u89c4\u5219\u5c1a\u672a\u9002\u914d\u3002')
        elif not locked and not blocked and not self.busy:
            self.status.set('表单已读取；只有点击保存并新增才会写入后台。')
        for key, field in self.fields.items():
            enabled = not locked and not blocked and self.service.field_visible(field, self.fields, values)
            if key in ('commissionType','commissionValue'):
                enabled = enabled and values.get('hasGuiderCommission') == 1
            if key == 'selfrefundable':
                enabled = enabled and values.get('timeLimitType') in (1, 2, 3) and bool(values.get('showInEshop') or values.get('showInRShop'))
            control = self.controls.get(key)
            if control is not None:
                control.configure(state='readonly' if enabled and field.kind == 'choice' else 'normal' if enabled else 'disabled')

    def select_options(self, key: str) -> None:
        if not self.active() or self.busy:
            return
        field = self.fields[key]
        self.status.set('正在读取' + field.label + '，可随时取消')
        def selected(options: list[dict]) -> None:
            self.open_picker(key, options)
            self.status.set('请选择' + field.label)
        if field.kind == 'stores':
            selected([{'text': text, 'value': value} for text, value in self.draft.stores])
        else:
            self.job(lambda _notify: self.service.read_options(field.kind), selected)

    def open_picker(self, key: str, options: list[dict]) -> None:
        if not self.active():
            return
        field = self.fields[key]
        window = tk.Toplevel(self.window)
        window.title(field.label)
        self.host._place_child_window(window, 640, 500)
        window.transient(self.window)
        self.child_windows.add(window)
        selected = set(self.picked[key])
        def close() -> None:
            self.child_windows.discard(window)
            if window.winfo_exists():
                window.destroy()
        window.protocol('WM_DELETE_WINDOW', close)
        window.bind('<Escape>', lambda _e: (close(), 'break')[1])
        filter_var = tk.StringVar(master=window)
        ttk.Entry(window, textvariable=filter_var).pack(fill='x', padx=10, pady=8)
        content = ttk.Frame(window)
        content.pack(fill='both', expand=True, padx=10)
        tree = ttk.Treeview(content, columns=('name',), show='headings',
                            selectmode='extended' if field.kind in ('stores','categories') else 'browse')
        tree.heading('name', text=field.label)
        tree.column('name', width=520)
        scroll = ttk.Scrollbar(content, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        tree.pack(fill='both', expand=True)
        # Local filter and batched insertion; no server request per keystroke.
        generation = [0]
        rendered: dict[str, dict] = {}
        def filter_options(*_args: Any) -> None:
            if not self.active() or not window.winfo_exists():
                return
            generation[0] += 1
            token = generation[0]
            for iid in tree.get_children():
                row = rendered.get(iid)
                if row:
                    selected.discard(str(row['value']))
                    if iid in tree.selection():
                        selected.add(str(row['value']))
            tree.delete(*tree.get_children())
            rendered.clear()
            term = filter_var.get().casefold().strip()
            index = [0]
            def batch() -> None:
                if token != generation[0] or not self.active() or not window.winfo_exists():
                    return
                deadline = time.perf_counter() + .006
                while index[0] < len(options) and time.perf_counter() < deadline:
                    i = index[0]
                    index[0] += 1
                    item = options[i]
                    haystack = (str(item['text']) + str(item.get('pinyin',''))).casefold()
                    if term and term not in haystack:
                        continue
                    iid = str(i)
                    tree.insert('', 'end', iid=iid, values=(item['text'],))
                    rendered[iid] = item
                    if str(item['value']) in selected:
                        tree.selection_add(iid)
                if index[0] < len(options):
                    self.later(batch)
            batch()
        def accept() -> None:
            for iid in rendered:
                selected.discard(str(rendered[iid]['value']))
            selected.update(str(rendered[iid]['value']) for iid in tree.selection())
            if field.kind not in ('stores','categories'):
                selected.clear()
                selected.update(str(rendered[iid]['value']) for iid in tree.selection())
            self.picked[key] = sorted(selected)
            label = next((str(x['text']) for x in options if str(x['value']) in selected), '')
            self.variables[key].set('已选择 %d 项' % len(selected) if field.kind in ('stores','categories') else label or '未选择')
            close()
        buttons = ttk.Frame(window, padding=10)
        buttons.pack(fill='x')
        ttk.Button(buttons, text='取消', command=close).pack(side='right')
        ttk.Button(buttons, text='确定', command=accept).pack(side='right', padx=8)
        filter_var.trace_add('write', filter_options)
        tree.bind('<Double-1>', lambda event: self.picker_double_click(
            tree, event, accept, multiple=field.kind in ('stores', 'categories')))
        filter_options()

    @staticmethod
    def picker_double_click(tree: Any, event: Any, confirm: Callable, *, multiple: bool) -> str:
        """Accept single choices immediately; keep multi-choice pickers open."""
        row = tree.identify_row(event.y)
        if row and tree.identify_region(event.x, event.y) in ('tree', 'cell'):
            if multiple:
                tree.selection_add(row)
            else:
                tree.selection_set(row)
                confirm()
        return 'break'

    def save(self) -> None:
        if not self.active() or self.busy or not self.draft:
            return
        try:
            values = self.values()
            self.service.payload(self.draft, values)
        except NativeError as exc:
            self.status.set(str(exc))
            return
        if not messagebox.askyesno('确认新增', '将按当前表单创建一条新的后台记录，是否保存？', parent=self.window):
            return
        if not self.active() or self.busy:
            return
        self.progress.set(0)
        draft = self.draft
        self.job(lambda notify: self.service.save(draft, values, notify), self.saved, write=True)

    def saved(self, result: dict) -> None:
        self.changed = True
        self.progress.set(100)
        self.status.set('新增成功并已读回核对' if result['verified'] else '后台已接受；读回未唯一核对，请重新查询，勿重复新增')
        self.sync_states()
        # Closing a successful create refreshes only this module using its prior
        # filter/page state, after removing the transaction worker token.
        if result['verified']:
            self.close()
        # If accepted but not uniquely read back, leave the warning visible and
        # Save locked. Closing will query the module, never repeat the write.

    def cancel(self) -> None:
        self.close(notify=False)

    def close(self, *, notify: bool = True) -> None:
        if not self.alive:
            return
        self.alive = False
        self.epoch += 1
        self.service.cancel()
        if self.service.state == 'uncertain':
            if not hasattr(self.host, '_marketing_create_uncertain'):
                self.host._marketing_create_uncertain = set()
            self.host._marketing_create_uncertain.add((self.account, self.kind))
        for ident in list(self.after_ids):
            try:
                self.window.after_cancel(ident)
            except tk.TclError:
                pass
        self.after_ids.clear()
        for child in list(self.child_windows):
            try:
                child.destroy()
            except tk.TclError:
                pass
        self.child_windows.clear()
        self.window.destroy()
        if notify:
            self.closed(self.changed or self.service.state in ('committed','uncertain'))
