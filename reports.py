"""Read-only report contracts observed in the official Pospal backend scripts.

No save, approval, reverse, stock adjustment or export endpoint is exposed here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import time
from typing import Any, Callable, Iterator


class ReportError(ValueError):
    """An actionable, privacy-safe query or backend contract error."""


@dataclass(frozen=True)
class ReportSpec:
    """A single observed website page and its read endpoints."""

    title: str
    group: str
    page: str
    content: str
    summary: str = ""
    dates: bool = True
    keyword: bool = True


SPECS = {
    "business": ReportSpec("营业概况", "销售", "/Report/BusinessSummaryV2", "/Report/LoadBusinessSummaryV2", dates=True, keyword=False),
    "product_sales": ReportSpec("商品销售统计", "销售", "/ReportV2/ProductSale", "/ReportV2/LoadProductSaleByPage", "/ReportV2/LoadProductSaleSummary"),
    "sales_lines": ReportSpec("商品销售流水", "销售", "/Report/ProductSaleDetails", "/Report/LoadProductSaleDetailsByPage", "/Report/LoadProductSaleDetailsSummary"),
    "tickets": ReportSpec("销售单据", "销售", "/Report/Tickets", "/Report/LoadTicketsByPage", "/Report/LoadTicketSummary"),
    "tastes": ReportSpec("\u53e3\u5473\u7ba1\u7406", "\u5546\u54c1", "/Product/Tastes", "/Product/LoadStoreProductTasteGroups", dates=False, keyword=False),
    "stock": ReportSpec("库存查询", "库存", "/Inventory/StockCount", "/Inventory/LoadStockCountByPage", "/Inventory/LoadStockCountSummary", dates=False),
    "stock_changes": ReportSpec("变动明细", "库存", "/Inventory/StockChangeHistory", "/Inventory/LoadStockChangeHistory"),
    "flows": ReportSpec("货流管理", "货流", "/StockFlow/StockFlowList", "/StockFlow/LoadStockFlowByPageForChainStoreSupply", "/StockFlow/LoadStockFlowSummaryForChainStoreSupply"),
    "flow_history": ReportSpec("出入库管理", "货流", "/StockFlow/ProductStockFlowHistory", "/StockFlow/LoadProductStockFlowHistoryByPage", "/StockFlow/LoadProductStockFlowHistorySummary"),
}
CHANGE_TYPES = (
    ("全部变动", "allStockChange"), ("销售", "stockSell"), ("销售退货", "stockReturn"),
    ("反结账", "Reverse"), ("进货", "stockIn"), ("修改进货", "stockInModify"),
    ("出库", "stockOut"), ("货流销售", "stockFlowSell"), ("修改退货", "stockReturnModify"),
    ("货流退货", "stockFlowReturn"), ("会员寄存", "customerDeposit"),
    ("盘点", "stockTaking"), ("报损", "discardInventory"), ("编辑库存", "editStock"),
)
# These are the common types offered by both stock-flow pages, not write actions.
FLOW_TYPES = (("全部类型", ""), ("门店进货", "12"), ("普通出库", "17"), ("采购退货", "14"))
TICKET_TYPES = (("普通单据", "0"), ("会员单据", "2"), ("批发单据", "3"), ("退货单据", "4"))


@dataclass(frozen=True)
class ReportQuery:
    """Frozen criteria so edits in the form cannot silently change the next page."""

    begin: str = ""
    end: str = ""
    keyword: str = ""
    category: str = ""
    cashier: str = ""
    guider: str = ""
    supplier: str = ""
    kind_value: str = ""
    state: str = ""
    time_type: str = "0"
    enable: str = "1"
    barcode: str = ""


@dataclass
class ReportRow:
    """Display text and server-backed, readable detail sections; identifiers stay text."""

    values: tuple[str, ...]
    uid: str = ""
    sections: list[dict] = field(default_factory=list)
    search: dict[str, str] = field(default_factory=dict)
    display_values: tuple[str, ...] = ()
    cell_options: tuple[dict, ...] = ()


@dataclass
class ReportPage:
    """A server page, never implicitly advertised as a complete download."""

    columns: tuple[str, ...]
    rows: list[ReportRow]
    total: int
    summary: str = ""
    page: int = 1
    page_size: int = 50
    complete: bool = False
    column_options: tuple[dict, ...] = ()


@dataclass
class HtmlNode:
    """Tiny DOM that keeps nested rows separate (unlike a flat TD parser)."""

    tag: str
    attrs: dict[str, str]
    children: list[Any] = field(default_factory=list)
    parent: HtmlNode | None = field(default=None, repr=False)

    def walk(self, tag: str) -> Iterator[HtmlNode]:
        for child in self.children:
            if isinstance(child, HtmlNode):
                if child.tag == tag:
                    yield child
                yield from child.walk(tag)

    def text(self) -> str:
        if self.tag in {"script", "style", "button", "input", "select", "textarea"}:
            return ""
        result = ""
        for child in self.children:
            if isinstance(child, str):
                result += child
            else:
                text = child.text()
                # Separate block content without breaking inline barcodes/amounts.
                result += (" " + text + " ") if child.tag in {"div", "p", "br", "tr", "td", "li"} else text
        return " ".join(result.split())


class Fragment(HTMLParser):
    """Parse website fragments as data, never evaluate scripts or onclick attributes."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "wbr"}

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode("root", {})
        self.current = self.root
        self.feed(html or "")
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = HtmlNode(tag, {k: v or "" for k, v in attrs}, parent=self.current)
        self.current.children.append(node)
        if tag not in self.VOID:
            self.current = node

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        node = self.current
        while node.parent is not None:
            if node.tag == tag:
                self.current = node.parent
                return
            node = node.parent

    def handle_data(self, data: str) -> None:
        self.current.children.append(data)

    def rows(self) -> list[HtmlNode]:
        output = []
        for node in self.root.walk("tr"):
            ancestor = node.parent
            while ancestor is not None and ancestor.tag != "tr":
                ancestor = ancestor.parent
            if ancestor is None:
                output.append(node)
        return output


