"""Compact grouped report navigation, frozen server paging and safe async UI updates."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
import math
import time
import tkinter as tk
from tkinter import ttk

from report_table_ui import EMPTY_REPORT_TEXT, ReportTable
from reports import (CHANGE_TYPES, FLOW_TYPES, SPECS, TICKET_TYPES, ReportError,
                     ReportPage, ReportQuery, ReportReader, ReportRow)


class ReportsPanelMixin:
    """Reuse the application's Session, async runner, cancellation and child placement."""

    def _build_reports_panel(self) -> None:
        self._report_widgets: dict[str, dict] = {}
        self._report_tokens: dict[tuple[str, str], object] = {}
        self._report_states: dict[str, dict] = {}
        self._report_jobs: dict[str, str] = {}
        self._report_windows: list[tk.Toplevel] = []
        self._account_details_collapsed = False
        self._report_auto_collapsed = False
        panel = ttk.Frame(self.catalog_pane, padding=(6, 5))
        self.catalog_pane.add(panel, text="经营查询")
        self.reports_panel = panel
        panel.rowconfigure(0, weight=1)
        panel.columnconfigure(1, weight=1)
        self.report_nav = ttk.Treeview(panel, show="tree", selectmode="browse", height=13)
        self.report_nav.column("#0", width=150, minwidth=120, stretch=False)
        self.report_nav.grid(row=0, column=0, sticky="ns", padx=(0, 8))
        content = ttk.Frame(panel)
        content.grid(row=0, column=1, sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        # Taste management belongs inside the product workspace, not as a detached
        # top-level report tab. This also gives it the same responsive content area.
        taste_panel = ttk.Frame(self.product_tabs, padding=(6, 5))
        taste_panel.columnconfigure(0, weight=1)
        taste_panel.rowconfigure(0, weight=1)
        self.product_tabs.add(taste_panel, text="\u53e3\u5473\u7ba1\u7406")
        self.taste_panel = taste_panel
        self.product_tabs.bind("<<NotebookTabChanged>>", self._report_tab_changed, add="+")
        for kind, spec in SPECS.items():
            if kind == "tastes":
                self._build_report_page(taste_panel, kind)
                continue
            group = "group_" + spec.group
            if not self.report_nav.exists(group):
                self.report_nav.insert("", "end", iid=group, text=spec.group, open=True)
            self.report_nav.insert(group, "end", iid=kind, text=spec.title)
            self._build_report_page(content, kind)
        self.report_nav.bind("<<TreeviewSelect>>", self._select_report_page)
        self.catalog_pane.bind("<<NotebookTabChanged>>", self._report_tab_changed, add="+")
        self.report_nav.selection_set("business")
        self._report_widgets["business"]["panel"].tkraise()

    def _set_account_details_collapsed(self, collapsed: bool) -> None:
        """Keep the account frame packed so the existing config-link ordering is valid."""
        self._account_details_collapsed = collapsed
        self.account_details.grid_propagate(not collapsed)
        if collapsed:
            self.account_details.configure(height=1)
        self.account_toggle_btn.configure(text="展开资料" if collapsed else "收起资料")
        self.view_frame.pack_configure(pady=4 if collapsed else 10)

    def _toggle_account_details(self) -> None:
        self._report_auto_collapsed = False
        self._set_account_details_collapsed(not self._account_details_collapsed)

    def _report_tab_changed(self, _event: object = None) -> None:
        # A queued notebook event may outlive child widgets during shutdown.
        if not self.account_details.winfo_exists():
            return
        # Reuse the reversible compact account header for both space-heavy pages.
        selected = self.catalog_pane.select()
        taste_selected = (selected == str(self.product_panel)
                          and self.product_tabs.select() == str(self.taste_panel))
        needs_space = (selected in {str(self.reports_panel), str(self.miniapp_panel),
                                    str(self.marketing_pane.master)} or taste_selected)
        if needs_space and not self._account_details_collapsed:
            self._set_account_details_collapsed(True)
            self._report_auto_collapsed = True
        elif not needs_space and self._report_auto_collapsed:
            self._set_account_details_collapsed(False)
            self._report_auto_collapsed = False

    def _build_report_page(self, parent: ttk.Frame, kind: str) -> None:
        spec = SPECS[kind]
        panel = ttk.Frame(parent)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(3, weight=1)
        filters = ttk.LabelFrame(panel, text=spec.group + " · " + spec.title, padding=(8, 5))
        filters.grid(row=0, column=0, sticky="ew")
        filters.columnconfigure(0, weight=1)
        widgets: dict = {"panel": panel, "filters": {}, "combos": {}, "options": {}, "row_map": {}, "candidates": {}}
        self._report_widgets[kind] = widgets
        self._report_states[kind] = {}
        if spec.dates:
            datebar = ttk.Frame(filters)
            datebar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
            now = datetime.now()
            for label, key, value in (("开始", "begin", now.strftime("%Y-%m-%d 00:00:00")),
                                      ("结束", "end", now.strftime("%Y-%m-%d 23:59:59"))):
                ttk.Label(datebar, text=label).pack(side="left")
                var = tk.StringVar(master=self, value=value)
                widgets["filters"][key] = var
                ttk.Entry(datebar, textvariable=var, width=21).pack(side="left", padx=(4, 8))
            quick = ttk.Combobox(datebar, state="readonly", width=8, values=("今天", "昨天", "近7天", "本月", "上月"))
            quick.set("今天")
            quick.pack(side="left")
            quick.bind("<<ComboboxSelected>>", lambda _e, k=kind, cb=quick: self._report_date_range(k, cb.get()))
            widgets["quick"] = quick
        searchbar = ttk.Frame(filters)
        searchbar.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        searchbar.columnconfigure(1, weight=1)
        keyword = tk.StringVar(master=self, value="")
        widgets["filters"]["keyword"] = keyword
        if spec.keyword:
            label = "单号" if kind in {"tickets", "flows"} else "商品"
            ttk.Label(searchbar, text=label).grid(row=0, column=0, sticky="w")
            entry = ttk.Entry(searchbar, textvariable=keyword)
            entry.grid(row=0, column=1, sticky="ew", padx=(6, 8))
            entry.bind("<Return>", lambda _e, k=kind: self._start_report_query(k))
        button = ttk.Button(searchbar, text="查询" if kind != "tastes" else "获取口味", style="Primary.TButton", command=lambda k=kind: self._start_report_query(k))
        button.grid(row=0, column=2)
        widgets["query_button"] = button
        advanced = ttk.Frame(filters)
        advanced.grid(row=2, column=0, sticky="ew")
        if kind == "stock_changes":
            ttk.Button(searchbar, text="查找商品", command=lambda: self._report_find_product()).grid(row=0, column=2)
            button.grid(row=0, column=3, padx=(6, 0))
            candidates = ttk.Combobox(advanced, state="readonly", width=46)
            candidates.pack(side="left", fill="x", expand=True, padx=(0, 8))
            widgets["product_combo"] = candidates
            keyword.trace_add("write", lambda *_: self._invalidate_report_product())
            self._report_add_combo(kind, advanced, "kind_value", "变动", CHANGE_TYPES, 12)
        elif kind == "tickets":
            self._report_add_combo(kind, advanced, "kind_value", "类型", TICKET_TYPES, 10)
        elif kind in {"flows", "flow_history"}:
            self._report_add_combo(kind, advanced, "kind_value", "类型", FLOW_TYPES, 10)
            self._report_add_combo(kind, advanced, "state", "状态", (("全部状态", ""), ("有效单据", "200"), ("已出入库", "201")), 10)
            widgets["combos"]["kind_value"].bind("<<ComboboxSelected>>", lambda _e, k=kind: self._report_flow_states(k))
            ttk.Label(advanced, text="按创建时间查询", foreground="#68788a").pack(side="left", padx=6)
        elif kind == "stock":
            self._report_add_combo(kind, advanced, "enable", "状态", (("启用商品", "1"), ("停用商品", "0")), 10)
        options_for = {"product_sales": ("category", "supplier"), "sales_lines": ("category", "guider"),
                       "tickets": ("cashier", "guider"), "stock": ("category",),
                       "flows": ("supplier", "cashier"), "flow_history": ("supplier",)}.get(kind, ())
        if options_for:
            optionbar = ttk.Frame(filters)
            optionbar.grid(row=3, column=0, sticky="ew", pady=(4, 0))
            for key in options_for:
                self._report_add_combo(kind, optionbar, key, {"category": "分类", "supplier": "供货商", "cashier": "收银员", "guider": "导购员"}[key], (("全部", ""),), 16)
            widgets["options_button"] = ttk.Button(optionbar, text="加载筛选项", command=lambda k=kind: self._report_load_options(k))
            widgets["options_button"].pack(side="left", padx=6)
        if kind == "stock":
            localbar = ttk.Frame(filters)
            localbar.grid(row=4, column=0, sticky="ew", pady=(5, 0))
            ttk.Button(localbar, text="获取全部 / 建立拼音索引", command=lambda: self._start_report_query("stock", full=True)).pack(side="left")
            local = tk.StringVar(master=self, value="")
            widgets["local_search"] = local
            ttk.Label(localbar, text="本地搜索").pack(side="left", padx=(10, 4))
            entry = ttk.Entry(localbar, textvariable=local, width=24)
            entry.pack(side="left", fill="x", expand=True)
            local.trace_add("write", lambda *_: self._filter_report_stock())
            entry.bind("<Return>", lambda _e: self._filter_report_stock())
        hint = ("先用名称/条码查找并选中商品；查询不会修改库存。" if kind == "stock_changes" else
                "上方查询按名称/条码请求后台；本地搜索仅筛已获取数据。建立全量索引后支持完整拼音首字母搜索。" if kind == "stock" else
                "单据行右键或双击查看商品及附加明细；修改筛选后点击查询生效。" if kind == "tickets" else
                "口味行右键或双击读取明细。" if kind == "tastes" else
                "修改筛选后点击查询；翻页保持上次查询条件。日期格式 YYYY-MM-DD HH:MM:SS。" if spec.dates else "点击查询获取后台数据。")
        hint_label = ttk.Label(panel, text=hint, foreground="#68788a", wraplength=600)
        hint_label.grid(row=1, column=0, sticky="ew", pady=(3, 2))
        panel.bind("<Configure>", lambda e, label=hint_label: label.configure(wraplength=max(300, e.width - 12)))
        summary = tk.StringVar(master=self, value="")
        widgets["summary"] = summary
        ttk.Label(panel, textvariable=summary, foreground="#365574", wraplength=600).grid(row=2, column=0, sticky="ew", pady=(0, 3))
        tablebox = ttk.Frame(panel)
        tablebox.grid(row=3, column=0, sticky="nsew")
        tablebox.rowconfigure(0, weight=1)
        tablebox.columnconfigure(0, weight=1)
        tree = ReportTable(tablebox)
        widgets["tree"] = tree
        ybar = ttk.Scrollbar(tablebox, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(tablebox, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        tree.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        xbar.grid(row=1, column=0, sticky="ew")
        footer = ttk.Frame(panel)
        footer.grid(row=4, column=0, sticky="ew", pady=(4, 0))
        footer.columnconfigure(0, weight=1)
        status = tk.StringVar(master=self, value="尚未查询")
        widgets["status"] = status
        ttk.Label(footer, textvariable=status, foreground="#536477").grid(row=0, column=0, sticky="w")
        if spec.summary:
            previous = ttk.Button(footer, text="上一页", width=7, command=lambda k=kind: self._report_turn(k, -1))
            next_button = ttk.Button(footer, text="下一页", width=7, command=lambda k=kind: self._report_turn(k, 1))
            previous.grid(row=0, column=1, padx=2)
            next_button.grid(row=0, column=2, padx=2)
            page_size = ttk.Combobox(footer, state="readonly", width=5, values=(20, 50, 100))
            page_size.set("50")
            page_size.grid(row=0, column=3, padx=(7, 3))
            ttk.Label(footer, text="条/页（下次查询）").grid(row=0, column=4)
            widgets.update(previous=previous, next=next_button, page_size=page_size)
        menu = tk.Menu(tree, tearoff=False)
        menu.add_command(label="查看明细", command=lambda k=kind: self._report_detail(k))
        widgets["menu"] = menu
        tree.bind("<Button-3>", lambda e, k=kind: self._report_menu(e, k))
        tree.bind("<Double-1>", lambda e, k=kind: self._report_open_row(e, k))

    def _select_report_page(self, _event: object = None) -> None:
        selected = self.report_nav.selection()
        if selected and selected[0] in self._report_widgets:
            self._report_widgets[selected[0]]["panel"].tkraise()

    def _report_add_combo(self, kind: str, parent: ttk.Frame, key: str, label: str,
                          choices: tuple | list, width: int) -> None:
        widgets = self._report_widgets[kind]
        ttk.Label(parent, text=label).pack(side="left", padx=(0, 4))
        combo = ttk.Combobox(parent, state="readonly", width=width)
        combo.pack(side="left", padx=(0, 10))
        widgets["combos"][key] = combo
        self._report_set_choices(kind, key, choices)

    def _report_set_choices(self, kind: str, key: str, choices: tuple | list) -> None:
        widgets = self._report_widgets[kind]
        widgets["options"][key] = list(choices)
        combo = widgets["combos"][key]
        # Selection is resolved by index, so identical labels never select the wrong ID.
        combo.configure(values=[str(label) for label, _ in choices])
        if choices:
            combo.current(0)
        else:
            combo.set("")

    def _report_combo_value(self, kind: str, key: str, default: str = "") -> str:
        widgets = self._report_widgets[kind]
        combo = widgets["combos"].get(key)
        choices = widgets["options"].get(key, [])
        index = combo.current() if combo is not None else -1
        return str(choices[index][1]) if 0 <= index < len(choices) else default

    def _report_flow_states(self, kind: str) -> None:
        choices = [("全部状态", ""), ("有效单据", "200"), ("已出入库", "201")]
        if self._report_combo_value(kind, "kind_value") == "12":
            choices += [("待确认进货", "0"), ("已完成进货", "1"), ("已拒绝进货", "2")]
        self._report_set_choices(kind, "state", choices)

    def _report_date_range(self, kind: str, choice: str) -> None:
        today = datetime.now().date()
        begin = end = today
        if choice == "昨天":
            begin = end = today - timedelta(days=1)
        elif choice == "近7天":
            begin = today - timedelta(days=6)
        elif choice == "本月":
            begin = today.replace(day=1)
        elif choice == "上月":
            end = today.replace(day=1) - timedelta(days=1)
            begin = end.replace(day=1)
        filters = self._report_widgets[kind]["filters"]
        filters["begin"].set(begin.strftime("%Y-%m-%d 00:00:00"))
        filters["end"].set(end.strftime("%Y-%m-%d 23:59:59"))

    def _read_report_form(self, kind: str) -> ReportQuery:
        widgets = self._report_widgets[kind]
        values = {k: v.get().strip() for k, v in widgets["filters"].items()}
        values.update({k: self._report_combo_value(kind, k) for k in widgets["combos"]})
        if kind == "stock_changes":
            values["barcode"] = widgets["candidates"].get(widgets["product_combo"].get(), "")
        return ReportQuery(**values)

    def _report_valid(self, kind: str, purpose: str, token: object, account: str) -> bool:
        return bool(self._logged_in and self._account_key() == account and
                    self._report_tokens.get((kind, purpose)) is token)

    def _report_ready(self) -> bool:
        if not self._logged_in:
            self._set_status("请先登录", error=True)
            return False
        return True

    def _start_report_query(self, kind: str, full: bool = False) -> None:
        if not self._report_ready() or (kind, "query") in self._report_tokens:
            return
        widgets = self._report_widgets[kind]
        query = self._read_report_form(kind)
        if full:
            query = replace(query, keyword="")
        size = int(widgets.get("page_size").get()) if widgets.get("page_size") is not None else 50
        reader = ReportReader(self.app.get_client())
        page = 1
        if kind == "stock_changes" and not query.barcode:
            widgets["status"].set("请先查找并选择一个商品")
            return
        self._cancel_report_render(kind)
        self._report_tokens.pop((kind, "detail"), None)
        token = object()
        self._report_tokens[(kind, "query")] = token
        account = self._account_key()
        widgets["query_button"].configure(state="disabled")
        widgets["status"].set("正在建立全量库存索引…" if full else "正在查询…")
        def work(progress):
            return reader.stock_all(query, progress) if full else reader.query(kind, query, page, size, progress)
        self.app.async_runner.submit_progress(
            work,
            lambda result: self._report_loaded(kind, token, account, reader, query, result),
            lambda exc: self._report_failed(kind, "query", token, account, exc),
            lambda text: self._report_progress(kind, "query", token, account, text))

    def _report_loaded(self, kind: str, token: object, account: str, reader: ReportReader,
                       query: ReportQuery, result: ReportPage) -> None:
        if not self._report_valid(kind, "query", token, account):
            return
        self._report_tokens.pop((kind, "query"), None)
        widgets = self._report_widgets[kind]
        widgets["query_button"].configure(state="normal")
        self._report_states[kind] = {"reader": reader, "query": query, "result": result}
        widgets["summary"].set(result.summary)
        if kind == "stock":
            self._filter_report_stock()
        else:
            self._render_report_rows(kind, result.rows)

    def _report_progress(self, kind: str, purpose: str, token: object, account: str, text: str) -> None:
        if self._report_valid(kind, purpose, token, account):
            self._report_widgets[kind]["status"].set(text)

    def _report_failed(self, kind: str, purpose: str, token: object, account: str, exc: Exception) -> None:
        if not self._report_valid(kind, purpose, token, account):
            return
        self._report_tokens.pop((kind, purpose), None)
        widgets = self._report_widgets[kind]
        if purpose == "query":
            widgets["query_button"].configure(state="normal")
        if purpose == "options" and widgets.get("options_button"):
            widgets["options_button"].configure(state="normal")
        # Never echo requests exceptions, URLs, response bodies or account values.
        text = str(exc) if isinstance(exc, ReportError) else "查询失败：网络超时、连接异常或登录失效，请重试或重新登录"
        widgets["status"].set(text)
        self._set_status(text, error=True)

    def _report_turn(self, kind: str, delta: int) -> None:
        state = self._report_states[kind]
        result = state.get("result")
        if result is None or result.complete:
            return
        target = result.page + delta
        if 1 <= target <= max(1, math.ceil(result.total / result.page_size)):
            # Page 1 here is navigation too, not a new read of the form.
            self._start_report_page(kind, target)

    def _start_report_page(self, kind: str, page: int) -> None:
        if not self._report_ready() or (kind, "query") in self._report_tokens:
            return
        state = self._report_states[kind]
        result = state["result"]
        reader, query = ReportReader(self.app.get_client()), state["query"]
        token = object()
        self._report_tokens[(kind, "query")] = token
        account = self._account_key()
        self._report_widgets[kind]["query_button"].configure(state="disabled")
        self.app.async_runner.submit_progress(
            lambda progress: reader.query(kind, query, page, result.page_size, progress),
            lambda r: self._report_loaded(kind, token, account, reader, query, r),
            lambda exc: self._report_failed(kind, "query", token, account, exc),
            lambda text: self._report_progress(kind, "query", token, account, text))

    def _cancel_report_render(self, kind: str) -> None:
        job = self._report_jobs.pop(kind, None)
        if job is not None:
            self.after_cancel(job)

    def _render_report_rows(self, kind: str, rows: list[ReportRow]) -> None:
        self._cancel_report_render(kind)
        widgets = self._report_widgets[kind]
        result = self._report_states[kind].get("result")
        if result is None:
            return
        render_token = object()
        widgets["render_token"] = render_token
        tree = widgets["tree"]
        tree.delete(*tree.get_children())
        widgets["row_map"] = {}
        keys = tuple("c%d" % i for i in range(len(result.columns)))
        tree.configure(columns=keys)
        for index, (key, label) in enumerate(zip(keys, result.columns)):
            options = result.column_options[index] if index < len(result.column_options) else {}
            tree.heading(key, text=options.get("title", label))
            tree.column(key, width=options.get("width", 145 if "\u540d\u79f0" in label or "\u65f6\u95f4" in label else 110),
                        minwidth=50, anchor=options.get("anchor", "w"))
        tree.prepare_columns()
        tree.show_empty(EMPTY_REPORT_TEXT if not rows else "")
        tree.yview_moveto(0)
        account = self._account_key()
        state = self._report_states[kind]
        def insert_batch(start: int = 0) -> None:
            self._report_jobs.pop(kind, None)
            if (not self._logged_in or self._account_key() != account
                    or self._report_states[kind] is not state or widgets.get("render_token") is not render_token):
                return
            deadline = time.perf_counter() + .006
            index = start
            while index < len(rows):
                iid = str(index)
                tree.insert("", "end", iid=iid,
                            values=rows[index].display_values or rows[index].values,
                            cell_options=rows[index].cell_options)
                widgets["row_map"][iid] = rows[index]
                index += 1
                if index - start >= 30 or time.perf_counter() >= deadline:
                    break
            if index < len(rows):
                self._report_jobs[kind] = self.after(1, lambda: insert_batch(index))
            elif kind == "business":
                widgets["status"].set("已获取 %d 项营业指标" % len(rows))
            elif result.complete:
                widgets["status"].set("已完整获取 %d 条 · 当前匹配 %d 条" % (result.total, len(rows)))
            else:
                widgets["status"].set("后台共 %d 条 · 本页 %d 条 · %d / %d 页" %
                                      (result.total, len(rows), result.page, max(1, math.ceil(result.total / result.page_size))))
            if not rows:
                widgets["status"].set(EMPTY_REPORT_TEXT)
        insert_batch()

    def _filter_report_stock(self) -> None:
        state = self._report_states.get("stock", {})
        result = state.get("result")
        if result is None:
            return
        keyword = self._report_widgets["stock"]["local_search"].get().strip().casefold()
        rows = [r for r in result.rows if not keyword or keyword in " ".join(r.search.values()).casefold()]
        self._render_report_rows("stock", rows)
        if rows and not result.complete and keyword:
            self._report_widgets["stock"]["status"].set("仅筛选本页：%d 条；全量拼音搜索请先建立索引" % len(rows))

    def _report_load_options(self, kind: str) -> None:
        if not self._report_ready() or (kind, "options") in self._report_tokens:
            return
        token = object()
        account = self._account_key()
        self._report_tokens[(kind, "options")] = token
        self._report_widgets[kind]["options_button"].configure(state="disabled")
        self._report_widgets[kind]["status"].set("正在加载筛选项…")
        def done(options):
            if not self._report_valid(kind, "options", token, account):
                return
            self._report_tokens.pop((kind, "options"), None)
            for key, choices in options.items():
                self._report_set_choices(kind, key, [("全部", "")] + choices)
            self._report_widgets[kind]["options_button"].configure(state="normal")
            self._report_widgets[kind]["status"].set("筛选项已更新，选择后点击查询")
        reader = ReportReader(self.app.get_client())
        self.app.async_runner.submit(lambda: reader.options(kind), done,
            lambda exc: self._report_failed(kind, "options", token, account, exc))

    def _invalidate_report_product(self) -> None:
        widgets = self._report_widgets["stock_changes"]
        self._report_tokens.pop(("stock_changes", "products"), None)
        widgets["candidates"] = {}
        widgets["product_combo"].configure(values=())
        widgets["product_combo"].set("")

    def _report_find_product(self) -> None:
        kind = "stock_changes"
        if not self._report_ready() or (kind, "products") in self._report_tokens:
            return
        widgets = self._report_widgets[kind]
        keyword = widgets["filters"]["keyword"].get().strip()
        token = object()
        account = self._account_key()
        self._report_tokens[(kind, "products")] = token
        widgets["status"].set("正在查找商品…")
        def done(options):
            if not self._report_valid(kind, "products", token, account):
                return
            self._report_tokens.pop((kind, "products"), None)
            choices = {"%s [%s]" % (name, barcode): barcode for name, barcode in options}
            widgets["candidates"] = choices
            widgets["product_combo"].configure(values=list(choices))
            if choices:
                widgets["product_combo"].current(0)
            widgets["status"].set("找到 %d 个商品，请选择后查询" % len(choices))
        reader = ReportReader(self.app.get_client())
        self.app.async_runner.submit(lambda: reader.product_options(keyword), done,
            lambda exc: self._report_failed(kind, "products", token, account, exc))

    def _report_menu(self, event: object, kind: str) -> None:
        widgets = self._report_widgets[kind]
        iid = widgets["tree"].identify_row(event.y)
        if iid:
            widgets["tree"].selection_set(iid)
            try:
                widgets["menu"].tk_popup(event.x_root, event.y_root)
            finally:
                widgets["menu"].grab_release()

    def _report_open_row(self, event: object, kind: str) -> None:
        tree = self._report_widgets[kind]["tree"]
        iid = tree.identify_row(event.y)
        if iid:
            tree.selection_set(iid)
            self._report_detail(kind)

    def _report_detail(self, kind: str) -> None:
        if not self._report_ready():
            return
        widgets = self._report_widgets[kind]
        selected = widgets["tree"].selection()
        row = widgets["row_map"].get(selected[0]) if selected else None
        if row is None:
            return
        if kind != "tastes":
            self._show_report_detail(kind, row.sections)
            return
        if (kind, "detail") in self._report_tokens:
            return
        token, account = object(), self._account_key()
        self._report_tokens[(kind, "detail")] = token
        reader = ReportReader(self.app.get_client())
        def done(sections):
            if self._report_valid(kind, "detail", token, account):
                self._report_tokens.pop((kind, "detail"), None)
                self._show_report_detail(kind, sections)
        self.app.async_runner.submit(lambda: reader.taste_detail(row), done,
            lambda exc: self._report_failed(kind, "detail", token, account, exc))

    def _show_report_detail(self, kind: str, sections: list[dict]) -> None:
        window = self._open_detail_sections(SPECS[kind].title + "明细", {"sections": sections})
        self._report_windows = [w for w in self._report_windows if w.winfo_exists()]
        self._report_windows.append(window)

    def _stop_reports_work(self) -> None:
        self._report_tokens.clear()
        for kind, widgets in self._report_widgets.items():
            self._cancel_report_render(kind)
            widgets["query_button"].configure(state="normal")
            if "options_button" in widgets:
                widgets["options_button"].configure(state="normal")
            widgets["status"].set("当前任务已停止，可重新查询")

    def _clear_reports_data(self) -> None:
        self._stop_reports_work()
        for window in self._report_windows:
            if window.winfo_exists():
                window.destroy()
        self._report_windows.clear()
        for kind, widgets in self._report_widgets.items():
            self._report_states[kind] = {}
            widgets["tree"].delete(*widgets["tree"].get_children())
            widgets["tree"].configure(columns=())
            widgets["tree"].show_empty("")
            widgets["render_token"] = None
            widgets["row_map"] = {}
            widgets["summary"].set("")
            widgets["status"].set("尚未查询")
            widgets["filters"]["keyword"].set("")
            for key in ("category", "cashier", "guider", "supplier"):
                if key in widgets["combos"]:
                    self._report_set_choices(kind, key, (("全部", ""),))
            if "local_search" in widgets:
                widgets["local_search"].set("")
        self._invalidate_report_product()
