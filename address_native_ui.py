"""Inline address controls; all official requests run through the existing worker queue."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox
from typing import Any

from address_native import NativeAddress
from binding_native_ui import NativeBindingForm


class NativeAddressForm(NativeBindingForm):
    """Reuse cancellation, account guards and asynchronous delivery, not WebView."""

    def __init__(self, host: Any, client: Any) -> None:
        self.host, self.client, self.account = host, client, host._account_key()
        host._binding_form = self
        self.flow = NativeAddress(client)
        self.closed = self.busy = False
        self.token = None
        self.parent = getattr(host, "profile_body", host.profile_frame)
        self.hidden = list(self.parent.grid_slaves())
        for child in self.hidden:
            child.grid_remove()
        self.frame = ttk.Frame(self.parent)
        self.frame.grid(row=0, column=0, columnspan=3, sticky="nsew")
        self.frame.columnconfigure(1, weight=1)
        self.variables = {key: tk.StringVar(master=self.frame) for key in ("province", "city", "detail")}
        self.status = tk.StringVar(master=self.frame, value="正在读取后台门店地址…")
        self.coords = (None, None)
        self.selected = None
        self.rows = []
        self.regions = {}
        self.inputs = []
        ttk.Label(self.frame, text="编辑门店地址").grid(row=0, column=0, sticky="w")
        ttk.Button(self.frame, text="取消", command=self.cancel).grid(row=0, column=1, sticky="e")
        for row, (key, label) in enumerate((("province", "省份"), ("city", "城市/直辖市区"), ("detail", "详细地址")), 1):
            ttk.Label(self.frame, text=label).grid(row=row, column=0, sticky="e", pady=3)
            if key in {"province", "city"}:
                entry = ttk.Combobox(self.frame, textvariable=self.variables[key], width=12, state="readonly")
                if key == "province":
                    entry.bind("<<ComboboxSelected>>", self._province_changed)
            else:
                entry = ttk.Entry(self.frame, textvariable=self.variables[key], width=12)
            entry.grid(row=row, column=1, sticky="ew", pady=3)
            self.inputs.append(entry)
            self.variables[key].trace_add("write", self._edited)
        self.search_button = ttk.Button(self.frame, text="搜索后台地址", command=self.search)
        self.search_button.grid(row=4, column=1, sticky="e")
        self.tree = ttk.Treeview(self.frame, columns=("address",), show="headings", height=3, selectmode="browse")
        self.tree.heading("address", text="后台地址候选（双击选择）")
        self.tree.column("address", width=180, minwidth=60)
        self.tree.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.tree.bind("<<TreeviewSelect>>", self.choose)
        self.tree.bind("<Double-1>", self.choose)
        self.candidates_expanded = False
        self.candidates_toggle = ttk.Button(self.frame, text="展开候选", command=self.toggle_candidates)
        self.candidates_toggle.grid(row=6, column=1, sticky="e", pady=(2, 0))
        label = ttk.Label(self.frame, textvariable=self.status, wraplength=300, foreground="#c62828")
        label.grid(row=7, column=0, columnspan=2, sticky="ew", pady=4)
        self.frame.bind("<Configure>", lambda event: label.configure(wraplength=max(100, event.width - 10)))
        self.next = ttk.Button(self.frame, text="保存到后台", style="Primary.TButton", command=self.save)
        self.next.grid(row=8, column=1, sticky="e", pady=3)
        self.submit(self.flow.load, self._loaded)

    def toggle_candidates(self) -> None:
        """Expand the address results list without resizing the main window."""
        self.candidates_expanded = not self.candidates_expanded
        self.tree.configure(height=8 if self.candidates_expanded else 3)
        self.candidates_toggle.configure(text="收起候选" if self.candidates_expanded else "展开候选")

    def _edited(self, *_args: Any) -> None:
        self.selected = None
        self.coords = (None, None)

    def _loaded(self, result: dict) -> None:
        self.regions = result.get("regions", {})
        self.inputs[0].configure(values=tuple(self.regions))
        self.inputs[1].configure(values=tuple(self.regions.get(result["province"], [])))
        for key in self.variables:
            self.variables[key].set(result[key])
        self.coords = (result["latitude"], result["longitude"])
        self.selected = tuple(var.get() for var in self.variables.values())
        self.status.set("修改地址后请重新搜索、选择后台定位；不会自动沿用旧坐标")

    def _province_changed(self, _event: object = None) -> None:
        self.inputs[1].configure(values=tuple(self.regions.get(self.variables["province"].get(), [])))
        self.variables["city"].set("")

    def _sync(self) -> None:
        for entry in self.inputs:
            entry.configure(state="disabled" if self.busy else ("readonly" if isinstance(entry, ttk.Combobox) else "normal"))
        enabled = not self.busy and not self.flow.uncertain and self.flow.ready
        self.next.configure(state="normal" if enabled else "disabled")
        self.search_button.configure(state="normal" if enabled else "disabled")
        self.tree.state(["disabled"] if self.busy else ["!disabled"])

    def search(self) -> None:
        if self.busy:
            return
        province, city, detail = (var.get().strip() for var in self.variables.values())
        self.tree.delete(*self.tree.get_children())
        self.rows = []
        stamp = (province, city, detail)
        self.status.set("正在查询后台地址…")
        def loaded(rows: list[dict]) -> None:
            if tuple(var.get().strip() for var in self.variables.values()) != stamp:
                return
            self.rows = rows
            # Bound paint cost; the official suggestion API returns a short candidate list.
            for index, row in enumerate(rows[:100]):
                self.tree.insert("", "end", iid=str(index), values=(str(row.get("address", "")) + str(row.get("title", "")),))
            self.status.set("请选择后台地址定位" if rows else "未搜索到相关地址")
        self.submit(lambda: self.flow.search(detail, province + city), loaded)

    def choose(self, _event: object = None) -> None:
        if self.busy or not self.tree.selection():
            return
        row = self.rows[int(self.tree.selection()[0])]
        province, city = str(row.get("province") or ""), str(row.get("city") or "")
        first = next((p for p in ("北京", "上海", "天津", "重庆") if province.startswith(p)), "")
        if first:
            province, city = first, str(row.get("district") or "")
        else:
            province = province.removesuffix("省")
            city = city.removesuffix("市")
        detail = str(row.get("address") or "") + str(row.get("title") or "")
        detail = detail.replace(str(row.get("province") or ""), "", 1).replace(str(row.get("city") or ""), "", 1)
        province = next((p for p in self.regions if province.startswith(p)), province)
        city = next((c for c in self.regions.get(province, []) if city.startswith(c)), city)
        self.inputs[1].configure(values=tuple(self.regions.get(province, [])))
        for key, value in (("province", province), ("city", city), ("detail", detail)):
            self.variables[key].set(value)
        self.coords = (row.get("lat"), row.get("lng"))
        self.selected = tuple(var.get() for var in self.variables.values())
        self.status.set("已选择后台地址定位；点击保存才会提交")

    def save(self) -> None:
        if self.busy or self.flow.uncertain or not self.flow.ready:
            return
        province, city, detail = (var.get().strip() for var in self.variables.values())
        overseas = province == "海外"
        if (not detail or province not in self.regions or (not overseas and (city not in self.regions[province] or None in self.coords))):
            self.status.set("请填写省市及详细地址，并选择后台返回的定位")
            return
        model = {"isOverseas": overseas, "country": "海外" if overseas else "中国", "address": detail,
                 "newAddress": province + "省" + city + "市" + detail,
                 "latitude": self.coords[0], "longitude": self.coords[1]}
        if not overseas:
            model.update(province=province, city=province if province in {"北京", "上海", "天津", "重庆"} else city)
            if province in {"北京", "上海", "天津", "重庆"}:
                model["district"] = city
        if not messagebox.askyesno("确认保存", "将修改当前账号的联系地址，是否提交后台？", parent=self.host.winfo_toplevel(), default="no"):
            return
        self.status.set("正在保存门店地址…")
        def saved(result: dict) -> None:
            self.host._refresh_basic_profile(result["info"])
            self.cancel()
        self.submit(lambda: self.flow.save(model), saved)

    def cancel(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.flow.cancel()
        if self.token is not None and self.host._profile_token is self.token:
            self.host._profile_token = None
        self.frame.destroy()
        for child in self.hidden:
            if child.winfo_exists():
                child.grid()
        if getattr(self.host, "_binding_form", None) is self:
            self.host._binding_form = None