def cells(row: HtmlNode) -> list[HtmlNode]:
    """Only direct cells belong to a row; nested tables remain inside their cell."""
    return [x for x in row.children if isinstance(x, HtmlNode) and x.tag in {"td", "th"}]


def span(cell: HtmlNode) -> int:
    try:
        return min(100, max(1, int(cell.attrs.get("colspan", "1"))))
    except ValueError:
        return 1


def display_text(node: HtmlNode, *, multiline: bool = True) -> str:
    """Read what the website displays, excluding hidden controls and hover help.

    Do not change HtmlNode.text: the permission reader also uses the DOM parser
    and intentionally reads controls that are hidden by the website.
    """
    def collect(item: HtmlNode) -> str:
        classes = set(item.attrs.get("class", "").lower().split())
        style = re.sub(r"\s+", "", item.attrs.get("style", "").lower())
        if (item.tag in {"script", "style", "button", "input", "select", "textarea"}
                or "hidden" in item.attrs or item.attrs.get("aria-hidden") == "true"
                or classes & {"nodis", "hide", "hidden", "tipinfocontainer"}
                or any(x.startswith("help-tip") for x in classes)
                or "display:none" in style or "visibility:hidden" in style):
            return ""
        if item.tag == "br":
            return "\n"
        output = ""
        for child in item.children:
            if isinstance(child, str):
                output += re.sub(r"\s+", " ", child)
            else:
                content = collect(child)
                if content:
                    output += ("\n" + content + "\n") if child.tag in {"div", "p", "tr", "li"} else content
        return output
    lines = [" ".join(line.split()) for line in collect(node).split("\n")]
    text = "\n".join(line for line in lines if line)
    return text if multiline else " ".join(text.split())


def report_cell_options(cell: HtmlNode) -> dict:
    """Use observed website widths/alignment, not the old uniform 110px cells."""
    style = cell.attrs.get("style", "")
    match = re.search(r"(?:^|;)\s*(?:min-)?width\s*:\s*([0-9]+)px", style, re.I)
    try:
        width = int(cell.attrs.get("width", "") or (match.group(1) if match else 110))
    except ValueError:
        width = 110
    classes = cell.attrs.get("class", "").lower()
    anchor = "e" if "tdalignright" in classes or re.search(r"text-align\s*:\s*right", style) else (
        "center" if "tdaligncenter" in classes or re.search(r"text-align\s*:\s*center", style) else "w")
    return {"width": min(800, max(50, width)), "anchor": anchor,
            "classes": tuple(classes.split())}


