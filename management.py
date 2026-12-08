"""Observed backend read contracts for cashier, table, printer and payment lists."""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
import json
from typing import Callable, Any


@dataclass
class Cell:
    text: str = ""
    header: bool = False
    attrs: dict[str, str | None] = field(default_factory=dict)


@dataclass
class Row:
    attrs: dict[str, str | None]
    cells: list[Cell] = field(default_factory=list)


class TableFragment(HTMLParser):
    """Parse server-rendered tables without collecting passwords or hidden inputs."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[Row] = []
        self._row: Row | None = None
        self._cell: Cell | None = None
        self._ignored = 0
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag in {"script", "style"}:
            self._ignored += 1
        if tag == "tr":
            self._row = Row({k: a[k] for k in ("data", "data-id", "data-userid", "data-uid") if k in a})
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = Cell(header=tag == "th", attrs={k: a[k] for k in ("data-col", "colspan") if k in a})
            self._row.cells.append(self._cell)
        elif tag == "br" and self._cell:
            self._cell.text += " "

    def handle_data(self, data: str) -> None:
        if self._cell and not self._ignored and self._cell.attrs.get("data-col") != "password":
            self._cell.text += data

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._ignored = max(0, self._ignored - 1)
        elif tag in {"td", "th"}:
            if self._cell:
                self._cell.text = " ".join(self._cell.text.split())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None


def shown(value: Any) -> str:
    """Keep identifiers and numeric precision as returned, including leading zeros."""
    return "-" if value is None or value == "" else str(value)


COLUMNS = {
    "cashiers": (("number", "编号"), ("name", "收银员名称"), ("role", "角色"), ("store", "所属门店"), ("phone", "电话"), ("created", "创建时间"), ("status", "状态")),
    "tables": (("area", "区域名称"), ("number", "桌台编号"), ("name", "桌台名称"), ("enabled", "启用"), ("seats", "座位数"), ("fee", "座位费"), ("min_fee", "最低消费"), ("state", "桌台状态码")),
    "printers": (("name", "小票机名称"), ("source", "所属类型"), ("print_type", "打印方式"), ("size", "纸张规格"), ("port", "端口"), ("sort", "排序")),
    "payments": (("name", "支付方式"), ("code", "支付编码"), ("receivable", "用于收款"), ("recharge", "会员充值"), ("rate", "费率或折扣"), ("discount_type", "计入折扣类型"), ("stores", "使用门店"), ("created", "创建时间")),
}
TITLES = {"cashiers": "收银员资料", "tables": "桌台管理", "printers": "小票机管理", "payments": "支付方式"}
PAGES = {"cashiers": "/Cashier/CashiersV2", "tables": "/Setting/AreaAndTable", "printers": "/Setting/Printer", "payments": "/Setting/PayMethod"}


class ManagementReader:
    """Only the read endpoints observed in the official page scripts are callable."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def _load(self, path: str, params: dict, page: str) -> dict:
        response = self.client._request("POST", self.client.account_origin + path, data=params,
                                        headers={"Referer": self.client.account_origin + page, "X-Requested-With": "XMLHttpRequest"})
        return self.client._catalog_json(response, "后台资料")

    def fetch(self, kind: str, progress: Callable[[str], None] | None = None) -> list[dict[str, str]]:
        if kind not in PAGES:
            raise ValueError("未知资料类型")
        self.client._raise_if_cancelled()
        uid = self.client._catalog_store_id(PAGES[kind])
        if not uid:
            raise ValueError("无法确认当前门店，请重新登录")
        if progress:
            progress("正在获取" + TITLES[kind] + "…")
        if kind == "cashiers":
            data = self._load("/Cashier/LoadCashiersV2", {"userId": uid, "enable": "", "keyword": "", "orderColumn": "", "asc": "true", "roleUid": ""}, PAGES[kind])
            # The official script paginates this complete HTML fragment locally in groups of 20.
            return self._cashiers(data)
        if kind == "payments":
            return self._payments(self._load("/SettingExt/LoadPayMethod", {"userId": uid}, PAGES[kind]))
        if kind == "tables":
            page_html = self.client._request("GET", self.client.account_origin + PAGES[kind]).content.decode("utf-8", "replace")
            from_html = ControlValues(page_html).values
            area_type = from_html.get("areaAndTableType")
            if area_type is None:
                raise ValueError("无法确认桌台类型，请刷新后重试")
            areas = self._load("/Setting/LoadStoreAreaWithTableNum", {"storeId": uid, "areaAndTableType": area_type}, PAGES[kind])
            fragments = TableFragment(self._fragment(areas, "view"))
            area_rows = [r for r in fragments.rows if r.attrs.get("data")]
            result = []
            for index, row in enumerate(area_rows, 1):
                self.client._raise_if_cancelled()
                if progress:
                    progress(f"正在获取桌台，第 {index}/{len(area_rows)} 个区域")
                detail = self._load("/Setting/FindAreaWithTables", {"storeId": uid, "areaUid": row.attrs["data"]}, PAGES[kind])
                area = detail.get("area")
                if not isinstance(area, dict) or not isinstance(area.get("tables"), list):
                    raise ValueError("桌台详情格式已变化，请稍后重试")
                for table in area["tables"]:
                    if not isinstance(table, dict):
                        continue
                    result.append({"area": shown(area.get("name")), "number": shown(table.get("number")), "name": shown(table.get("name")),
                                   "enabled": {0: "否", 1: "是", "0": "否", "1": "是"}.get(table.get("enable"), shown(table.get("enable"))),
                                   "seats": shown(table.get("seatingQuantity")), "fee": shown(table.get("seatingFee")), "min_fee": shown(table.get("seatingMinFeeLimit")), "state": shown(table.get("tableState"))})
            if not area_rows and any(len(r.cells) >= 5 and not r.cells[0].header for r in fragments.rows):
                raise ValueError("区域编号无法解析，未将结果当作空数据")
            return result
        return self._printers(uid)

    @staticmethod
    def _fragment(data: dict, key: str) -> str:
        if key not in data or not isinstance(data[key], str):
            raise ValueError("后台列表格式已变化，请稍后重试")
        return data[key]

    def _cashiers(self, data: dict) -> list[dict[str, str]]:
        output = []
        for row in TableFragment(self._fragment(data, "view")).rows:
            if not row.cells or row.cells[0].header:
                continue
            if len(row.cells) < 8:
                if len(row.cells) == 1 and row.cells[0].attrs.get("colspan"):
                    continue
                raise ValueError("收银员列表格式已变化")
            cells = row.cells
            item = dict(zip((c[0] for c in COLUMNS["cashiers"]), (shown(cells[i].text) for i in (0, 1, 2, 3, 5, 6, 7))))
            item.update(_cashier_id=row.attrs.get("data-id", ""), _user_id=row.attrs.get("data-userid", ""), _cashier_uid=row.attrs.get("data-uid", ""))
            output.append(item)
        return output

    def _payments(self, data: dict) -> list[dict[str, str]]:
        parser = TableFragment(self._fragment(data, "contentView"))
        headers = next(([c.text for c in row.cells] for row in parser.rows if row.cells and all(c.header for c in row.cells)), None)
        expected = ["支付方式", "支付编码", "是否用于收款", "是否用于会员充值", "费率或折扣", "计入折扣类型", "使用门店", "创建时间"]
        if headers is None or not all(h in headers for h in expected):
            raise ValueError("支付方式表头已变化，请刷新后重试")
        indices = [headers.index(h) for h in expected]
        output = []
        for row in parser.rows:
            if not row.cells or row.cells[0].header:
                continue
            if len(row.cells) <= max(indices):
                if len(row.cells) == 1 and row.cells[0].attrs.get("colspan"):
                    continue
                raise ValueError("支付方式列表格式已变化")
            output.append(dict(zip((c[0] for c in COLUMNS["payments"]), (shown(row.cells[i].text) for i in indices))))
        return output

    def _printers(self, uid: str) -> list[dict[str, str]]:
        data = self._load("/Product/LoadUserPrinters", {"userId": uid, "onlyRestaurantArea": "true", "withUserPrinterBackupSetting": "true"}, PAGES["printers"])
        local = self._load("/Setting/LoadStoreClientPrinters", {"userId": uid}, PAGES["printers"])
        if not isinstance(data.get("printerList"), list) or not isinstance(local.get("printers"), list):
            raise ValueError("小票机列表格式已变化")
        output = []
        for p in data["printerList"]:
            if not isinstance(p, dict):
                continue
            try:
                port = json.loads(p.get("portTypeRule") or "null")
            except (ValueError, TypeError):
                port = None
            output.append({"name": shown(p.get("name")), "source": "门店打印机",
                           "print_type": {"0": "一品一切", "1": "一单一切", "2": "一份一切", "3": "一类一切"}.get(str(p.get("printType")), shown(p.get("printType"))),
                           "size": {"0": "58mm", "1": "80mm", "2": "110mm"}.get(str(p.get("printSize")), shown(p.get("printSize"))), "port": shown(port.get("portValue") if isinstance(port, dict) else None), "sort": shown(p.get("printSort"))})
        # Client-side fields and enums are taken from website.setting.printer.js.
        client_types = {str(t.get("value")): str(t.get("text")) for t in local.get("clientPrinterPrintTypes", []) if isinstance(t, dict)}
        for p in local["printers"]:
            if not isinstance(p, dict):
                continue
            try:
                port = json.loads(p.get("portTypeRule") or "null")
                rules = json.loads(p.get("clientPrintTypeRule") or "null")
            except (ValueError, TypeError):
                port, rules = None, None
            types = "全部票据" if rules is None else "、".join(client_types.get(str(r.get("clientPrintType")), shown(r.get("clientPrintType"))) for r in rules if isinstance(r, dict))
            output.append({"name": shown(p.get("name")), "source": "客户端打印机", "print_type": types or "-",
                           "size": {"0": "58mm", "1": "80mm", "2": "110mm"}.get(str(p.get("printSize")), shown(p.get("printSize"))),
                           "port": shown(port.get("portValue") if isinstance(port, dict) else None),
                           "sort": {"0": "按下单顺序", "1": "按商品分类"}.get(str(p.get("printSort")), shown(p.get("printSort")))})
        return output


class ControlValues(HTMLParser):
    """Read individual named input controls without collecting unrelated secrets."""

    ALLOWED = {"areaAndTableType", "hf_storeId", "bindTel", "storeEmail", "hd_dbAddress"}

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "input":
            a = dict(attrs)
            key = a.get("id")
            if key in self.ALLOWED:
                self.values[key] = a.get("value") or ""
