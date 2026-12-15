"""Native marketing queries; all network I/O runs in the existing async runner."""
from __future__ import annotations

import math
import time
import tkinter as tk
from tkinter import ttk

from marketing import MarketingPageUnavailable, PAGES
from marketing_query import MarketingQuery, MarketingReader, STATUS_OPTIONS
from report_table_ui import EMPTY_REPORT_TEXT
from marketing_table_ui import MarketingTable
from marketing_actions import MarketingAction
from reports import ReportPage
from marketing_create import CREATE_KINDS, CREATE_LABELS, create_entry


class MarketingFilterBar(ttk.Frame):
    """Wrap intact label/control groups to the next row when space runs out."""

    GAP = 8
    ROW_GAP = 5

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, height=28)
        self._items: list[tk.Widget] = []
        self._layout_job: str | None = None
        self._layout_key: tuple = ()
        self.bind("<Configure>", self._schedule_layout, add="+")
        self.bind("<<ThemeChanged>>", self._schedule_layout, add="+")
        self.bind("<Destroy>", self._destroy_layout, add="+")

    def add(self, widget: tk.Widget) -> None:
        """Manage a direct child without making its requested width grow the page."""
        self._items.append(widget)
        widget.bind("<Configure>", self._schedule_layout, add="+")
        self._schedule_layout()

    def group(self) -> ttk.Frame:
        """Keep a field label with its editor when wrapping."""
        frame = ttk.Frame(self)
        self.add(frame)
        return frame

    def _schedule_layout(self, _event: tk.Event | None = None) -> None:
        if self._layout_job is None:
            self._layout_job = self.after_idle(self._layout_items)

    def _layout_items(self) -> None:
        self._layout_job = None
        width = self.winfo_width()
        if width <= 1:
            return
        items = [item for item in self._items if not getattr(item, "_marketing_hidden", False)]
        sizes = [(item.winfo_reqwidth(), item.winfo_reqheight()) for item in items]
        key = (width, tuple(sizes))
        if key == self._layout_key:
            return
        self._layout_key = key
        rows: list[list[tuple[tk.Widget, int, int]]] = [[]]
        used = 0
        for item, (requested, height) in zip(items, sizes):
            item_width = min(requested, width)
            next_width = used + (self.GAP if rows[-1] else 0) + item_width
            if rows[-1] and next_width > width:
                rows.append([])
                used = 0
            if rows[-1]:
                used += self.GAP
            rows[-1].append((item, item_width, height))
            used += item_width
        y = 0
        for row in rows:
            row_height = max((height for _, _, height in row), default=28)
            x = 0
            for item, item_width, height in row:
                item_y = y + (row_height - height) // 2
                if (item.winfo_x(), item.winfo_y(), item.winfo_width(), item.winfo_height()) != (x, item_y, item_width, height):
                    item.place(x=x, y=item_y, width=item_width, height=height)
                x += item_width + self.GAP
            y += row_height + self.ROW_GAP
        # Height is derived from rows, never accumulated across Configure events.
        new_height = max(28, y - self.ROW_GAP)
        if self.winfo_reqheight() != new_height:
            self.configure(height=new_height)

    def _destroy_layout(self, event: tk.Event) -> None:
        if event.widget is self and self._layout_job is not None:
            self.after_cancel(self._layout_job)
            self._layout_job = None


