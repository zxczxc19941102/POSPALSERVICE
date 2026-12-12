"""Verified, read-only marketing list queries using the authenticated client."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from marketing_actions import MarketingRow, custom_actions, table_actions
from marketing import MarketingPageUnavailable, PAGES, load_marketing_html
from mobile_verification import checked_origin
from reports import (Fragment, HtmlNode, ReportPage, ReportRow, cells, display_text,
                     readable_summary, report_cell_options, span)

ENDPOINTS = {
    "pass": "/PassProduct/LoadPassProducts",
    "coupon": "/Promotion/LoadPromotionCouponsByPage",
    "prepaid": "/PrepaidCard/LoadRules",
    "shopping": "/ShoppingCard/LoadRules",
    "privilege": "/CustomerPrivilegeCard/LoadRules",
    "gift": "/GiftPackage/LoadGiftPackages",
    "custom_code": "/Promotion/LoadCustomCodeCategoryList",
}
COUPON_SUMMARY = "/Promotion/LoadPromotionCouponSummary"
STATUS_OPTIONS = {
    "pass": (("全部", ""), ("可售", "1"), ("禁售", "0"), ("过期", "2")),
    "coupon": (("全部状态", ""), ("未过期", "1"), ("已结束", "0")),
    "shopping": (("全部", ""), ("在用", "1"), ("禁售", "-1")),
}


@dataclass(frozen=True)
class MarketingQuery:
    """Freeze criteria so pagination is unaffected by later form edits."""

    store: str = ""
    keyword: str = ""
    status: str = ""
    coupon_type: str = ""
    begin: str = ""
    end: str = ""
    card_number: str = ""


@dataclass
class MarketingContext:
    """Only account-local dropdown labels/IDs; no cookies or credentials."""

    current_store: str
    stores: list[tuple[str, str]] = field(default_factory=list)
    coupon_types: list[tuple[str, str]] = field(default_factory=list)
    parent: bool = False


def _script_json(html: str, name: str) -> Any:
    match = re.search(r"\b(?:var\s+)?" + re.escape(name) + r"\s*=\s*", html)
    if match:
        try:
            return json.JSONDecoder().raw_decode(html[match.end():])[0]
        except ValueError:
            pass
    return []


def _options(items: Any) -> list[tuple[str, str]]:
    output: list[tuple[str, str]] = []
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("value") is not None and item.get("text"):
                output.append((str(item["text"]), str(item["value"])))
            output.extend(_options(item.get("subOptions", [])))
    return output


def parse_marketing_table(html: str, kind: str = "") -> ReportPage:
    """Preserve website labels, merged cells and multi-line package descriptions."""
    fragment = Fragment(html)
    # These elements are hidden by the official marketing stylesheet, even when
    # the response fragment has no inline display:none style.
    for tag in ("div", "span"):
        for node in fragment.root.walk(tag):
            if "allText" in node.attrs.get("class", "").split():
                node.attrs["hidden"] = "hidden"
    source = fragment.rows()
    header = next((cells(row) for row in source if any(c.tag == "th" for c in cells(row))), [])
    if not header:
        raise MarketingPageUnavailable("后台列表缺少表头，请核对账号权限或后台页面是否已更新")
    labels = [display_text(cell, multiline=False) for cell in header]
    indices = [i for i, label in enumerate(labels) if label and label not in {"全选"}
               and header[i].attrs.get("data") not in {"seq", "index"}]
    columns = tuple(labels[i] for i in indices)
    if not columns:
        raise MarketingPageUnavailable("后台未返回可显示的列表字段")
    options = tuple(report_cell_options(header[i]) for i in indices)
    rows: list[ReportRow] = []
    carried: dict[int, tuple[HtmlNode, int]] = {}
    owner: ReportRow | None = None
    for row in source:
        row_cells = cells(row)
        if not row_cells or any(c.tag == "th" for c in row_cells):
            continue
        if set(row.attrs.get("class", "").split()) & {"noRecord", "blank"}:
            continue
        expanded: dict[int, HtmlNode] = {i: cell for i, (cell, _) in carried.items()}
        following = {i: (cell, count - 1) for i, (cell, count) in carried.items() if count > 1}
        offset = 0
        for cell in row_cells:
            while offset in expanded:
                offset += 1
            try:
                rowspan = min(10000, max(1, int(cell.attrs.get("rowspan", "1"))))
            except ValueError:
                rowspan = 1
            for i in range(offset, offset + span(cell)):
                if i >= len(header):
                    break
                expanded[i] = cell
                if rowspan > 1:
                    following[i] = (cell, rowspan - 1)
            offset += span(cell)
        carried = following
        actions = tuple(action for i in indices if labels[i] == "操作" and i in expanded
                        for action in table_actions(kind, row, expanded[i]))
        values = tuple((" / ".join(action.label for action in actions) if labels[i] == "操作" else display_text(expanded[i]) if i in expanded else "") for i in indices)
        if not any(values):
            continue
        uid = row.attrs.get("data", row.attrs.get("data-uid", ""))
        # Gift packages may have extra TRs with a blank leading colspan. They
        # belong to the preceding package, not another package with a fake name.
        continuation = (len(row_cells) > 1 and span(row_cells[0]) > 1
                        and not display_text(row_cells[0]) and owner is not None
                        and (not uid or uid == owner.uid))
        if continuation:
            combined = tuple("\n".join(v for v in (old, new) if v)
                             for old, new in zip(owner.display_values, values))
            owner.display_values = combined
            owner.values = tuple(value or "-" for value in combined)
            owner.sections = [{"title": "基本信息", "fields": list(zip(columns, owner.values))}]
            continue
        result = MarketingRow(tuple(value or "-" for value in values), uid,
                           [{"title": "基本信息", "fields": list(zip(columns, values))}],
                           display_values=values, actions=actions,
                           cell_options=tuple(report_cell_options(expanded[i]) if i in expanded else {}
                                              for i in indices))
        rows.append(result)
        owner = result
    return ReportPage(columns, rows, len(rows), complete=True, column_options=options)


class MarketingReader:
    """Explicit allowlist; never invoke an editor, save, delete or issue-card API."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.contexts: dict[str, MarketingContext] = {}
        self.snapshots: dict[str, dict] = {}
        self.context_html: dict[str, str] = {}

    def context(self, kind: str) -> MarketingContext:
        if kind not in self.contexts:
            html = load_marketing_html(self.client, kind)
            self.context_html[kind] = html
            root = Fragment(html).root
            current = next((node.attrs.get("value", "") for node in root.walk("input")
                            if node.attrs.get("id") == "hf_storeId"), "")
            stores = _options(_script_json(html, "storeOptions"))
            if not current and stores:
                current = stores[0][1]
            if not current and kind != "custom_code":
                raise MarketingPageUnavailable("后台缺少门店信息，请重新登录后查询")
            self.contexts[kind] = MarketingContext(
                current, stores, _options(_script_json(html, "promotionCouponTypeOptions")),
                bool(re.search(r"var\s+isParent\s*=\s*[\"\']true[\"\']\s*==\s*[\"\']true[\"\']", html)))
        return self.contexts[kind]

    def _post(self, kind: str, path: str, data: dict) -> dict:
        if path not in {*ENDPOINTS.values(), COUPON_SUMMARY}:
            raise ValueError("不允许调用非营销查询接口")
        self.client._raise_if_cancelled()
        origin = checked_origin(self.client.account_origin)
        response = self.client._request("POST", origin + path, data=data, headers={
            "Referer": origin + PAGES[kind][1], "X-Requested-With": "XMLHttpRequest"})
        final = urlsplit(str(response.url))
        if "signin" in final.path.casefold() or "login" in final.path.casefold():
            raise MarketingPageUnavailable("登录已失效，请重新登录")
        if (response.status_code in {401, 403, 404} or final.netloc != urlsplit(origin).netloc
                or final.scheme != "https"):
            raise MarketingPageUnavailable("该账号未开通或无访问权限" if kind == "custom_code"
                                           else "该账号无权访问此营销功能")
        if response.status_code != 200 or final.path.casefold() != path.casefold():
            raise MarketingPageUnavailable("后台查询失败，请稍后重试或重新登录")
        try:
            payload = json.loads(response.content.decode("utf-8-sig", "replace"))
        except (TypeError, ValueError):
            raise MarketingPageUnavailable("后台未返回有效查询数据，请重新登录后重试") from None
        if not isinstance(payload, dict) or payload.get("successed") is not True:
            raise MarketingPageUnavailable("该账号未开通或无访问权限" if kind == "custom_code"
                                           else "后台拒绝查询，请核对账号权限和筛选条件")
        self.client._raise_if_cancelled()
        self.snapshots[path] = payload
        return payload

    def query(self, kind: str, query: MarketingQuery, page: int = 1, page_size: int = 50,
              progress: Callable[[str], None] | None = None) -> ReportPage:
        if kind not in PAGES:
            raise ValueError("未知营销功能")
        if isinstance(page, bool) or not isinstance(page, int) or page < 1 or page_size not in {20, 50, 100}:
            raise MarketingPageUnavailable("无效分页参数")
        if kind != "coupon" and page != 1:
            raise MarketingPageUnavailable("此营销列表不使用分页查询")
        if query.begin or query.end:
            try:
                dates = [datetime.strptime(v, "%Y-%m-%d") for v in (query.begin, query.end) if v]
                if len(dates) == 2 and dates[0] > dates[1]:
                    raise ValueError
            except ValueError:
                raise MarketingPageUnavailable("请填写有效日期 YYYY-MM-DD，开始日期不能晚于结束日期") from None
        if progress:
            progress("正在查询%s，第 %d 页" % (PAGES[kind][0], page))
        context = self.context(kind)
        store = query.store or context.current_store
        allowed_stores = {value for _label, value in context.stores} | {context.current_store}
        if query.store and store not in allowed_stores:
            raise MarketingPageUnavailable("所选门店不在当前账号范围内，请重新查询")
        params: dict[str, Any] = {"userId": store}
        if kind == "pass":
            params.update(keyword=query.keyword, categorysJson="[]")
            if query.status == "2":
                params["isPastDue"] = 1
            elif query.status:
                params["isAllowSale"] = query.status
        elif kind == "shopping":
            params["allowSell"] = query.status
        elif kind == "prepaid":
            params.update(beginDate=query.begin, endDate=query.end, cardNumber=query.card_number,
                          keyword=query.keyword)
        elif kind == "gift":
            params["keyword"] = query.keyword
        elif kind == "custom_code":
            data = self._post(kind, ENDPOINTS[kind], {})
            groups = data.get("categoryGroupList")
            if not isinstance(groups, list):
                raise MarketingPageUnavailable("后台未返回有效券码分类列表")
            rows: list[ReportRow] = []
            count = 0
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("PromotionCouponList"), list):
                    raise MarketingPageUnavailable("后台券码分类数据结构发生变化")
                coupons = group["PromotionCouponList"]
                for coupon in coupons or [{}]:
                    if not isinstance(coupon, dict):
                        raise MarketingPageUnavailable("后台券码数据结构发生变化")
                    values = (str(group.get("name") or "-"), str(coupon.get("customCode") or "-"),
                              str(coupon.get("name") or "-"))
                    if query.keyword and query.keyword.casefold() not in " ".join(values).casefold():
                        continue
                    count += bool(coupon)
                    actions = custom_actions(group, coupon, context.parent)
                    values += (" / ".join(action.label for action in actions),)
                    rows.append(MarketingRow(values, display_values=values, actions=actions))
            return ReportPage(("分类", "通用券码", "优惠券名称", "操作"), rows, count,
                              "共 %d 个分类，%d 条券码" % (len(groups), count), complete=True)
        elif kind == "coupon":
            params = {"promotionCouponType": query.coupon_type, "status": query.status,
                      "countAmountInUse": "", "tagUid": "", "keyword": query.keyword}
            if query.store:
                params["userIds[]"] = [store]
            summary = self._post(kind, COUPON_SUMMARY, params)
            raw = summary.get("totalRecord")
            try:
                total = int(raw)
                if isinstance(raw, bool) or total < 0 or str(total) != str(raw):
                    raise ValueError
            except (ValueError, TypeError):
                raise MarketingPageUnavailable("后台未返回有效总数，无法安全分页") from None
            if not total:
                data = summary
            else:
                data = self._post(kind, ENDPOINTS[kind], dict(params, pageIndex=page, pageSize=page_size))
            html = data.get("contentView")
            if not isinstance(html, str):
                raise MarketingPageUnavailable("后台未返回优惠券列表")
            result = parse_marketing_table(html, kind)
            if len(result.rows) > page_size or (not result.rows and (page - 1) * page_size < total):
                raise MarketingPageUnavailable("后台分页结果与总数不一致，请重新查询")
            result.total, result.page, result.page_size, result.complete = total, page, page_size, False
            result.summary = readable_summary(str(summary.get("summaryView") or ""))
            return result
        data = self._post(kind, ENDPOINTS[kind], params)
        if not isinstance(data.get("view"), str):
            raise MarketingPageUnavailable("后台未返回有效营销列表")
        result = parse_marketing_table(data["view"], kind)
        result.summary = "共 %d 条记录" % result.total
        return result