def readable_summary(html: str) -> str:
    """Keep visible backend summary values, never flatten hidden tooltip text."""
    return display_text(Fragment(html).root, multiline=False)


def fill_website_percentages(fragment: Fragment, kind: str, summary_html: str, summary: dict) -> None:
    """Mirror the two observed frontend percentage fills; never guess a source.

    ProductSale uses summaryView .totalAmount/.totalProductNum. SaleDetails uses
    row data-json.totalAmount and the summary response totalAmount. The official
    script shows '-%' for a zero denominator, not a synthetic 0.00%.
    """
    if kind not in {"product_sales", "sales_lines"}:
        return

    def number(value: Any) -> Decimal | None:
        try:
            result = Decimal(str(value).strip())
            return result if result.is_finite() else None
        except (InvalidOperation, ValueError):
            return None

    def percent(numerator: Any, denominator: Any) -> str | None:
        n, d = number(numerator), number(denominator)
        if n is None or d is None:
            return None
        if not d:
            return "-%"
        try:
            # The official script parses floats before toFixed(2). Keep its binary
            # rounding as well, instead of silently changing report percentages.
            value = Decimal.from_float(float(n) * 100 / float(d))
            return str(value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)) + "%"
        except InvalidOperation:
            return None

    summary_root = Fragment(summary_html).root
    totals = {}
    for tag in ("span", "label", "b", "strong", "div"):
        for node in summary_root.walk(tag):
            for key in {"totalAmount", "totalProductNum"} & set(node.attrs.get("class", "").split()):
                totals[key] = display_text(node, multiline=False)
    for row in fragment.rows():
        row_cells = cells(row)
        if kind == "product_sales":
            by_class = {name: c for c in row_cells for name in c.attrs.get("class", "").split()}
            for target, source, total in (("amountPercent", "amount", "totalAmount"),
                                          ("productNumPercent", "productNum", "totalProductNum")):
                if target not in by_class or source not in by_class or total not in totals:
                    continue
                cell = by_class[target]
                if display_text(cell):
                    continue
                source_cell = by_class[source]
                spans = list(source_cell.walk("span")) if source == "productNum" else []
                value = display_text(spans[0] if spans else source_cell, multiline=False)
                formatted = percent(value, totals[total])
                if formatted is not None:
                    cell.children = [formatted]
        elif row.attrs.get("data-json"):
            try:
                data = json.loads(row.attrs["data-json"])
            except (TypeError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            for cell in row_cells:
                if cell.attrs.get("col-key") == "totalAmountPercent" and not display_text(cell):
                    formatted = percent(data.get("totalAmount"), summary.get("totalAmount"))
                    if formatted is not None:
                        cell.children = [formatted]


def parse_table(html: str, kind: str, *, column_options: list[dict] | None = None,
                summary_html: str = "", summary_data: dict | None = None) -> tuple[tuple[str, ...], list[ReportRow]]:
    """Map real TH labels and associate ticket item rows with their owning ticket."""
    fragment = Fragment(html)
    fill_website_percentages(fragment, kind, summary_html, summary_data or {})
    source_rows = fragment.rows()
    heading_rows = [r for r in source_rows if any(c.tag == "th" for c in cells(r))]
    if not heading_rows:
        if not source_rows or "\u672a\u67e5\u8be2\u5230\u7b26\u5408\u6761\u4ef6\u7684\u8bb0\u5f55" in fragment.root.text() or any(x in fragment.root.text() for x in ("暂无", "没有", "无数据")):
            return (), []
        raise ReportError("后台列表缺少表头，请在官网核对权限或页面是否已更新")
    header_cells = cells(max(heading_rows, key=lambda r: len(cells(r))))
    headings = [display_text(c, multiline=False) for c in header_cells]
    if kind == "business" and headings and not headings[0]:
        headings[0] = "指标"
    indices = [i for i, text in enumerate(headings) if text and text not in {"操作", "全选"}]
    columns = tuple(headings[i] for i in indices)
    if column_options is not None:
        column_options.extend(dict(report_cell_options(header_cells[i]),
                                   title=display_text(header_cells[i], multiline=False)) for i in indices)
    output: list[ReportRow] = []
    owner: ReportRow | None = None
    ticket_owners: dict[str, ReportRow] = {}
    for row in source_rows:
        row_cells = cells(row)
        if not row_cells or any(c.tag == "th" for c in row_cells):
            continue
        classes = row.attrs.get("class", "").split()
        if "noRecord" in classes:
            continue
        if kind == "tickets" and "ticketItemRow" in classes:
            key = next((x[3:] for x in classes if x.startswith("sn_")), "")
            target = ticket_owners.get(key) if key else owner
            if target is None:
                continue
            fields = []
            offset = 0
            for cell in row_cells:
                width = span(cell)
                text = cell.text()
                if text:
                    label = "商品 / 附加信息" if width > 1 and offset == 0 else "补充说明" if width > 1 else headings[offset] if offset < len(headings) else "信息"
                    fields.append((label, text))
                offset += width
            if fields:
                target.sections.append({"title": "单据明细 " + str(len(target.sections)), "fields": fields})
            continue
        if len(row_cells) == 1 and span(row_cells[0]) > 1:
            continue
        expanded: list[str] = []
        displayed: list[str] = []
        formats: list[dict] = []
        for cell in row_cells:
            expanded.extend([display_text(cell, multiline=False)] + [""] * (span(cell) - 1))
            displayed.extend([display_text(cell)] + [""] * (span(cell) - 1))
            formats.extend([report_cell_options(cell)] * span(cell))
        if len(expanded) < len(headings):
            missing = len(headings) - len(expanded)
            expanded += [""] * missing
            displayed += [""] * missing
            formats += [{} for _ in range(missing)]
        values = tuple(expanded[i] or "-" for i in indices)
        if not any(v != "-" for v in values) and not any(displayed[i] for i in indices):
            continue
        uid = row.attrs.get("data", "")
        result = ReportRow(values, uid, [{"title": "基本信息", "fields": list(zip(columns, values))}])
        result.display_values = tuple(displayed[i] for i in indices)
        result.cell_options = tuple(formats[i] for i in indices)
        if kind == "stock":
            mapping = dict(zip(columns, values))
            result.search = {"name": mapping.get("商品名称", ""), "barcode": mapping.get("条码", ""), "pinyin": mapping.get("拼音码", "")}
        output.append(result)
        if kind == "tickets":
            owner = result
            sn_index = next((i for i, h in enumerate(columns) if h == "流水号"), None)
            if sn_index is not None:
                ticket_owners[values[sn_index]] = result
    return columns, output


class ReportReader:
    """Reuse the authenticated client and enforce an explicit read-endpoint allowlist."""

    OPTION_ENDPOINTS = {
        "category": ("/Category/LoadCategoryDDLJson", "categorys"),
        "cashier": ("/Cashier/LoadCasheirDDLJson", "cashierDDL"),
        "guider": ("/Guider/LoadGuiderDDLJson", "guiderDDL"),
        "supplier": ("/Supplier/LoadSupplierDDLJson", "supplierDDL"),
    }
    ALLOWED = frozenset(
        [s.content for s in SPECS.values()] + [s.summary for s in SPECS.values() if s.summary]
        + [v[0] for v in OPTION_ENDPOINTS.values()]
        + ["/Product/LoadProductPackage", "/Product/LoadProductOptionList",
           "/Product/LoadStoreProductTasteGroups"]
    )

    def __init__(self, client: Any) -> None:
        self.client = client
        self._store_ids: dict[str, str] = {}

    def store(self, kind: str) -> str:
        if kind not in SPECS:
            raise ReportError("不支持的查询模块")
        if kind not in self._store_ids:
            self._store_ids[kind] = self.client._catalog_store_id(SPECS[kind].page)
        return self._store_ids[kind]

    def _post(self, path: str, data: dict, kind: str) -> dict:
        if path not in self.ALLOWED:
            raise ReportError("未授权的查询接口")
        self.client._raise_if_cancelled()
        response = self.client._request("POST", self.client.account_origin + path, data=data, headers={
            "Referer": self.client.account_origin + SPECS[kind].page,
            "X-Requested-With": "XMLHttpRequest",
        })
        if response.status_code in (401, 403) or "/account/signin" in str(response.url).lower():
            raise ReportError("登录已失效或没有权限，请重新登录并核对官网权限")
        if response.status_code != 200:
            raise ReportError("后台查询失败（HTTP %d），请缩小日期范围或核对官网权限" % response.status_code)
        try:
            result = json.loads(response.content.decode("utf-8-sig", "replace"))
        except (ValueError, UnicodeError):
            raise ReportError("后台未返回查询数据，请重新登录并核对官网权限") from None
        if not isinstance(result, dict) or result.get("successed") is not True:
            raise ReportError("后台拒绝查询，请核对登录状态、筛选条件及官网权限")
        self.client._raise_if_cancelled()
        return result

    def criteria(self, kind: str, query: ReportQuery) -> dict:
        """Only include parameters present in the corresponding official script."""
        spec = SPECS[kind]
        if spec.dates:
            try:
                begin = datetime.strptime(query.begin, "%Y-%m-%d %H:%M:%S")
                end = datetime.strptime(query.end, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                raise ReportError("请填写有效日期时间：YYYY-MM-DD HH:MM:SS") from None
            if begin > end:
                raise ReportError("开始时间不能晚于结束时间")
        if kind == "stock_changes" and not query.barcode.strip():
            raise ReportError("请先查找并选择一个商品，再查询库存变动明细")
        if kind == "stock_changes" and query.kind_value not in {x[1] for x in CHANGE_TYPES}:
            raise ReportError("请选择有效的库存变动类型")
        if kind in {"flows", "flow_history"}:
            if query.kind_value not in {x[1] for x in FLOW_TYPES} or query.state not in {"", "200", "201", "0", "1", "2"}:
                raise ReportError("请选择有效的货流类型和状态")
            if query.time_type != "0":
                raise ReportError("当前查询仅支持创建时间")
            if query.state in {"0", "1", "2"} and query.kind_value != "12":
                raise ReportError("待确认、已完成及拒绝状态仅适用于门店进货")
        uid = self.store(kind)
        categories = json.dumps([query.category] if query.category else [])
        q: dict = {}
        if kind == "business":
            q = {"userIds": [uid]}
        elif kind in {"product_sales", "sales_lines"}:
            q = {"userIds": [uid], "keyword": query.keyword.strip(), "categorysJson": categories}
            if kind == "product_sales":
                q.update(isSellWell="true", supplierUids=json.dumps([query.supplier] if query.supplier else []))
            else:
                q.update(guiderUid=query.guider, orderSource="")
        elif kind == "tickets":
            t = query.kind_value or "0"
            if t not in {x[1] for x in TICKET_TYPES}:
                raise ReportError("请选择有效的单据类型")
            q = {"userIds": [uid], "sn": query.keyword.strip(), "reversed": 0,
                 "onlyCustomer": str(t == "2").lower(), "onlyWholesale": str(t == "3").lower(),
                 "onlyReturn": str(t == "4").lower(), "cashierUid": query.cashier, "guiderUid": query.guider}
        elif kind == "tastes":
            q = {"userId": uid}
        elif kind == "stock":
            if query.enable not in {"", "1", "0"}:
                raise ReportError("请选择有效的商品状态")
            q = {"mulUserIds": json.dumps([uid]), "enable": query.enable, "groupByArtNo": "false",
                 "categorysJson": categories, "productTagUidsJson": "[]", "keyword": query.keyword.strip()}
        elif kind == "stock_changes":
            q = {"userId": uid, "barcode": query.barcode, "changeType": query.kind_value}
        elif kind == "flows":
            q = {"userId": [uid], "stockFlowTypes": json.dumps([query.kind_value] if query.kind_value else []),
                 "stockFlowState": query.state, "supplierUids": json.dumps([query.supplier] if query.supplier else []),
                 "cashierUid": query.cashier, "timeType": 0, "sn": query.keyword.strip(),
                 "operatorUserIds": [], "twoSfInUserIds": [], "stockFlowNewFilterVersion": 2}
        elif kind == "flow_history":
            q = {"userIds": [uid], "unitType": 0, "supplierUid": query.supplier,
                 "stockFlowTypes": json.dumps([query.kind_value] if query.kind_value else []),
                 "stockFlowState": query.state, "timeType": 0, "keyword": query.keyword.strip()}
        if spec.dates:
            if kind in {"tickets", "flows", "flow_history"}:
                q.update(beginTime=query.begin, endTime=query.end)
            else:
                q.update(beginDateTime=query.begin, endDateTime=query.end)
        return q

    def query(self, kind: str, query: ReportQuery, page: int = 1, page_size: int = 50,
              progress: Callable[[str], None] | None = None) -> ReportPage:
        if isinstance(page, bool) or not isinstance(page, int) or page < 1 or page_size not in {20, 50, 100}:
            raise ReportError("无效的分页参数")
        spec = SPECS[kind]
        params = self.criteria(kind, query)
        if progress:
            progress("正在查询%s，第 %d 页" % (spec.title, page))
        if kind == "tastes":
            # Read the dedicated taste-group contract so unrelated product rows cannot enter this tab.
            data = self._post(spec.content, params, kind)
            groups = data.get("productTasteGroups")
            if not isinstance(groups, list):
                raise ReportError("\u540e\u53f0\u672a\u8fd4\u56de\u6709\u6548\u53e3\u5473\u7ec4\u5217\u8868")
            columns = ("\u53e3\u5473\u7ec4\u540d\u79f0", "\u53e3\u5473\u6570\u91cf", "\u6392\u5e8f\u503c", "\u53c2\u4e0e\u6298\u6263")
            rows: list[ReportRow] = []
            for group in groups:
                if not isinstance(group, dict):
                    continue
                uid = str(group.get("uid") or group.get("packageUid") or "").strip()
                name = str(group.get("packageName") or group.get("packageDisplayName") or "").strip()
                if not uid or not name:
                    continue
                options = group.get("productAttributes")
                if not isinstance(options, list):
                    options = group.get("attributes") if isinstance(group.get("attributes"), list) else []
                count = str(sum(isinstance(option, dict) for option in options))
                raw_discount = str(group.get("enjoyDiscount", "")).strip()
                discount = "\u662f" if raw_discount in {"1", "true", "True"} else "\u5426" if raw_discount in {"0", "false", "False"} else "-"
                values = (name, count, str(group.get("sortValue") or "-"), discount)
                rows.append(ReportRow(values, uid, [{"title": "\u53e3\u5473\u7ec4", "fields": list(zip(columns, values))}]))
            return ReportPage(columns, rows, len(rows), "", page, page_size, True)
        summary_data = self._post(spec.summary, params, kind) if spec.summary else {}
        content_params = dict(params)
        if spec.summary:
            content_params.update(pageIndex=page, pageSize=page_size)
        data = self._post(spec.content, content_params, kind)
        html = data.get("contentView") if spec.summary else data.get("view", data.get("mainTableView"))
        if not isinstance(html, str):
            raise ReportError("后台查询结构发生变化，未返回列表")
        column_options: list[dict] = []
        summary_html = str(summary_data.get("summaryView") or data.get("summaryView") or "")
        columns, rows = parse_table(html, kind, column_options=column_options,
                                    summary_html=summary_html, summary_data=summary_data)
        total: int = len(rows)
        if spec.summary:
            try:
                raw = summary_data["totalRecord"]
                total = int(raw)
                if isinstance(raw, bool) or total < 0 or str(raw) != str(total):
                    raise ValueError
            except (KeyError, ValueError, TypeError):
                raise ReportError("后台未返回有效记录总数，无法安全分页") from None
            if len(rows) > page_size:
                raise ReportError("后台未遵循分页大小，请在官网核对")
            if not rows and (page - 1) * page_size < total:
                raise ReportError("后台返回空页但总数非零，请刷新查询或核对权限")
        summary = readable_summary(summary_html)
        return ReportPage(columns, rows, total, summary, page, page_size, not bool(spec.summary),
                          tuple(column_options))

    def stock_all(self, query: ReportQuery, progress: Callable[[str], None] | None = None) -> ReportPage:
        """Explicit full inventory index; incomplete or repeated pages never masquerade as all."""
        first = self.query("stock", query, page_size=100, progress=progress)
        rows = list(first.rows)
        seen = {tuple(r.values) for r in rows}
        page = 1
        while len(rows) < first.total:
            self.client._raise_if_cancelled()
            page += 1
            if page > 10000:
                raise ReportError("库存分页超过安全上限，请缩小筛选范围")
            time.sleep(0.08)
            current = self.query("stock", query, page, 100, progress)
            if current.total != first.total:
                raise ReportError("获取期间库存记录数发生变化，请重新建立索引")
            if current.columns != first.columns or not current.rows:
                raise ReportError("库存分页不完整，请重新查询")
            if any(tuple(r.values) in seen for r in current.rows):
                raise ReportError("后台重复返回库存页，已停止以避免漏项")
            rows.extend(current.rows)
            seen.update(tuple(r.values) for r in current.rows)
        if len(rows) != first.total:
            raise ReportError("库存实际获取条数与后台总数不一致，请重新查询")
        first.rows = rows
        first.complete = True
        first.page = 1
        return first

    def options(self, kind: str) -> dict[str, list[tuple[str, str]]]:
        """Load only applicable genuine filter options, keeping identifiers as strings."""
        wanted = {"product_sales": ("category", "supplier"), "sales_lines": ("category", "guider"),
                  "tickets": ("cashier", "guider"), "stock": ("category",),
                  "flows": ("supplier", "cashier"), "flow_history": ("supplier",)}.get(kind, ())
        uid = self.store(kind)
        result = {}
        for key in wanted:
            path, field_name = self.OPTION_ENDPOINTS[key]
            data = self._post(path, {"userId": uid}, kind)
            values = data.get(field_name)
            if not isinstance(values, list):
                raise ReportError("后台筛选项结构变化，请在官网核对")
            result[key] = [(str(x.get("name") if key == "category" else x.get("text")),
                            str(x.get("txtUid", x.get("uid", "")) if key == "category" else x.get("value", "")))
                           for x in values if isinstance(x, dict)]
        return result

    def product_options(self, keyword: str) -> list[tuple[str, str]]:
        if not keyword.strip():
            raise ReportError("请输入商品名称或条码后查找商品")
        uid = self.store("stock_changes")
        data = self._post("/Product/LoadProductOptionList", {"userId": uid, "keyword": keyword.strip(), "excludeBigProduct": "true"}, "stock_changes")
        fragment = Fragment(str(data.get("view") or ""))
        return [(node.text(), node.attrs["data"]) for tag in ("li", "div", "a") for node in fragment.root.walk(tag)
                if "productOption" in node.attrs.get("class", "").split() and node.attrs.get("data")]

    def taste_detail(self, row: ReportRow) -> list[dict]:
        if not row.uid:
            raise ReportError("该口味组没有可查询的标识")
        data = self._post("/Product/LoadProductPackage", {"userId": self.store("tastes"), "packageUid": row.uid}, "tastes")
        package = data.get("package")
        if not isinstance(package, dict) or not isinstance(package.get("productAttributes"), list):
            raise ReportError("后台未返回口味组详情")
        sections = list(row.sections)
        fields = [("口味组名称", package.get("packageName")), ("排序值", package.get("sortValue")),
                  ("参与折扣", package.get("enjoyDiscount"))]
        sections.append({"title": "口味组参数", "fields": fields})
        for index, item in enumerate(package["productAttributes"], 1):
            if isinstance(item, dict):
                sections.append({"title": "口味选项 %d" % index, "fields": [
                    ("名称", item.get("attributeName")), ("价格", item.get("attributeValue")),
                    ("固定价格（原值）", item.get("fixedPrice")), ("默认选中", item.get("isDefault")),
                    ("口味编码", item.get("attributeCode")), ("最少售卖数量", item.get("minSellQuantity")),
                    ("排序值", item.get("sortValue"))]})
        return sections