class MarketingPanelMixin:
    """Account-scoped native lists with explicit official editor operations."""

    def _build_marketing_panel(self) -> None:
        panel = ttk.Frame(self.catalog_pane)
        self.catalog_pane.add(panel, text="营销")
        self.marketing_pane = ttk.Notebook(panel)
        self.marketing_pane.pack(fill="both", expand=True, padx=8, pady=8)
        self._marketing_workers: dict = {}  # Cancel any legacy worker during teardown.
        self._marketing_tokens: dict[str, object] = {}
        self._marketing_status: dict[str, tk.StringVar] = {}
        self._marketing_widgets: dict[str, dict] = {}
        self._marketing_states: dict[str, dict] = {}
        self._marketing_jobs: dict[str, str] = {}
        self._marketing_tab_kinds: dict[str, str] = {}
        self._marketing_auto_query_kinds = frozenset(
            {"pass", "coupon", "prepaid", "shopping", "privilege", "gift"}
        )
        for kind, (title, _path) in PAGES.items():
            page = ttk.Frame(self.marketing_pane, padding=8)
            self.marketing_pane.add(page, text=title)
            self._marketing_tab_kinds[str(page)] = kind
            page.columnconfigure(0, weight=1)
            page.rowconfigure(2, weight=1)
            toolbar = MarketingFilterBar(page)
            toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
            filters: dict[str, tk.StringVar] = {}
            widgets: dict = {"filters": filters, "combos": {}, "choices": {},
                             "render_token": None, "toolbar": toolbar}
            self._marketing_widgets[kind] = widgets
            self._marketing_states[kind] = {}
            if kind != "custom_code":
                group = toolbar.group()
                ttk.Label(group, text="门店").pack(side="left")
                store = ttk.Combobox(group, state="readonly", width=16)
                store.pack(side="left", padx=(4, 0))
                widgets["combos"]["store"] = store
                self._marketing_choices(kind, "store", [("全部门店" if kind == "coupon" else "当前门店", "")])
            if kind in {"pass", "coupon", "prepaid", "gift", "custom_code"}:
                filters["keyword"] = tk.StringVar(master=self)
                group = toolbar.group()
                ttk.Label(group, text="名称 / 关键字").pack(side="left")
                entry = ttk.Entry(group, textvariable=filters["keyword"], width=20)
                entry.pack(side="left", padx=(4, 0))
                entry.bind("<Return>", lambda _e, k=kind: self._query_marketing(k))
            if kind in STATUS_OPTIONS:
                combo = ttk.Combobox(toolbar, state="readonly", width=9)
                toolbar.add(combo)
                widgets["combos"]["status"] = combo
                self._marketing_choices(kind, "status", list(STATUS_OPTIONS[kind]))
            if kind == "coupon":
                group = toolbar.group()
                ttk.Label(group, text="优惠券类型").pack(side="left")
                combo = ttk.Combobox(group, state="readonly", width=18)
                combo.pack(side="left", padx=(4, 0))
                widgets["combos"]["coupon_type"] = combo
                self._marketing_choices(kind, "coupon_type", [("全部类型", "")])
            if kind == "prepaid":
                for key, label, width in (("begin", "开始日期", 12), ("end", "结束日期", 12),
                                          ("card_number", "卡号", 18)):
                    filters[key] = tk.StringVar(master=self)
                    group = toolbar.group()
                    ttk.Label(group, text=label).pack(side="left")
                    entry = ttk.Entry(group, textvariable=filters[key], width=width)
                    entry.pack(side="left", padx=(4, 0))
                    entry.bind("<Return>", lambda _e, k=kind: self._query_marketing(k))
                toolbar.add(ttk.Label(toolbar, text="日期格式 YYYY-MM-DD，可留空"))
            button = ttk.Button(toolbar, text="查询后台数据", style="Primary.TButton",
                                command=lambda k=kind: self._query_marketing(k))
            toolbar.add(button)
            widgets["button"] = button
            if kind in CREATE_KINDS:
                create = ttk.Button(toolbar, text=CREATE_LABELS[kind], style="Primary.TButton",
                                    command=lambda k=kind: self._open_marketing_create(k), state="disabled")
                # Keep the control in the responsive toolbar but hide it until an
                # authenticated HTML snapshot confirms the official permission.
                widgets["create"] = create
                widgets["create_visible"] = False
            table_frame = ttk.Frame(page)
            table_frame.grid(row=2, column=0, sticky="nsew")
            table_frame.rowconfigure(0, weight=1)
            table_frame.columnconfigure(0, weight=1)
            tree = MarketingTable(table_frame, command=lambda iid, action, k=kind: self._marketing_action(k, iid, action))
            tree.grid(row=0, column=0, sticky="nsew")
            vertical = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
            vertical.grid(row=0, column=1, sticky="ns")
            horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=tree.xview)
            horizontal.grid(row=1, column=0, sticky="ew")
            tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
            widgets["tree"] = tree
            footer = ttk.Frame(page)
            footer.grid(row=3, column=0, sticky="ew", pady=(5, 0))
            footer.columnconfigure(0, weight=1)
            status = tk.StringVar(master=self, value="尚未查询")
            self._marketing_status[kind] = status
            ttk.Label(footer, textvariable=status).grid(row=0, column=0, sticky="w")
            if kind == "coupon":
                for column, (key, text, delta) in enumerate((("previous", "上一页", -1), ("next", "下一页", 1)), 1):
                    nav = ttk.Button(footer, text=text, state="disabled",
                                     command=lambda d=delta: self._turn_marketing(d))
                    nav.grid(row=0, column=column, padx=3)
                    widgets[key] = nav
                size = ttk.Combobox(footer, values=(20, 50, 100), state="readonly", width=5)
                size.set("50")
                size.grid(row=0, column=3, padx=5)
                widgets["page_size"] = size
                ttk.Label(footer, text="条/页（下次查询）").grid(row=0, column=4)

        # Bind physical user navigation only; Tk can emit NotebookTabChanged while
        # widgets are being constructed, which must not launch background requests.
        self.marketing_pane.bind("<ButtonRelease-1>", self._marketing_tab_changed, add="+")
        for sequence in ("<KeyRelease-Left>", "<KeyRelease-Right>", "<KeyRelease-Home>", "<KeyRelease-End>"):
            self.marketing_pane.bind(sequence, self._marketing_tab_changed, add="+")

    def _marketing_tab_changed(self, _event: tk.Event | None = None) -> None:
        """Refresh the selected supported marketing list when its tab is opened."""
        try:
            kind = self._marketing_tab_kinds.get(self.marketing_pane.select(), "")
        except tk.TclError:
            return
        if kind in self._marketing_auto_query_kinds and self._logged_in and not self._global_stopped:
            self._query_marketing(kind)

    def _marketing_choices(self, kind: str, key: str, choices: list[tuple[str, str]]) -> None:
        widgets = self._marketing_widgets[kind]
        combo = widgets["combos"][key]
        old = self._marketing_choice(kind, key)
        # IDs disambiguate equal store names without ever showing credentials.
        labels = [label for label, _value in choices]
        displayed = [(label + " [" + value + "]" if labels.count(label) > 1 else label, value)
                     for label, value in choices]
        widgets["choices"][key] = displayed
        combo.configure(values=[label for label, _value in displayed])
        combo.current(next((i for i, (_label, value) in enumerate(displayed) if value == old), 0))

    def _marketing_choice(self, kind: str, key: str) -> str:
        widgets = self._marketing_widgets[kind]
        choices = widgets["choices"].get(key, [])
        combo = widgets["combos"].get(key)
        index = combo.current() if combo is not None else -1
        return choices[index][1] if 0 <= index < len(choices) else ""

    def _open_marketing_page(self, kind: str) -> None:
        """Compatibility entrypoint now queries the native panel, never opens a URL."""
        self._query_marketing(kind)

    def _query_marketing(self, kind: str, page: int = 1, *, navigation: bool = False) -> None:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if (kind not in PAGES or kind in self._marketing_tokens or kind in self._marketing_jobs
                or kind in self._marketing_workers):
            return
        if self._global_stopped:
            self._set_status("当前已停止全部操作，请先刷新恢复后再查询", error=True)
            return
        widgets = self._marketing_widgets[kind]
        state = self._marketing_states[kind]
        if navigation:
            query, size, reader = state["query"], state["result"].page_size, state["reader"]
        else:
            query = MarketingQuery(**{key: var.get().strip() for key, var in widgets["filters"].items()},
                                   **{key: self._marketing_choice(kind, key) for key in widgets["combos"]})
            size = int(widgets["page_size"].get()) if kind == "coupon" else 50
            reader = MarketingReader(self.app.get_client())
        self._cancel_marketing_render(kind)
        widgets["render_token"] = None
        widgets["button"].configure(state="disabled")
        if "create" in widgets:
            widgets["create"].configure(state="disabled")
        for key in ("previous", "next"):
            if key in widgets:
                widgets[key].configure(state="disabled")
        # Do not leave old matching records visible if the new query fails.
        widgets["tree"].delete(*widgets["tree"].get_children())
        widgets["tree"].show_empty("")
        token, account = object(), self._account_key()
        self._marketing_tokens[kind] = token
        self._marketing_status[kind].set("正在查询%s，第 %d 页" % (PAGES[kind][0], page))

        def valid() -> bool:
            return (self._marketing_tokens.get(kind) is token and self._logged_in
                    and self._account_key() == account)

        def done(result: ReportPage) -> None:
            if not valid():
                return
            self._marketing_tokens.pop(kind, None)
            context = reader.contexts[kind]
            prefix = [("全部门店" if kind == "coupon" else "当前门店", "")]
            if "store" in widgets["combos"]:
                self._marketing_choices(kind, "store", prefix + context.stores)
            if kind == "coupon":
                self._marketing_choices(kind, "coupon_type", [("全部类型", "")] + context.coupon_types)
            self._marketing_states[kind] = {"reader": reader, "query": query, "result": result}
            self._sync_marketing_create(kind, "", verified_label=getattr(reader, "_native_create_label", ""))
            if hasattr(self, "_marketing_create_uncertain"):
                self._marketing_create_uncertain.discard((account, kind))
            self._render_marketing(kind, result, account)

        def failed(exc: Exception) -> None:
            if not valid():
                return
            self._marketing_tokens.pop(kind, None)
            self._marketing_states[kind] = {}
            self._sync_marketing_create(kind, "")
            widgets["button"].configure(state="normal")
            text = (str(exc) if isinstance(exc, MarketingPageUnavailable)
                    else "查询失败：网络超时、连接异常或任务已停止，请重试或重新登录")
            self._marketing_status[kind].set(text)
            self._set_status(text, error=True)

        def progress(text: str) -> None:
            if valid():
                self._marketing_status[kind].set(text)

        def query_task(notify):
            result = reader.query(kind, query, page, size, notify)
            # Official pages can exceed 200 KB. Parse the entry in the worker,
            # never inside the Tk callback that paints the query result.
            reader._native_create_label = create_entry(reader.context_html.get(kind, ""), kind)
            return result
        self.app.async_runner.submit_progress(query_task, done, failed, progress)

    def _render_marketing(self, kind: str, result: ReportPage, account: str) -> None:
        widgets = self._marketing_widgets[kind]
        tree = widgets["tree"]
        keys = tuple("c%d" % i for i in range(len(result.columns)))
        tree.configure(columns=keys)
        for index, (key, label) in enumerate(zip(keys, result.columns)):
            options = result.column_options[index] if index < len(result.column_options) else {}
            tree.heading(key, text=label)
            action_width = max((sum(len(a.label) for a in getattr(row, "actions", ())) * 14
                                + len(getattr(row, "actions", ())) * 16 + 24
                                for row in result.rows), default=140) if label == "操作" else 0
            tree.column(key, width=max(100, action_width, options.get("width", 145)), minwidth=50,
                        anchor=options.get("anchor", "w"))
        tree.prepare_columns()
        tree.show_empty(EMPTY_REPORT_TEXT if not result.rows else "")
        tree.yview_moveto(0)
        render_token = object()
        widgets["render_token"] = render_token

        def batch(start: int = 0) -> None:
            self._marketing_jobs.pop(kind, None)
            if (widgets.get("render_token") is not render_token or not self._logged_in
                    or self._account_key() != account):
                return
            deadline, index = time.perf_counter() + .006, start
            while index < len(result.rows):
                row = result.rows[index]
                tree.insert("", "end", iid=str(index), values=row.display_values or row.values,
                            cell_options=row.cell_options)
                tree.set_actions(str(index), getattr(row, "actions", ()))
                index += 1
                if index - start >= 30 or time.perf_counter() >= deadline:
                    break
            if index < len(result.rows):
                self._marketing_status[kind].set("正在显示 %d / %d 条记录" % (index, len(result.rows)))
                self._marketing_jobs[kind] = self.after(1, lambda: batch(index))
            else:
                widgets["button"].configure(state="normal")
                pages = max(1, math.ceil(result.total / result.page_size))
                text = (result.summary or "共 %d 条记录" % result.total)
                if not result.complete:
                    text += "；第 %d / %d 页，本页 %d 条" % (result.page, pages, len(result.rows))
                    widgets["previous"].configure(state="normal" if result.page > 1 else "disabled")
                    widgets["next"].configure(state="normal" if result.page < pages else "disabled")
                if not result.rows:
                    text = EMPTY_REPORT_TEXT + "；" + text
                self._marketing_status[kind].set(text)
        batch()

    def _sync_marketing_create(self, kind: str, html: str, *, verified_label: str | None = None) -> None:
        """Show only official account-authorized entry, never infer from record edit."""
        widgets = self._marketing_widgets[kind]
        button = widgets.get("create")
        if button is None:
            return
        label = create_entry(html, kind) if verified_label is None else verified_label
        if not isinstance(label, str):
            label = ""
        toolbar = widgets["toolbar"]
        if label and not widgets["create_visible"]:
            toolbar.add(button)
            widgets["create_visible"] = True
        button._marketing_hidden = not bool(label)
        if not label:
            button.place_forget()
        toolbar._layout_key = ()
        toolbar._schedule_layout()
        button.configure(text=label or CREATE_LABELS[kind], state="normal" if label else "disabled")

    def _open_marketing_create(self, kind: str) -> None:
        """Native independent create workflow. All permission/option IO is async."""
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if (kind not in CREATE_KINDS or self._global_stopped or kind in self._marketing_tokens
                or kind in self._marketing_workers or kind in self._marketing_jobs):
            return
        state = self._marketing_states.get(kind, {})
        reader = state.get("reader")
        # The query worker already parsed the official page. Rechecking here
        # would block Tk on large HTML; service.load revalidates asynchronously.
        label = getattr(reader, "_native_create_label", "") if reader else ""
        if label != CREATE_LABELS.get(kind):
            self._set_status("请先查询并确认当前账号具有官方新增权限", error=True)
            return
        from marketing_create_ui import NativeMarketingCreateWindow
        account, token = self._account_key(), object()
        client = self.app.get_client()
        self._marketing_tokens[kind] = token
        widgets = self._marketing_widgets[kind]
        widgets["button"].configure(state="disabled")
        widgets["create"].configure(state="disabled")
        page = state["result"].page
        def valid() -> bool:
            return (self._marketing_tokens.get(kind) is token and self._logged_in
                    and not self._global_stopped and self._account_key() == account)
        def closed(changed: bool) -> None:
            if not valid():
                return
            self._marketing_tokens.pop(kind, None)
            self._marketing_workers.pop(kind, None)
            widgets["button"].configure(state="normal")
            widgets["create"].configure(state="normal")
            if changed:
                self._query_marketing(kind, page, navigation=True)
        try:
            editor = NativeMarketingCreateWindow(self, client, kind, state["query"], valid, closed)
            self._marketing_workers[kind] = editor
            editor.start()
        except Exception:
            worker = self._marketing_workers.pop(kind, None)
            if worker:
                worker.cancel()
            self._marketing_tokens.pop(kind, None)
            widgets["button"].configure(state="normal")
            widgets["create"].configure(state="normal")
            self._set_status("新增窗口未能初始化，请重新查询", error=True)

    def _marketing_action(self, kind: str, iid: str, action: MarketingAction) -> None:
        """Capture UI geometry now; permission reads and process waits stay off Tk."""
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return
        if (self._global_stopped or kind in self._marketing_workers or kind in self._marketing_tokens
                or kind in self._marketing_jobs):
            return
        state = self._marketing_states.get(kind, {})
        result = state.get("result")
        try:
            index = int(iid)
            if index < 0 or result is None or action not in getattr(result.rows[index], "actions", ()):
                return
        except (ValueError, IndexError):
            return
        if ((kind == 'privilege' and action.control == 'btnDeleteRule')
                or (kind == 'custom_code' and action.control == 'deleteGroup')):
            self._confirm_delete_marketing(kind, state, action)
            return
        if kind == "pass" and action.control == "btnEditPassProduct":
            self._open_native_pass_editor(state, action)
            return
        if action.control == "shareCouponQrCode" and kind in {"coupon", "gift"}:
            self._precheck_marketing_activity(kind, state, action)
            return
        if ((kind == 'custom_code' and action.control == 'updateGroup')
                or (kind in {"prepaid", "shopping", "privilege"} and action.control == "btnEditRule")
                or (kind == "coupon" and action.control in {"btnEditPromotion", "btnProduceCode", "shareCouponQrCode"})
                or (kind == "prepaid" and action.control == "btnCreateCard")
                or (kind == "gift" and action.control in {"btnEdit", "produceGiftPackageCode", "shareCouponQrCode"})):
            self._open_native_marketing(kind, state, action)
            return
        # Unknown backend actions never fall back to a foreground WebView.
        label = action.label or "\u8be5\u64cd\u4f5c"
        text = f"{label}\u6682\u672a\u5b8c\u6210\u8f6f\u4ef6\u5185\u9002\u914d\uff0c\u5df2\u963b\u6b62\u6253\u5f00\u540e\u53f0\u7f51\u9875\uff1b\u5f53\u524d\u5217\u8868\u4e0e\u5df2\u652f\u6301\u64cd\u4f5c\u4e0d\u53d7\u5f71\u54cd"
        self._marketing_status[kind].set(text)
        self._set_status(text, error=True)

    def _open_native_pass_editor(self, state: dict, action: MarketingAction) -> None:
        """Open immediately; read/save callbacks remain account/token scoped."""
        from pass_editor_ui import PassEditorWindow
        account = self._account_key()
        client = self.app.get_client()
        token = object()
        self._marketing_tokens["pass"] = token
        widgets = self._marketing_widgets["pass"]
        widgets["button"].configure(state="disabled")

        def valid() -> bool:
            return (self._marketing_tokens.get("pass") is token and self._logged_in
                    and not self._global_stopped and self._account_key() == account)

        def closed(saved: bool) -> None:
            if not valid():
                return
            self._marketing_workers.pop("pass", None)
            self._marketing_tokens.pop("pass", None)
            widgets["button"].configure(state="normal")
            self._marketing_status["pass"].set("次卡已保存，后台数据已核对" if saved else "次卡编辑已关闭")
            if saved:
                self._query_marketing("pass", 1, navigation=True)

        try:
            editor = PassEditorWindow(self, client, state["query"], action, valid, closed)
            self._marketing_workers["pass"] = editor
            self._marketing_status["pass"].set("正在读取次卡编辑资料…")
            editor.load()
        except Exception:
            self._marketing_tokens.pop("pass", None)
            worker = self._marketing_workers.pop("pass", None)
            if worker:
                worker.cancel()
            widgets["button"].configure(state="normal")
            self._marketing_status["pass"].set("次卡编辑窗口未能打开，请重新查询后重试")

    def _confirm_delete_marketing(self, kind: str, state: dict, action: MarketingAction) -> None:
        from tkinter import messagebox
        from marketing_native import NativeError, NativeMarketingService
        if action in state.get('delete_uncertain', set()):
            self._marketing_status[kind].set('删除结果不确定，请先重新查询后台核对，不可重复提交')
            return
        account_before_confirm = self._account_key()
        warning = '确认删除该权益卡？' if kind == 'privilege' else '确认删除该分类？'
        if not messagebox.askyesno('确认删除', warning,
                                   parent=self.winfo_toplevel(), icon='warning'):
            return
        if (not self._logged_in or self._global_stopped or self._account_key() != account_before_confirm
                or self._marketing_states.get(kind) is not state):
            return
        client, account = self.app.get_client(), self._account_key()
        result = state.get('result')
        if result is None:
            return
        service = NativeMarketingService(client, kind, state['query'], action,
                                         result.page, result.page_size)
        token = object()
        self._marketing_workers[kind] = service
        self._marketing_tokens[kind] = token
        self._marketing_widgets[kind]['button'].configure(state='disabled')
        self._marketing_status[kind].set(f'正在重新核对{PAGES[kind][0]}并删除…')

        def valid() -> bool:
            return (self._marketing_tokens.get(kind) is token and self._logged_in
                    and not self._global_stopped and self._account_key() == account)

        def finish(text: str, changed: bool) -> None:
            if not valid():
                return
            self._marketing_workers.pop(kind, None)
            self._marketing_tokens.pop(kind, None)
            self._marketing_widgets[kind]['button'].configure(state='normal')
            self._marketing_status[kind].set(text)
            if changed:
                self._query_marketing(kind, result.page, navigation=True)

        def work(notify):
            snapshot = service.load_edit()
            return service.delete_edit(snapshot, notify)

        def done(_value):
            finish(f'100% · {PAGES[kind][0]}已由后台确认删除', True)

        def failed(exc: Exception) -> None:
            if not valid():
                return
            text = str(exc) if isinstance(exc, NativeError) else '删除未完成，请重新查询核对；不要重复提交'
            if service.uncertain or service.committed:
                state.setdefault('delete_uncertain', set()).add(action)
            finish(text, False)
            messagebox.showerror('服务器返回', text, parent=self.winfo_toplevel())

        self.app.async_runner.submit_progress(work, done, failed,
            lambda text: self._marketing_status[kind].set(text) if valid() else None)

    def _precheck_marketing_activity(self, kind: str, state: dict, action: MarketingAction) -> None:
        """Validate an activity in the background without opening a browser window."""
        from marketing_native import NativeError, NativeMarketingService
        from tkinter import messagebox
        client, account = self.app.get_client(), self._account_key()
        result, token = state['result'], object()
        service = NativeMarketingService(client, kind, state['query'], action, result.page, result.page_size)
        self._marketing_workers[kind] = service
        self._marketing_tokens[kind] = token
        self._marketing_widgets[kind]['button'].configure(state='disabled')
        self._marketing_status[kind].set('正在判断后台服务是否开启')
        def valid() -> bool:
            return (self._marketing_tokens.get(kind) is token and self._logged_in
                    and not self._global_stopped and self._account_key() == account)
        def finish(text: str) -> None:
            self._marketing_workers.pop(kind, None)
            self._marketing_tokens.pop(kind, None)
            self._marketing_widgets[kind]['button'].configure(state='normal')
            self._marketing_status[kind].set(text)
        def failed(exc: Exception) -> None:
            if not valid():
                return
            text = str(exc) if isinstance(exc, NativeError) else '活动链接校验失败，请稍后重试'
            finish(text)
            messagebox.showerror('服务器返回', text, parent=self.winfo_toplevel())
        def checked(_activity: dict) -> None:
            if valid():
                finish('\u540e\u53f0\u670d\u52a1\u5df2\u5f00\u542f\uff1b\u4e3a\u907f\u514d\u7f51\u9875\u5f39\u7a97\u62a2\u5360\u524d\u53f0\uff0c\u672a\u81ea\u52a8\u6253\u5f00\u6d3b\u52a8\u9875\u9762')
        self.app.async_runner.submit(service.activity, checked, failed)

    def _open_native_marketing(self, kind: str, state: dict, action: MarketingAction) -> None:
        from marketing_native_ui import NativeMarketingWindow
        client, account = self.app.get_client(), self._account_key()
        token = object()
        self._marketing_tokens[kind] = token
        widgets = self._marketing_widgets[kind]
        widgets["button"].configure(state="disabled")
        result = state["result"]
        def valid() -> bool:
            return (self._marketing_tokens.get(kind) is token and self._logged_in
                    and not self._global_stopped and self._account_key() == account)
        def closed(changed: bool) -> None:
            if not valid():
                return
            self._marketing_workers.pop(kind, None)
            self._marketing_tokens.pop(kind, None)
            widgets["button"].configure(state="normal")
            if changed:
                self._query_marketing(kind, result.page, navigation=True)
        try:
            editor = NativeMarketingWindow(self, client, kind, state["query"],
                action, result.page, result.page_size, valid, closed)
            self._marketing_workers[kind] = editor
            editor.load()
        except Exception:
            self._marketing_tokens.pop(kind, None)
            worker = self._marketing_workers.pop(kind, None)
            if worker:
                worker.cancel()
            widgets["button"].configure(state="normal")
            self._marketing_status[kind].set("\u539f\u751f\u64cd\u4f5c\u7a97\u53e3\u672a\u80fd\u6253\u5f00\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u91cd\u8bd5")

    def _turn_marketing(self, delta: int) -> None:
        result = self._marketing_states["coupon"].get("result")
        if result and 1 <= result.page + delta <= max(1, math.ceil(result.total / result.page_size)):
            self._query_marketing("coupon", result.page + delta, navigation=True)

    def _cancel_marketing_render(self, kind: str) -> None:
        job = self._marketing_jobs.pop(kind, None)
        if job is not None:
            self.after_cancel(job)

    def _stop_marketing_pages(self) -> None:
        """Invalidate queued callbacks immediately, without waiting for network I/O."""
        self._marketing_tokens.clear()
        for worker in tuple(getattr(self, "_marketing_workers", {}).values()):
            worker.cancel()
        self._marketing_workers.clear()
        self._marketing_tokens.clear()
        for kind, widgets in getattr(self, "_marketing_widgets", {}).items():
            self._cancel_marketing_render(kind)
            widgets["render_token"] = None
            widgets["button"].configure(state="normal")
            if "create" in widgets:
                widgets["create"].configure(state="normal" if widgets.get("create_visible") and not getattr(widgets["create"], "_marketing_hidden", False) else "disabled")
            for key in ("previous", "next"):
                if key in widgets:
                    widgets[key].configure(state="disabled")
            self._marketing_status[kind].set("后台操作已停止")

    def _clear_marketing_data(self) -> None:
        """Forget account-local results and options on logout or account switch."""
        self._stop_marketing_pages()
        for kind, widgets in self._marketing_widgets.items():
            self._marketing_states[kind] = {}
            self._sync_marketing_create(kind, "")
            tree = widgets["tree"]
            tree.delete(*tree.get_children())
            tree.configure(columns=())
            tree.show_empty("")
            for var in widgets["filters"].values():
                var.set("")
            if "store" in widgets["combos"]:
                self._marketing_choices(kind, "store", [("全部门店" if kind == "coupon" else "当前门店", "")])
            if kind == "coupon":
                self._marketing_choices(kind, "coupon_type", [("全部类型", "")])
            self._marketing_status[kind].set("尚未查询")
