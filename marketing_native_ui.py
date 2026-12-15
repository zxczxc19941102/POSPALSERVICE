"""Cancellable native marketing editors, issuance dialogs and readable code tables."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
import tkinter as tk
import time
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Iterator

from marketing import PAGES
from ui_icons import trash_images
from report_table_ui import ReportTable
from marketing_native import NativeDraft, NativeError, NativeMarketingService, NativeUncertain, server_message


class NativeCodeTable(ReportTable):
    """Avoid one Tcl font measurement per short numeric code in large replies."""

    def __init__(self, master: tk.Misc, **kwargs: Any) -> None:
        super().__init__(master, **kwargs)
        self._numeric_chars = frozenset('0123456789-/:. ')
        self._numeric_width = max(self._font.measure(char) for char in self._numeric_chars) + 1

    def _schedule(self) -> None:
        if getattr(self, '_appending', False):
            self._append_pending = True
            return
        super()._schedule()

    @contextmanager
    def append_batch(self) -> Iterator[None]:
        """Append offscreen rows without repainting the same viewport per batch.

        Keep the scroll region current so scrolling during a load still works.
        Ordinary scrolling, resizing, selection and visible appends repaint as before.
        """
        begin = self._offsets[-1]
        self._appending, self._append_pending = True, False
        try:
            yield
        finally:
            self._appending = False
            if self._append_pending:
                if begin <= self.canvasy(self.winfo_height()):
                    super()._schedule()
                else:
                    width = max(sum(self._widths()), self.winfo_width())
                    height = max(self._offsets[-1], self.winfo_height())
                    tk.Canvas.configure(self, scrollregion=(0, 0, width, height))

    def _wrap(self, value: str, width: int) -> tuple[str, ...]:
        # Conservative glyph bound: longer/non-numeric text still uses the exact
        # shared wrapper. No dates, leading zeroes or source strings are changed.
        if (hasattr(self, '_numeric_width') and set(value) <= self._numeric_chars
                and len(value) * self._numeric_width <= width):
            return (value,)
        return super()._wrap(value, width)


class NativeMarketingWindow:
    """All HTTP is delegated to the existing executor; UI changes stay in Tk."""

    def __init__(self, host: Any, client: Any, kind: str, query: Any, action: Any,
                 page: int, size: int, valid: Callable[[], bool], closed: Callable[[bool], None]) -> None:
        self.host, self.kind, self.action = host, kind, action
        self.valid, self.closed = valid, closed
        self.service = NativeMarketingService(client, kind, query, action, page, size)
        self.window = tk.Toplevel(host)
        title = PAGES[kind][0] + ' · ' + action.label
        self.window.title(title)
        host._place_child_window(self.window, 780, 720)
        self.window.minsize(640, 520)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Escape>', lambda _: self.close())
        self.alive, self.busy, self.epoch, self.changed = True, False, 0, False
        self.variables: dict[str, tk.Variable] = {}
        self.options: dict[str, tuple] = {}
        self.field_widgets: dict[str, tuple] = {}
        self.initial_values: dict[str, Any] = {}
        self.context: dict = {}
        self.draft: NativeDraft | None = None
        self.log_ids: list[str] = []
        self._after_ids: set[str] = set()
        self._control_states: list[tuple[Any, tuple]] = []
        footer = ttk.Frame(self.window, padding=10); footer.pack(side='bottom', fill='x')
        self.status = tk.StringVar(master=self.window, value='正在读取后台…')
        ttk.Label(footer, textvariable=self.status, wraplength=570).pack(fill='x')
        self.progress = tk.DoubleVar(master=self.window, value=0)
        ttk.Progressbar(footer, variable=self.progress, maximum=100).pack(fill='x', pady=5)
        buttons = ttk.Frame(footer); buttons.pack(fill='x')
        self.primary = ttk.Button(buttons, text='保存并写入', command=self.save, state='disabled', style='Primary.TButton')
        self.primary.pack(side='right')
        self._trash_images = trash_images(self.window)
        self.delete_button = ttk.Button(buttons, text='删除', command=self.delete, state='disabled', style='Danger.TButton',
                                       image=(self._trash_images[0], 'disabled', self._trash_images[1]), compound='left')
        if self._supports_delete():
            self.delete_button.pack(side='right', padx=8)
        self.reload = ttk.Button(buttons, text='重新读取', command=self.load); self.reload.pack(side='left')
        ttk.Button(buttons, text='关闭', command=self.close).pack(side='right', padx=8)
        frame = ttk.Frame(self.window); frame.pack(fill='both', expand=True)
        self.canvas = tk.Canvas(frame, highlightthickness=0, borderwidth=0)
        scroll = ttk.Scrollbar(frame, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y'); self.canvas.pack(side='left', fill='both', expand=True)
        self.body = ttk.Frame(self.canvas, padding=12)
        item = self.canvas.create_window(0, 0, anchor='nw', window=self.body)
        self.body.bind('<Configure>', lambda _: self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>', lambda event: self.canvas.itemconfigure(item, width=event.width))
        self.window.bind('<MouseWheel>', lambda e: self.canvas.yview_scroll(-int(e.delta / 120), 'units'))
        self.mode = 'activity' if action.control == 'shareCouponQrCode' else ('codes' if action.control in ('btnProduceCode', 'produceGiftPackageCode', 'btnCreateCard') else 'edit')

    def _supports_delete(self) -> bool:
        return ((self.kind in {'prepaid', 'shopping', 'privilege'} and self.action.control == 'btnEditRule')
                or (self.kind == 'coupon' and self.action.control == 'btnEditPromotion')
                or (self.kind == 'gift' and self.action.control == 'btnEdit')
                or (self.kind == 'privilege' and self.action.control == 'btnDeleteRule')
                or (self.kind == 'custom_code' and self.action.control == 'updateGroup'))

    def active(self) -> bool:
        return self.alive and self.valid()

    def job(self, work: Callable, done: Callable, label: str, *, write: bool = False) -> None:
        if self.busy or not self.active():
            return
        self.busy = True; self.epoch += 1; epoch = self.epoch
        self.primary.configure(state='disabled'); self.reload.configure(state='disabled')
        if self._supports_delete():
            self.delete_button.configure(state='disabled')
        self.status.set(label)
        self.freeze_form()
        def current() -> bool:
            return self.active() and epoch == self.epoch
        def ok(value: Any) -> None:
            if not current():
                return
            self.busy = False
            self.reload.configure(state='normal')
            self.restore_form()
            self.update_delete_state()
            done(value)
        def bad(exc: Exception) -> None:
            if not current():
                return
            self.busy = False
            self.reload.configure(state='normal')
            self.restore_form()
            self.update_delete_state()
            text = str(exc) if isinstance(exc, NativeError) else '后台请求未完成，请重新查询后再试'
            self.status.set(text)
            self.primary.configure(state='disabled' if self.service.uncertain or self.service.issued or self.mode == 'activity' or self.mode == 'codes' and (write or not self.context) else 'normal')
            if self.mode == 'edit' and (not self.draft or self.draft.write_block):
                self.primary.configure(state='disabled')
            messagebox.showerror('服务器返回', text, parent=self.window)
        if write:
            def progress(text: str) -> None:
                if current():
                    try:
                        self.progress.set(float(text.split('%')[0]))
                    except ValueError:
                        pass
                    self.status.set(text)
            self.host.app.async_runner.submit_progress(work, ok, bad, progress)
        else:
            self.host.app.async_runner.submit(work, ok, bad)

    def freeze_form(self) -> None:
        """Freeze in-flight edit snapshots without disabling close or the main window."""
        self._control_states.clear()
        def visit(widget: Any) -> None:
            for child in widget.winfo_children():
                if isinstance(child, (ttk.Entry, ttk.Combobox, ttk.Checkbutton, ttk.Button)):
                    self._control_states.append((child, tuple(child.state())))
                    child.state(['disabled'])
                visit(child)
        visit(self.body)

    def restore_form(self) -> None:
        for widget, states in self._control_states:
            if widget.winfo_exists():
                widget.state(['!disabled', '!readonly', *states])
        self._control_states.clear()

    def schedule(self, callback: Callable, delay: int = 1) -> None:
        """Cancel every pending render callback before destroying its Tcl commands."""
        def run() -> None:
            self._after_ids.discard(ident)
            if self.active():
                callback()
        ident = self.window.after(delay, run)
        self._after_ids.add(ident)

    def load(self) -> None:
        if self.busy:
            return
        if self.mode == 'edit':
            self.job(self.service.load_edit, self.edit_loaded, '正在读取真实编辑资料…')
        elif self.mode == 'codes':
            self.job(self.service.code_context, self.codes_loaded, '正在读取后台制码规则…')
        else:
            self.job(self.service.activity, self.activity_loaded, '正在校验活动链接…')

    def clear(self) -> None:
        for widget in self.body.winfo_children():
            widget.destroy()
        self.variables.clear(); self.options.clear(); self.field_widgets.clear(); self.initial_values.clear()
        self.body.columnconfigure(1, weight=1)

    def batch(self, steps: Iterator, finished: Callable) -> None:
        epoch = self.epoch
        self.busy = True
        def next_row() -> None:
            if not self.active() or epoch != self.epoch:
                return
            try:
                next(steps)
            except StopIteration:
                self.busy = False; finished(); return
            self.schedule(next_row)
        next_row()

    def row(self, row: int, key: str, label: str, value: Any, *, options: tuple = (), readonly: bool = False, parent: Any = None) -> None:
        parent = self.body if parent is None else parent
        caption = ttk.Label(parent, text=label + '：', wraplength=200)
        caption.grid(row=row, column=0, sticky='e', padx=(0, 10), pady=4)
        var = tk.StringVar(master=self.window, value='' if value is None else str(value))
        self.variables[key] = var
        if options:
            self.options[key] = options
            var.set(next((text for text, item in options if str(item) == str(value)), '未识别：' + str(value)))
            widget = ttk.Combobox(parent, textvariable=var, values=[text for text, _ in options], state='disabled' if readonly else 'readonly')
        else:
            widget = ttk.Entry(parent, textvariable=var, state='readonly' if readonly else 'normal')
        widget.grid(row=row, column=1, sticky='ew', pady=4)
        self.field_widgets[key] = (caption, widget)

    def edit_loaded(self, draft: NativeDraft) -> None:
        self.service.uncertain = False
        self.draft = draft; self.clear()
        def steps() -> Iterator:
            for index, field in enumerate(draft.fields):
                value = draft.record.get(field.key)
                if self.kind == 'prepaid' and field.key == 'posPayCheckPwd':
                    value = 1 if value == 1 else None
                if field.kind == 'date' and value:
                    value = str(value)[:10]
                if field.key not in draft.record and field.options:
                    value = field.options[0][1]
                self.row(index, field.key, field.label, value, options=field.options, readonly=field.readonly)
                self.initial_values[field.key] = value
                yield
            ttk.Label(self.body, text='适用门店、商品范围及其他未显示设置保留后台原值，不会用空值覆盖。', wraplength=600).grid(
                row=len(draft.fields), column=0, columnspan=2, sticky='w', pady=10)
            yield
        def ready() -> None:
            deleting = self.action.control == 'btnDeleteRule'
            self.primary.configure(text='确认删除' if deleting else '保存并写入', command=self.delete if deleting else self.save, state='disabled' if draft.write_block or deleting and self.service.committed else 'normal')
            self.update_delete_state()
            self.status.set(draft.write_block or '资料已读取。修改后点击保存并写入；未修改不会提交。')
        self.batch(steps(), ready)

    def read_fields(self) -> dict:
        values = {}
        for key, var in self.variables.items():
            value = var.get()
            if key in self.options:
                matches = [item for text, item in self.options[key] if text == value]
                if not matches:
                    raise NativeError('请选择有效选项')
                value = matches[0]
            values[key] = value
        return values

    def delete(self) -> None:
        if (self.busy or not self.active() or not self.draft or not self._supports_delete()
                or self.service.uncertain or self.service.deleted):
            return
        try:
            warning = self.service.delete_warning(self.draft)
        except NativeError as exc:
            messagebox.showerror('服务器返回', str(exc), parent=self.window)
            return
        if not messagebox.askyesno('确认删除', warning, parent=self.window, icon='warning'):
            return
        if not self.active() or self.busy:
            return
        self.progress.set(0)
        self.delete_button.configure(state='disabled')
        self.job(lambda notify: self.service.delete_edit(self.draft, notify),
                 self.deleted, '0% · 准备删除', write=True)

    def update_delete_state(self) -> None:
        enabled = self._supports_delete() and self.draft is not None and not self.service.uncertain and not self.service.deleted
        self.delete_button.configure(state='normal' if enabled else 'disabled')

    def deleted(self, _result: dict) -> None:
        self.changed = True
        self.close()

    def save(self) -> None:
        if self.busy or self.service.uncertain or not self.draft or self.draft.write_block:
            return
        try:
            values = self.read_fields()
        except NativeError as exc:
            messagebox.showerror('参数错误', str(exc), parent=self.window)
            return
        changes = {}
        for field in self.draft.fields:
            old = self.draft.record.get(field.key, self.initial_values.get(field.key))
            if self.kind == 'prepaid' and field.key == 'posPayCheckPwd':
                old = 1 if old == 1 else None
            old = '' if old is None else str(old)
            current = '' if values[field.key] is None else str(values[field.key])
            if field.kind == 'date':
                old = old[:10]
            if not field.readonly and current != old:
                changes[field.key] = values[field.key]
        if not changes:
            self.status.set('资料与上一次读取无差异'); return
        if not messagebox.askyesno('确认写入', '将修改当前记录并写入后台，是否继续？', parent=self.window):
            return
        def done(saved: bool) -> None:
            self.changed |= saved
            self.status.set('100% · 后台已保存并核对' if saved else '资料与上一次读取无差异')
            self.progress.set(100 if saved else 0)
            self.load()
        self.job(lambda progress: self.service.save_edit(self.draft, changes, progress), done, '0% · 开始保存', write=True)

    def codes_loaded(self, context: dict) -> None:
        # Issuance timeouts require checking server logs; reading rules alone is not proof.
        self.context = context; self.clear()
        record = context['record']
        if self.kind == 'prepaid':
            self.prepaid_loaded(context)
            return
        self.row(0, 'recordName', '当前规则', record.get('name', ''), readonly=True)
        index = 1
        if self.kind == 'prepaid':
            definitions = [('cardNum', '制卡数量（最多10000）', ''),
                           ('cardNoNum', '卡号位数（4至32）', ''), ('passwordNum', '密码位数（4至32）', '')]
        else:
            noun = '券' if self.kind == 'coupon' else '码'
            ttk.Label(self.body, text='可直接制作%s。数量不能大于%d，编号可以是字母与数字混合，必须以正整数结尾，长度在5-20之间'
                      % (noun, context['limit']), wraplength=620).grid(row=index, column=0, columnspan=2, sticky='w', pady=6)
            index += 1
            self.row(index, 'quantity', '制券数量' if self.kind == 'coupon' else '制码数量', ''); index += 1
            if self.kind == 'coupon':
                var = tk.BooleanVar(master=self.window, value=False); self.variables['activate'] = var
                check = ttk.Checkbutton(self.body, text='是否立即激活', variable=var)
                check.grid(row=index, column=0, columnspan=2, sticky='w', pady=3); index += 1
                if context.get('expire_on_activation'):
                    check.state(['disabled'])
            options = ((('随机券', '2'), ('连号券', '1'), ('连号+两位随机数', '3')) if self.kind == 'coupon'
                       else (('随机码', '2'), ('连号码', '1')))
            self.row(index, 'mode', '券号类型' if self.kind == 'coupon' else '兑换码类型', '1', options=options); index += 1
            definitions = [('seed', '起始券号' if self.kind == 'coupon' else '起始兑换码', ''),
                           ('prefix', '前缀', ''), ('digits', '随机数位数', '')]
        for key, label, value in definitions:
            self.row(index, key, label, value); index += 1
        bools = []
        if self.kind != 'prepaid':
            bools += [('skip', '券号是否跳过数字4' if self.kind == 'coupon' else '兑换码是否跳过数字4')]
        for key, label in bools:
            var = tk.BooleanVar(master=self.window, value=False); self.variables[key] = var
            check = ttk.Checkbutton(self.body, text=label, variable=var)
            check.grid(row=index, column=0, columnspan=2, sticky='w', pady=3)
            if self.kind == 'gift' and key == 'activate' or context.get('expire_on_activation') and key == 'activate':
                check.configure(state='disabled')
            index += 1
        if self.kind != 'prepaid':
            self.row(index, 'begin', '记录开始日期', (date.today() - timedelta(days=30)).isoformat()); index += 1
            self.row(index, 'end', '记录结束日期', date.today().isoformat()); index += 1
            bar = ttk.Frame(self.body); bar.grid(row=index, column=0, columnspan=2, sticky='w', pady=5); index += 1
            ttk.Button(bar, text='查询制码记录', command=self.query_logs).pack(side='left')
            ttk.Button(bar, text='查看选中记录券码', command=self.query_codes).pack(side='left', padx=8)
            area = ttk.Frame(self.body); area.grid(row=index, column=0, columnspan=2, sticky='ew')
            self.table = NativeCodeTable(area, show='headings', height=8)
            vs = ttk.Scrollbar(area, orient='vertical', command=self.table.yview)
            hs = ttk.Scrollbar(area, orient='horizontal', command=self.table.xview)
            self.table.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
            self.table.grid(row=0, column=0, sticky='nsew'); vs.grid(row=0, column=1, sticky='ns'); hs.grid(row=1, column=0, sticky='ew')
            area.columnconfigure(0, weight=1)
            self.table.bind('<Double-1>', lambda _: self.query_codes())
            self.table.bind('<Return>', lambda _: self.query_codes())
        if self.kind != 'prepaid':
            self.field_widgets['mode'][1].bind('<<ComboboxSelected>>', lambda _: self.change_code_type())
            self.change_code_type()
        self.primary.configure(text='确认制卡' if self.kind == 'prepaid' else '确认提交', command=self.produce,
                               state='disabled' if self.service.uncertain or self.service.issued else 'normal')
        if self.kind == 'prepaid':
            self.status.set('规则已读取；只在点击确认后生成。制卡不会自动重试。')

    def prepaid_loaded(self, context: dict) -> None:
        summary, rule = context['summary'], context['summary'].get('PrepaidCardRule', context['record'])
        ttk.Label(self.body, text='您可以通过导入或者随机生成卡号密码2种方式批量制卡', wraplength=610).grid(
            row=0, column=0, columnspan=2, sticky='w', pady=5)
        for i, (label, value) in enumerate((('预付卡名', rule.get('name')), ('卡面金额', rule.get('cardAmount')),
                ('制卡数', summary.get('TotalCardNum')), ('销售数', summary.get('ActivateCardNum')), ('总余额', summary.get('TotalBalance'))), 1):
            self.row(i, 'summary%d' % i, label, value, readonly=True)
        var = tk.BooleanVar(master=self.window, value=False); self.variables['activate'] = var
        ttk.Checkbutton(self.body, text='立即激活', variable=var, command=self.change_activation).grid(row=6, column=0, columnspan=2, sticky='w', pady=6)
        options = tuple((str(x['text']), str(x['value'])) for x in context['payments'])
        self.row(7, 'payment', '支付方式', options[0][1] if options else '', options=options)
        cashiers = (('- 选择收银员 -', '0'),) + tuple((str(x['text']), str(x['value'])) for x in context['cashiers'])
        self.row(8, 'cashier', '收银员', '0', options=cashiers)
        self.change_activation()
        self.card_tabs = ttk.Notebook(self.body)
        self.card_tabs.grid(row=9, column=0, columnspan=2, sticky='ew', pady=8)
        self.import_tab, self.random_tab = ttk.Frame(self.card_tabs, padding=10), ttk.Frame(self.card_tabs, padding=10)
        self.card_tabs.add(self.import_tab, text='导入制卡')
        self.card_tabs.add(self.random_tab, text='随机生成卡号密码制卡')
        for frame in (self.import_tab, self.random_tab):
            frame.columnconfigure(1, weight=1)
        ttk.Button(self.import_tab, text='下载导入模板', command=self.download_template).grid(row=0, column=0, sticky='w', pady=6)
        self.row(1, 'import_file', '导入文件', '', readonly=True, parent=self.import_tab)
        ttk.Button(self.import_tab, text='选择文件', command=self.choose_import_file).grid(row=2, column=0, sticky='w', pady=6)
        ttk.Button(self.import_tab, text='上传', command=self.import_cards).grid(row=2, column=1, sticky='w', pady=6)
        for i, (key, label) in enumerate((('cardNoNum', '卡号位数（4~32）'), ('passwordNum', '密码位数（4~32）'), ('cardNum', '制卡数量（最多10000条）'))):
            self.row(i, key, label, '', parent=self.random_tab)
        self.card_tabs.bind('<<NotebookTabChanged>>', lambda _: self.card_tab_changed())
        self.card_tab_changed()
        self.status.set('请选择制卡方式，确认后才会写入后台。')

    def change_activation(self) -> None:
        for key in ('payment', 'cashier'):
            for widget in self.field_widgets.get(key, ()):
                widget.grid() if self.variables['activate'].get() else widget.grid_remove()

    def card_tab_changed(self) -> None:
        importing = self.card_tabs.select() == str(self.import_tab)
        self.primary.configure(text='上传' if importing else '制卡', command=self.import_cards if importing else self.produce,
                               state='disabled' if self.busy or self.service.uncertain or self.service.issued else 'normal')

    def choose_import_file(self) -> None:
        filename = filedialog.askopenfilename(parent=self.window, title='选择制卡导入文件', filetypes=[('Excel 97-2003', '*.xls')])
        if filename:
            self.variables['import_file'].set(filename)

    def download_template(self) -> None:
        filename = filedialog.asksaveasfilename(parent=self.window, title='保存导入模板', defaultextension='.xls', initialfile='制卡入库模板.xls', filetypes=[('Excel 97-2003', '*.xls')])
        if filename:
            def downloaded(_: Any) -> None:
                self.status.set('导入模板已保存')
                self.card_tab_changed()
            self.job(lambda: self.service.download_card_template(filename), downloaded, '正在下载导入模板…')

    def import_cards(self) -> None:
        if self.busy or self.service.uncertain or self.service.issued:
            return
        try:
            values = self.read_fields()
            self.service.activation_payload(self.context, values)
            filename = values.get('import_file', '')
            if not filename:
                raise NativeError('请选择要导入文件')
        except NativeError as exc:
            messagebox.showerror('参数错误', str(exc), parent=self.window); return
        if not messagebox.askyesno('确认导入制卡', '将按选定的xls文件真实制卡，是否继续？', parent=self.window):
            return
        def done(data: dict) -> None:
            self.changed = True
            self.status.set(server_message(data, '已制卡成功，新增卡数量：%s，激活卡数量：%s' % (data.get('newCardNum', '-'), data.get('activatedNum', '-'))))
            self.primary.configure(state='disabled')
        self.job(lambda _: self.service.import_cards(self.context, values, filename), done, '正在上传并制卡，请勿重复点击…', write=True)

    def change_code_type(self) -> None:
        """Match official changeCodeType: hide and clear the inactive parameters."""
        mode = dict(self.options['mode'])[self.variables['mode'].get()]
        continuous = mode != '2'
        for key in ('seed', 'prefix', 'digits'):
            shown = continuous if key == 'seed' else not continuous
            for widget in self.field_widgets[key]:
                widget.grid() if shown else widget.grid_remove()
            if not shown:
                self.variables[key].set('')
        self.status.set('请设置制券规则，点击确认开始制券....' if self.kind == 'coupon'
                        else '请设置制码规则，点击确认开始制码....')

    def query_logs(self) -> None:
        if not self.busy:
            begin, end = self.variables['begin'].get(), self.variables['end'].get()
            self.job(lambda: self.service.logs(self.context, begin, end),
                     self.show_table, '正在查询制码记录…')

    def query_codes(self) -> None:
        selection = self.table.selection()
        if not selection:
            self.status.set('请先选中一条制码记录'); return
        index = int(selection[0])
        if index >= len(self.log_ids) or not self.log_ids[index]:
            self.status.set('当前列表没有可查看的制码记录标识'); return
        self.job(lambda: self.service.codes(self.context, self.log_ids[index]), self.show_table, '正在读取券码…')

    def show_table(self, result: dict) -> None:
        self.log_ids = result['log_ids']
        children = self.table.get_children()
        if children:
            self.table.delete(*children)
        self.busy = True
        columns = tuple(str(i) for i in range(len(result['columns'])))
        self.table.configure(columns=columns)
        for index, title in enumerate(result['columns']):
            self.table.heading(str(index), text=title); self.table.column(str(index), width=140, stretch=False)
        self.table.prepare_columns()
        rows = iter(enumerate(result['rows']))
        epoch = self.epoch
        def insert() -> None:
            if not self.active() or self.epoch != epoch:
                return
            deadline = time.perf_counter() + .002
            with self.table.append_batch():
                for _ in range(64):
                    try:
                        index, row = next(rows)
                    except StopIteration:
                        self.busy = False
                        self.status.set('共%d条记录' % len(result['rows']) if result['rows'] else '未查询到符合条件的记录')
                        self.primary.configure(state='disabled' if self.service.uncertain or self.service.issued else 'normal'); return
                    self.table.insert('', 'end', iid=str(index), values=row.values)
                    if time.perf_counter() >= deadline:
                        break
            self.schedule(insert)
        insert()

    def produce(self) -> None:
        if self.busy or self.service.uncertain or self.service.issued:
            return
        try:
            values = self.read_fields()
            self.service.build_codes(self.context, values)
        except NativeError as exc:
            messagebox.showerror('参数错误', str(exc), parent=self.window); return
        quantity = values.get('cardNum', values.get('quantity'))
        name = self.context['record'].get('name', '')
        if not messagebox.askyesno('确认生成', '规则：%s\n数量：%s\n将真实生成卡或券码，是否继续？' % (name, quantity), parent=self.window):
            return
        def done(data: dict) -> None:
            self.changed = True
            if data.get('useJob'):
                self.status.set(server_message(data, '后台已接收任务，尚未完成；任务号：' + str(data.get('orderNo', '-'))))
            else:
                count = data.get('newCodeNum', data.get('newCardNum'))
                codes = data.get('codeList')
                if count is None and isinstance(codes, list):
                    count = len(codes)
                self.status.set(server_message(data, '后台已响应生成，返回数量：' + str(count if count is not None else '-')))
                if isinstance(codes, list) and self.kind != 'prepaid':
                    self.query_logs()
            # Prevent reusing a generation command accidentally. A reload is explicit.
            self.primary.configure(state='disabled')
        self.job(lambda _progress: self.service.produce(self.context, values), done, '正在提交生成请求，请勿重复点击…', write=True)

    def activity_loaded(self, result: dict) -> None:
        self.clear()
        self.row(0, 'name', '活动名称', result['name'], readonly=True)
        self.row(1, 'url', '有效活动链接', result['url'], readonly=True)
        def copy() -> None:
            self.window.clipboard_clear(); self.window.clipboard_append(result['url'])
            self.status.set('活动链接已复制')
        ttk.Button(self.body, text='复制活动链接', command=copy).grid(row=2, column=1, sticky='w', pady=8)
        self.primary.pack_forget()
        self.status.set('活动链接页面已响应。移动端授权及兑换条件以店铺服务器为准。')

    def close(self, *, notify: bool = True) -> None:
        if not self.alive:
            return
        self.alive = False; self.epoch += 1
        self.service.cancel()
        for ident in self._after_ids:
            self.window.after_cancel(ident)
        self._after_ids.clear()
        self.window.destroy()
        if notify:
            self.closed(self.changed or self.service.committed)

    def cancel(self) -> None:
        self.close(notify=False)
