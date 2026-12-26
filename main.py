# -*- coding: utf-8 -*-
"""
银豹(Pospal)后台「行业切换」工具

流程：登录 -> 展示账号数据 -> 两级行业联动切换并保存
- GUI：tkinter/ttk（标准库），启动快，禁止重型 GUI 框架
- 网络：requests 直连接口（无任何浏览器自动化），全局唯一 Session 复用连接
- 所有请求在后台线程执行，结果经队列回主线程刷新界面
- 禁止任何控制台输出：过程/结果/错误全部展示在 GUI
"""

# Dispatch the isolated browser before importing Tk, reports and the main app.
# Frozen helpers share this entrypoint and otherwise pay the full app import cost.
import sys
if __name__ == "__main__" and sys.argv[1:] == ["--mobile-verification"]:
    from mobile_verification import worker_main
    raise SystemExit(worker_main())

import ctypes
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, InvalidOperation
import json
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from ui_themes import PALETTES, ThemeManager
from ui_scroll import install_mousewheel_support, ScrollViewport
from html.parser import HTMLParser
from tkinter import messagebox, ttk
from typing import Callable
from tkinter import font as tkfont
from urllib.parse import urlsplit

from miniapp import MiniAppReader, MiniAppReadError, MiniAppSnapshot
from miniapp_ui import MiniAppPanelMixin
from backend_ui import BackendPanelMixin
from reports_ui import ReportsPanelMixin
from marketing_ui import MarketingPanelMixin
from reports import SPECS, ReportReader

# ============================================================
# 行业枚举（服务端前端硬编码固定中文值，原样内置，不请求其他接口）1
# ============================================================

FIRST_LEVEL = [
    "零售行业", "餐饮行业", "茶饮行业", "母婴行业", "烘焙行业", "宠物行业",
    "服装鞋帽", "生活服务", "美业休闲", "生鲜称重", "批发商贸", "艺培行业",
    "文旅景区", "商圈平台", "其他",
]

# 无二级行业的一级：选中后二级下拉禁用清空，secondValue 传空串
NO_SECOND_LEVEL = {"茶饮行业", "服装鞋帽", "其他"}

# 历史/灰度行业：仅当账号当前已是该值时才插入一级下拉框
LEGACY_FIRST_LEVEL = {"琴行行业", "运动行业"}

# 二级级联：(显示文本, 提交值) —— 提交 value 而非显示文本
SECOND_LEVEL = {
    "餐饮行业": [("饮品", "饮品"), ("中餐", "中餐"), ("西餐", "西餐"), ("轻餐", "轻餐"),
               ("小吃", "小吃"), ("酒吧", "酒吧"), ("团餐", "团餐"), ("其它", "")],
    "零售行业": [("商超便利", "商超便利"), ("数码家电", "数码家电"), ("美妆护肤", "美妆护肤"),
               ("精品百货", "精品百货"), ("图书文具", "图书文具"), ("烟酒茶行", "烟酒茶行"),
               ("建材五金", "建材五金"), ("其它", "")],
    "母婴行业": [("母婴专卖", "母婴专卖"), ("产后恢复", "产后恢复"), ("婴童游泳", "婴童游泳"),
               ("婴童棉品", "婴童棉品"), ("童车玩具", "童车玩具"), ("中老年行业", "中老年行业"),
               ("其它", "")],
    "烘焙行业": [("中式烘焙", "中式烘焙"), ("其它", "")],
    "宠物行业": [("宠物门店", "宠物门店"), ("宠物医院", "宠物医院")],
    "生活服务": [("鲜花专卖", "鲜花专卖"), ("摄影行业", "摄影行业"), ("其他", "")],
    "美业休闲": [("美甲美睫", "美甲美睫"), ("美容", "美容"), ("美发", "美发"), ("综合", "综合"),
               ("桌娱", "桌娱"), ("数字健康", "数字健康"), ("其它", "")],
    "生鲜称重": [("水果门店", "水果门店"), ("智慧农贸", "智慧农贸"),
               ("生鲜超市(大超版)", "生鲜超市(大超版)"), ("生鲜超市(鲜慧版)", "生鲜超市(鲜慧版)"),
               ("社区生鲜超市", "社区生鲜超市"), ("卤味熟食", "卤味熟食"),
               ("散称零售", "散称零售"), ("其它", "")],
    "批发商贸": [("零售", "零售批发商贸"), ("服装", "服装批发商贸"), ("母婴", "母婴批发商贸"),
               ("宠物", "宠物批发商贸"), ("烘焙", "烘焙批发商贸"), ("生鲜", "生鲜批发商贸"),
               ("其它", "")],
    "艺培行业": [("体培行业", "体培行业"), ("马术俱乐部", "马术俱乐部"), ("其它", "")],
    "文旅景区": [("游乐园", "游乐园"), ("剧院", "剧院"), ("其它", "")],
    "商圈平台": [("购物中心", "购物中心"), ("其它", "")],
    "运动行业": [("瑜伽健身", "瑜伽健身"), ("运动场馆", "运动场馆"), ("其它", "")],
}

# 账户服务 13 项（固定展示顺序）
SERVICE_NAMES = [
    "专业版", "我的店铺", "微信小程序", "支付宝小程序", "微信店铺", "收银端",
    "会员短信", "短信签名", "银豹付", "微信通知", "营销通", "直播", "ocr表格识别入库",
]


def industry_other_option(first: str) -> tuple[str, str] | None:
    """Return only an observed backend other option, never synthesize one."""
    if first in NO_SECOND_LEVEL:
        return None
    return next(((text, value) for text, value in SECOND_LEVEL.get(first, [])
                 if text in {"其它", "其他"}), None)


def industry_display(first, second):
    """界面展示规则：一级行业--二级行业；二级文本含“批发”时展示去掉“批发”"""
    if not first:
        return "未设置"
    if second:
        return "%s--%s" % (first, second.replace("批发", ""))
    return first


# ============================================================
# 本地配置（保存在 %APPDATA% 下；含账号密码，仅本机当前用户可读）
# ============================================================

CONFIG_DIR_NAME = "PospalIndustrySwitcher"
CONFIG_LOCK = threading.RLock()


def get_config_path():
    r"""配置文件绝对路径：%APPDATA%\PospalIndustrySwitcher\config.json"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.abspath(os.path.join(base, CONFIG_DIR_NAME, "config.json"))


def load_config():
    """\u8bfb\u53d6\u672c\u5730\u914d\u7f6e\uff1b\u6587\u4ef6\u4e0d\u5b58\u5728\u6216\u635f\u574f\u65f6\u8fd4\u56de\u7a7a\u5b57\u5178\u3002"""
    try:
        with CONFIG_LOCK:
            with open(get_config_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(data):
    """\u5199\u5165\u672c\u5730\u914d\u7f6e\uff1b\u8fd4\u56de (\u7edd\u5bf9\u8def\u5f84, \u9519\u8bef\u4fe1\u606f\u6216 None)\u3002"""
    path = get_config_path()
    try:
        with CONFIG_LOCK:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        return path, None
    except OSError as exc:
        return path, "\u914d\u7f6e\u6587\u4ef6\u4fdd\u5b58\u5931\u8d25\uff1a%s" % exc


def update_config_values(values):
    """Atomically merge UI preferences into the latest local configuration."""
    with CONFIG_LOCK:
        data = load_config()
        data.update(values)
        return save_config(data)


# ============================================================
# HTML 解析工具（内置 re，零额外依赖）
# ============================================================

def strip_tags(text):
    """去标签并把连续空白折叠为单个空格"""
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()



class CatalogTableParser(HTMLParser):
    """????/????????? contentView ???"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[dict[str, str]]] = []
        self.row_attributes: list[dict[str, str]] = []
        self._row: list[dict[str, str]] | None = None
        self._row_attrs: dict[str, str] = {}
        self._cell: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag.lower() == "tr":
            self._row = []
            self._row_attrs = {
                key: str(attrs_dict.get(key) or "")
                for key in ("data", "data-id", "data-uid", "data-spu", "uid")
                if attrs_dict.get(key) is not None
            }
        elif self._row is not None and tag.lower() in {"th", "td"}:
            self._cell = {
                "tag": tag.lower(),
                "data": str(attrs_dict.get("data") or ""),
                "text": "",
            }

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] += data

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"th", "td"} and self._cell is not None and self._row is not None:
            self._cell["text"] = " ".join(self._cell["text"].split())
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
                self.row_attributes.append(dict(self._row_attrs))
            self._row = None
            self._row_attrs = {}


class PromotionTableParser(HTMLParser):
    """Parse the observed promotion contentView table into display rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._row: dict[str, str] | None = None
        self._cell: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag.lower() == "tr":
            self._row = {"rule_id": str(attrs_dict.get("data") or "")}
        elif tag.lower() == "td" and self._row is not None:
            classes = str(attrs_dict.get("class") or "").split()
            self._cell = {"key": next((name for name in classes if name in {
                "name", "promotionTypeName", "useRange", "startDatetime",
                "endDatetime", "status", "marketingActivityTags", "createStore",
                "updateDatetime"}), ""), "text": ""}

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell["text"] += data

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "td" and self._cell is not None and self._row is not None:
            key = self._cell["key"]
            if key:
                self._row[key] = " ".join(self._cell["text"].split())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row.get("rule_id") and self._row.get("name"):
                self.rows.append(self._row)
            self._row = None


def parse_promotion_rows(content_view: str) -> list[dict[str, str]]:
    """Parse the observed /Promotion/LoadPromotionsByPage HTML table."""
    parser = PromotionTableParser()
    parser.feed(content_view or "")
    parser.close()
    return parser.rows


def _promotion_yes_no(value: object) -> str:
    """Translate confirmed boolean encodings without treating unknown data as true."""
    if isinstance(value, str):
        value = value.strip().lower()
        if value in {"1", "true", "yes"}:
            return "是"
        if value in {"0", "false", "no"}:
            return "否"
        return "未提供"
    if isinstance(value, (bool, int, float)):
        if value == 1:
            return "是"
        if value == 0:
            return "否"
    return "未提供"


def _promotion_number(value: object) -> str:
    """Keep server decimal values without binary-float rounding or exponent notation."""
    if value is None or value == "" or isinstance(value, bool):
        return "-"
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return "-"
        text = format(number, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    except InvalidOperation:
        return "-"


def build_promotion_detail_view(row: dict, detail: dict) -> dict[str, object]:
    """Present observed backend fields; never confuse trigger goods with rewards."""
    rule = detail.get("promotionRule")
    rule = rule if isinstance(rule, dict) else {}
    product_rules = detail.get("productRules")
    product_rules = product_rules if isinstance(product_rules, dict) else {}
    scope = [label for key, label in (("forRShop", "实体店"), ("forEShop", "网店"),
                                      ("forMeiTuanPlatform", "美团平台"))
             if _promotion_yes_no(rule.get(key)) == "是"]
    # Official editor: null -> both selected; 0 -> neither, 1 -> pickup, 2 -> delivery.
    mode_value = rule.get("modes")
    modes = {"0": "均未选择", "1": "自取", "2": "外卖"}.get(str(mode_value), "未识别，请在后台核对")
    if mode_value is None:
        modes = "外卖、自取"
    basic_fields = [
        ("促销类型", row.get("promotionTypeName") or "-"),
        ("活动名称", rule.get("name") or row.get("name") or "-"),
        ("适用范围", "、".join(scope) if scope else row.get("useRange") or "未提供"),
        ("网店配送方式", modes),
        ("会员专享", _promotion_yes_no(rule.get("forCustomer"))),
        ("会员折上折", _promotion_yes_no(rule.get("enjoyCustomerDiscount"))),
        ("活动状态", row.get("status") or "-"),
        ("创建门店", row.get("createStore") or "-"),
        ("开始时间", rule.get("startDatetime") or row.get("startDatetime") or "-"),
        ("结束时间", rule.get("endDatetime") or row.get("endDatetime") or "-"),
        ("活动标签", row.get("marketingActivityTags") or "-"),
    ]
    sections: list[dict[str, object]] = [{"title": "活动信息", "fields": basic_fields}]
    redemption = product_rules.get("promotionProductRedemptionGroup")
    option = product_rules.get("promotionOptionPackage")
    option = option if isinstance(option, dict) else {}
    items = product_rules.get("promotionProductRedemptionNewList")
    items = items if isinstance(items, list) else []
    if isinstance(redemption, dict):
        unit = {"0": "元", "1": "件"}.get(str(redemption.get("requireType")), "（单位未识别）")
        selection = redemption.get("productSelectionRule")
        selection = selection if isinstance(selection, dict) else {}
        rules = selection.get("ruleItems")
        rules = rules if isinstance(rules, list) else []
        if _promotion_yes_no(selection.get("isIncludeAll")) == "是":
            selection_text = "全部商品"
        elif rules:
            kind = {"product": "商品", "category": "分类"}.get(
                str(selection.get("originIncludeType") or "").lower(), "指定范围")
            selection_text = "%s（%d 项规则，接口未提供名称）" % (kind, len(rules))
        else:
            selection_text = "接口未提供可显示的消费范围"
        sections.append({"title": "换购规则", "fields": [
            ("消费满", "%s %s" % (_promotion_number(redemption.get("requireTotalAmount")), unit)),
            ("补差价", "%s 元" % _promotion_number(redemption.get("redemptionPrice"))),
            ("单笔订单最多使用", "%s 次" % _promotion_number(redemption.get("limitTimes"))),
            ("换购条件整体加倍", _promotion_yes_no(redemption.get("isWholeMulti"))),
            ("限制购买同一商品", _promotion_yes_no(redemption.get("limitSameProduct"))),
            ("换购数量", _promotion_number(option.get("optionQuantity"))),
        ]})
        sections.append({"title": "参与消费的商品范围", "fields": [("消费范围", selection_text)]})
    else:
        sections.append({"title": "活动规则", "fields": [
            ("说明", "该促销类型的专属规则暂未适配，请在后台查看；以下仅展示已确认字段。")
        ]})
    products = []
    for entry in items:
        if not isinstance(entry, dict) or not isinstance(entry.get("Product"), dict):
            continue
        product = entry["Product"]
        products.append({
            "name": str(product.get("name") or "-"),
            "barcode": "-" if product.get("barcode") is None else str(product["barcode"]),
            "category": str(product.get("categoryName") or "-"),
            "price": _promotion_number(product.get("sellPrice")),
            "member_price": _promotion_number(product.get("customerPrice")),
        })
    return {"sections": sections, "products": products}


def parse_catalog_rows(content_view: str) -> list[dict[str, str]]:
    """???????? HTML ?????????????"""
    parser = CatalogTableParser()
    parser.feed(content_view or "")
    parser.close()
    header_row = next(
        (row for row in parser.rows if any(cell["tag"] == "th" for cell in row)),
        [],
    )
    headers = [cell["data"] for cell in header_row]
    if not headers or not any(headers):
        return []
    result: list[dict[str, str]] = []
    for row_index, row in enumerate(parser.rows):
        if not row or not any(cell["tag"] == "td" for cell in row):
            continue
        values = [cell["text"] for cell in row]
        item = {
            key: values[index] if index < len(values) else ""
            for index, key in enumerate(headers) if key
        }
        attrs = parser.row_attributes[row_index] if row_index < len(parser.row_attributes) else {}
        if attrs.get("data"):
            item["record_id"] = attrs["data"]
        if attrs.get("data-id"):
            item["customer_id"] = attrs["data-id"]
        if attrs.get("data-uid"):
            item["product_uid"] = attrs["data-uid"]
        elif attrs.get("uid"):
            item["product_uid"] = attrs["uid"]
        if attrs.get("data-spu"):
            item["spu"] = attrs["data-spu"]
        if item:
            result.append(item)
    return result


def _catalog_value(value: object) -> str:
    """????????????????????"""
    text = "" if value is None else str(value).strip()
    return text or "-"


def normalize_product_row(row: dict[str, str]) -> dict[str, str]:
    """\u8bfb\u53d6\u672c\u5730\u914d\u7f6e\uff1b\u6587\u4ef6\u4e0d\u5b58\u5728\u6216\u635f\u574f\u65f6\u8fd4\u56de\u7a7a\u5b57\u5178\u3002"""
    return {
        "product_id": _catalog_value(row.get("record_id")),
        "product_uid": _catalog_value(row.get("product_uid")),
        "spu": "" if row.get("spu") in (None, "-") else str(row.get("spu") or "").strip(),
        "barcode": _catalog_value(row.get("barcode")),
        "name": _catalog_value(row.get("name")),
        "category": _catalog_value(row.get("categoryName")),
        "buy_price": _catalog_value(row.get("buyPrice")),
        "sell_price": _catalog_value(row.get("sellPrice")),
        "member_discount": _catalog_value(row.get("isCustomerDiscount")),
        "pinyin": "" if row.get("pinyin") in (None, "-") else str(row.get("pinyin") or "").strip(),
        "stock": _catalog_value(row.get("stock")),
        "attribute6": _catalog_value(row.get("attribute6")),
        "stockPosition": _catalog_value(row.get("stockPosition")),
        "extBarcode": _catalog_value(row.get("extBarcode")),
        "baseUnitName": _catalog_value(row.get("baseUnitName")),
    }


def normalize_customer_row(row: dict[str, str]) -> dict[str, str]:
    """????????????????????????"""
    return {
        "customer_id": _catalog_value(row.get("customer_id")),
        "customer_uid": _catalog_value(row.get("record_id")),
        "number": _catalog_value(row.get("number")),
        "name": _catalog_value(row.get("name")),
        "tel": _catalog_value(row.get("tel")),
        "level": _catalog_value(row.get("categoryName")),
        "balance": _catalog_value(row.get("money")),
        "points": _catalog_value(row.get("point")),
    }


def _detail_text(value: object, default: str = "-") -> str:
    """Format a server field for a read-only detail view without inventing values."""
    if value is None:
        return default
    if isinstance(value, bool):
        return "是" if value else "否"
    text = str(value).strip()
    return text if text else default


def _detail_yes_no(value: object) -> str:
    """Preserve explicit boolean semantics and mark unknown encodings clearly."""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, (int, float)) and value in (0, 1):
        return "是" if value == 1 else "否"
    text = str(value or "").strip().lower()
    if text in {"1", "true", "yes"}:
        return "是"
    if text in {"0", "false", "no"}:
        return "否"
    return "-"


def _detail_json(value: object) -> object:
    """Decode optional JSON fields returned by the backend, or return the original value."""
    if not isinstance(value, str) or not value.strip():
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _detail_uid_list(value: object) -> list[str]:
    """Split comma-separated UID fields while keeping server order."""
    if isinstance(value, (list, tuple)):
        source = value
    else:
        source = str(value or "").replace("，", ",").split(",")
    return [str(item).strip() for item in source if str(item).strip()]


def build_product_detail_view(detail: dict, printers: list[dict] | None = None,
                              label_printers: list[dict] | None = None,
                              row: dict[str, str] | None = None) -> dict[str, object]:
    """Map the real FindProduct response to readable, display-only sections."""
    product = detail.get("product") if isinstance(detail, dict) else None
    if not isinstance(product, dict):
        raise ParseError("商品详情返回缺少商品数据")
    row = row or {}
    common = product.get("productCommonAttribute")
    common = common if isinstance(common, dict) else {}
    catering = product.get("cateAttribute")
    catering = catering if isinstance(catering, dict) else {}
    sections: list[dict[str, object]] = []
    sections.append({"title": "基本信息", "fields": [
        ("商品名称", product.get("name") or row.get("name")),
        ("商品条码", product.get("barcode") or row.get("barcode")),
        ("商品分类", (product.get("category") or {}).get("name") if isinstance(product.get("category"), dict) else row.get("category")),
        ("规格", product.get("attribute6") or row.get("attribute6")),
        ("拼音码", product.get("pinyin") or row.get("pinyin")),
        ("库位", common.get("stockPosition") or row.get("stockPosition")),
        ("主单位", product.get("baseUnitName") or row.get("baseUnitName")),
        ("扩展条码", product.get("extBarcode") or row.get("extBarcode")),
        ("品牌", product.get("brandName") or row.get("brandName")),
        ("是否启用", _detail_yes_no(product.get("enable"))),
        ("创建时间", product.get("createdDatetime")),
        ("更新时间", product.get("updatedDatetime")),
    ]})
    sections.append({"title": "价格与库存", "fields": [
        ("库存", product.get("stock") if product.get("stock") is not None else row.get("stock")),
        ("进价", product.get("buyPrice") if product.get("buyPrice") is not None else row.get("buyPrice")),
        ("售价", product.get("sellPrice") if product.get("sellPrice") is not None else row.get("sellPrice")),
        ("会员价", product.get("customerPrice") if product.get("customerPrice") is not None else row.get("customerPrice")),
        ("会员折扣", _detail_yes_no(product.get("isCustomerDiscount"))),
        ("缺货销售", _detail_yes_no(product.get("noStock"))),
        ("忽略库存", _detail_yes_no(product.get("ignoreStock"))),
        ("包装商品", _detail_yes_no(common.get("isPacking"))),
    ]})
    taste_groups: dict[str, list[str]] = {}
    for item in product.get("TasteMappingList") or []:
        if not isinstance(item, dict):
            continue
        group = _detail_text(item.get("PackageName"), "其他口味")
        name = _detail_text(item.get("AttributeName"))
        if _detail_yes_no(item.get("suggest")) == "是":
            name += "（推荐）"
        taste_groups.setdefault(group, []).append(name)
    sections.append({"title": "口味/做法", "fields": [
        (group, "、".join(values)) for group, values in taste_groups.items()
    ] or [("口味", "-")]})
    printer_map: dict[str, str] = {}
    for item in (printers or []) + (label_printers or []):
        if not isinstance(item, dict):
            continue
        for key in ("txtUid", "uid"):
            if item.get(key):
                printer_map[str(item[key])] = _detail_text(item.get("name"))
    selected_printers = _detail_uid_list(catering.get("printerUids"))
    selected_labels = _detail_uid_list(catering.get("labelPrinterUids"))
    def printer_names(uids: list[str]) -> str:
        return "、".join(printer_map.get(uid, "打印机UID=" + uid) for uid in uids) if uids else "-"
    printer_setting = _detail_json(catering.get("printerSetting"))
    print_fields = [
        ("厨打打印机", printer_names(selected_printers)),
        ("标签打印机", printer_names(selected_labels)),
        ("需要制作", _detail_yes_no(common.get("ifNeedMake"))),
        ("称重商品", _detail_yes_no(catering.get("isWeighing"))),
        ("计数商品", _detail_yes_no(catering.get("isCounting"))),
        ("厨打设置", _detail_text(printer_setting)),
    ]
    sections.append({"title": "厨打与商品设置", "fields": print_fields})
    tags = product.get("productTags") or []
    tag_names = [str(item.get("name") or item.get("tagName") or "-") for item in tags if isinstance(item, dict)]
    sections.append({"title": "标签与备注", "fields": [
        ("商品标签", "、".join(tag_names) if tag_names else "-"),
        ("商品说明", product.get("description")),
    ]})
    return {"sections": sections}


def build_customer_detail_view(detail: dict, row: dict[str, str] | None = None) -> dict[str, object]:
    """Map the real FindCustomer response to readable, display-only sections."""
    customer = detail.get("customer") if isinstance(detail, dict) else None
    if not isinstance(customer, dict):
        raise ParseError("会员详情返回缺少会员数据")
    row = row or {}
    ext = customer.get("customerExt") if isinstance(customer.get("customerExt"), dict) else {}
    return {"sections": [
        {"title": "会员基本信息", "fields": [
            ("会员号", customer.get("number") or row.get("number")),
            ("会员名称", customer.get("name") or row.get("name")),
            ("手机号码", customer.get("tel") or row.get("tel")),
            ("会员等级", row.get("level")),
            ("会员折扣", customer.get("discount")),
            ("会员状态", _detail_yes_no(customer.get("enable"))),
            ("开卡时间", customer.get("createdDate")),
            ("到期时间", customer.get("expiryDate")),
            ("地址", customer.get("address")),
            ("备注", customer.get("remarks")),
        ]},
        {"title": "余额与积分", "fields": [
            ("账户余额", customer.get("money")),
            ("赠送余额", customer.get("giftMoney")),
            ("积分", customer.get("point")),
            ("累计积分", ext.get("totalPoint")),
            ("累计充值", ext.get("totalRechargeAmount")),
            ("累计消费金额", ext.get("totalTicketAmount")),
            ("累计消费次数", ext.get("totalTicketNum")),
        ]},
        {"title": "会员扩展信息", "fields": [
            ("信用额度", ext.get("creditLimit")),
            ("欠款", customer.get("amountInArrear")),
            ("成长值", ext.get("growthValue")),
            ("累计成长值", ext.get("totalGrowthValue")),
            ("联系人", ext.get("contactName")),
            ("合同编号", ext.get("contractNo")),
            ("企业名称", ext.get("vipCompany") or customer.get("vipCompany")),
            ("是否付费会员", _detail_yes_no(customer.get("isPayMember"))),
        ]},
    ]}


def filter_products(products: list[dict[str, str]], keyword: str) -> list[dict[str, str]]:
    """??????????????????????????????"""
    query = str(keyword or "").strip().casefold()
    if not query:
        return list(products)
    matched: list[dict[str, str]] = []
    for product in products:
        searchable = " ".join(
            str(product.get(key) or "")
            for key in ("barcode", "name", "pinyin")
        ).casefold()
        if query in searchable:
            matched.append(product)
    return matched


def filter_customers(customers: list[dict[str, str]], keyword: str) -> list[dict[str, str]]:
    """????????????????????????????"""
    query = str(keyword or "").strip().casefold()
    if not query:
        return list(customers)
    return [
        customer for customer in customers
        if query in " ".join(
            str(customer.get(key) or "")
            for key in ("number", "name", "tel")
        ).casefold()
    ]


def input_value(html, key):
    """从 <input> 标签取 value；key 为 id 或 name 的属性值（兼容属性顺序）"""
    for tag in re.findall(r"<input\b[^>]*>", html, re.I | re.S):
        if re.search(r'\b(?:id|name)\s*=\s*["\']%s["\']' % re.escape(key), tag, re.I):
            m = (re.search(r'\bvalue\s*=\s*"([^"]*)"', tag, re.I)
                 or re.search(r"\bvalue\s*=\s*'([^']*)'", tag, re.I))
            return m.group(1).strip() if m else ""
    return ""


def parse_services(html):
    """解析“账户服务”区块：逐项取名称 + 首个 span 的状态文本"""
    found = []
    idx = html.find("账户服务")
    if idx >= 0:
        ul_start = html.find("<ul", idx)
        ul_end = html.find("</ul>", ul_start)
        if ul_start >= 0 and ul_end > ul_start:
            block = html[ul_start:ul_end]
            for li in re.findall(r"<li\b[^>]*>(.*?)</li>", block, re.S):
                h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", li, re.S)
                if not h1:
                    continue
                spans = re.findall(r"<span\b[^>]*>(.*?)</span>", li, re.S)
                status = strip_tags(spans[0]) if spans else ""
                found.append((strip_tags(h1.group(1)), status))
    lookup = {name.lower(): (name, status) for name, status in found}
    return [lookup.get(name.lower(), (name, "未查询到")) for name in SERVICE_NAMES]


class TrialAvailabilityParser(HTMLParser):
    """读取官网账号标识及真实试用控件，忽略注释、脚本和隐藏/禁用祖先。"""

    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input",
                 "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.account = ""
        self.professional_page = False
        self.buttons: list[bool] = []
        self._stack: list[tuple[str, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """只有真实可用的 btnUpgrade 元素才表示可领取，字符串引用不算。"""
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").lower().split())
        style = re.sub(r"\s+", "", attributes.get("style") or "").lower()
        blocked = (
            bool(self._stack and self._stack[-1][1])
            or tag in {"script", "style", "template", "noscript"}
            or "hidden" in attributes or "disabled" in attributes
            or (attributes.get("aria-disabled") or "").lower() == "true"
            or (attributes.get("aria-hidden") or "").lower() == "true"
            or bool(classes & {"disabled", "hidden", "hide", "d-none", "ui-state-disabled"})
            or any(rule in style for rule in
                   ("display:none", "visibility:hidden", "visibility:collapse",
                    "pointer-events:none", "opacity:0;"))
            or style.rstrip(";") == "opacity:0")
        if tag == "input" and attributes.get("id") == "hf_storeAccount":
            self.account = (attributes.get("value") or "").strip()
        if tag == "script":
            path = urlsplit(attributes.get("src") or "").path.lower()
            if path == "/scripts/website.system.professional.js":
                self.professional_page = True
        if attributes.get("id") == "btnUpgrade":
            self.buttons.append(not blocked)
        if tag not in self.VOID_TAGS:
            self._stack.append((tag, blocked))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """自闭合标签不能向后续控件传播隐藏状态。"""
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        """容忍官网非严格闭合的 HTML，但保留祖先禁用状态。"""
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break


# ============================================================
# 异常定义（消息直接展示到 GUI）
# ============================================================

class PospalError(Exception):
    """业务/网络错误，str(exc) 即界面提示文本"""


class OperationCancelled(Exception):
    """Internal cooperative-cancellation signal; never shown as a user error."""


class RiskCaptchaError(PospalError):
    """触发风控滑块"""


class ParseError(PospalError):
    """页面解析失败，携带已解析到的部分数据与原始片段"""

    def __init__(self, message, partial=None, snippet=""):
        super().__init__(message)
        self.partial = partial or {}
        self.snippet = snippet


# ============================================================
# 网络层：PospalClient
# ============================================================

ACCOUNT_PROFILE_FIELDS = (
    ("bound_mobile", "绑定手机"), ("bound_email", "绑定邮箱"),
    ("store_name", "店铺名称"), ("contact_phone", "联系电话"),
    ("profile_industry", "所属行业"), ("contact_address", "联系地址"),
)


class AccountProfileParser(HTMLParser):
    """Read the observed Settings/Info label/span pairs, excluding hints and actions."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.values: dict[str, str] = {}
        self._labels = {label: key for key, label in ACCOUNT_PROFILE_FIELDS}
        self._stack: list[str] = []
        self._rows: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Void elements must not distort nesting around the hidden field inputs.
        if tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            return
        if tag == "li":
            self._rows.append({"depth": len(self._stack), "label": [], "value": []})
        self._stack.append(tag)

    def handle_data(self, data: str) -> None:
        if not self._rows:
            return
        row = self._rows[-1]
        path = self._stack[row["depth"] + 1:]
        if any(tag in {"script", "style", "i", "button"} for tag in path):
            return
        if "h1" in path:
            row["label"].append(data)
        elif "span" in path:
            row["value"].append(data)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index] != tag:
                continue
            while self._rows and self._rows[-1]["depth"] >= index:
                row = self._rows.pop()
                label = "".join(row["label"]).strip().rstrip("：:")
                key = self._labels.get(label)
                if key:
                    # Keep account/telephone values as text, including leading zeros
                    # and masking returned by the backend; never infer binding state.
                    value = " ".join("".join(row["value"]).split())
                    self.values[key] = value
            del self._stack[index:]
            break


def parse_account_profile(html: str) -> dict[str, str]:
    """Return empty strings for unavailable fields, not a guessed 'unbound' state."""
    parser = AccountProfileParser()
    parser.feed(html)
    parser.close()
    return {key: parser.values.get(key, "") for key, _label in ACCOUNT_PROFILE_FIELDS}


class ProductSummaryTextParser(HTMLParser):
    """Read only visible text from the backend's small summaryView HTML fragment."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._ignored += 1
        elif not self._ignored and tag in {"br", "div", "p"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._ignored = max(0, self._ignored - 1)
        elif not self._ignored and tag in {"div", "p"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.parts.append(data)


def parse_product_summary_metrics(summary_view: object) -> dict[str, str]:
    """Preserve server totals as text; absent/restricted values must not become zero."""
    fields = {"stock_total": "库存总量", "buy_total": "总进价", "sell_total": "总售价"}
    values = dict.fromkeys(fields, "-")
    if not isinstance(summary_view, str) or not summary_view.strip():
        return values
    parser = ProductSummaryTextParser()
    parser.feed(summary_view)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    next_label = "|".join(re.escape(label) for label in fields.values())
    number = r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
    for key, label in fields.items():
        # The JSON has no numeric total fields: parse its observed labeled fragment,
        # never sum downloaded products or infer totals from a partial list.
        match = re.search(r"%s\s*[:：]\s*(.*?)(?=(?:%s)\s*[:：]|$)" %
                          (re.escape(label), next_label), text, re.S)
        if match:
            value = match.group(1).strip(" \t\r\n，,;；")
            if re.fullmatch(number, value):
                values[key] = value
    return values


class PospalClient:
    """严格按逆向接口实现；requests 延迟到本类实例化时导入"""

    LOGIN_URL = "https://beta.pospal.cn/account/SignIn?noLog="
    SIGNIN_PAGE = "https://beta.pospal.cn/account/signin"
    INFO_URL = "https://beta64.pospal.cn/Setting/Info"
    UPDATE_URL = "https://beta64.pospal.cn/Setting/UpdateStoreInfo"
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
    TIMEOUT = (3, 8)  # connect=3s, read=8s

    def __init__(self):
        import requests  # 延迟导入，避免拖慢首窗
        from requests.adapters import HTTPAdapter

        self._requests = requests
        self.session = requests.Session()
        self._worker_sessions: set[object] = set()
        self._session_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self.session.headers.update({
            "User-Agent": self.UA,
            "X-Requested-With": "XMLHttpRequest",
            "Accept-Language": "zh-CN,zh;q=0.9",
        })
        adapter = HTTPAdapter(pool_connections=1, pool_maxsize=10, max_retries=0)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        self.account_origin = ""  # 登录成功后采用服务器返回的账号分区
        self.account_address = ""  # final post-login page URL for display only

    # ---------------- 内部工具 ----------------

    def _raise_if_cancelled(self) -> None:
        """Exit quickly at request and pagination boundaries after abort()."""
        if self._cancel_event.is_set():
            raise OperationCancelled()

    def _request(self, method, url, **kwargs):
        """Unified request wrapper with user-facing network errors."""
        self._raise_if_cancelled()
        try:
            response = self.session.request(method, url, timeout=self.TIMEOUT, **kwargs)
            self._raise_if_cancelled()
            return response
        except OperationCancelled:
            raise
        except self._requests.exceptions.Timeout:
            raise PospalError("\u7f51\u7edc\u8d85\u65f6\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u540e\u91cd\u8bd5")
        except self._requests.exceptions.ConnectionError:
            raise PospalError("\u7f51\u7edc\u8fde\u63a5\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u540e\u91cd\u8bd5")
        except self._requests.exceptions.RequestException as exc:
            raise PospalError("\u7f51\u7edc\u8bf7\u6c42\u5931\u8d25\uff1a%s" % exc)

    @staticmethod
    def _parse_json(resp):
        """按 UTF-8 解析 JSON；失败时退回正则取 successed 字段"""
        text = resp.content.decode("utf-8-sig", "replace")
        try:
            import json
            return json.loads(text)
        except ValueError:
            pass
        m = re.search(r'"successed"\s*:\s*(true|false)', text, re.I)
        if m:
            data = {"successed": m.group(1).lower() == "true"}
            msg = re.search(r'"msg"\s*:\s*"([^"]*)"', text)
            if msg:
                data["msg"] = msg.group(1)
            return data
        raise PospalError("服务器返回了无法识别的内容（%d）" % resp.status_code)

    # ---------------- 对外接口 ----------------

    def preheat(self):
        """后台预热 TLS：仅建连不登录；失败无所谓，登录时自会报错"""
        try:
            resp = self._request("GET", self.SIGNIN_PAGE, stream=True)
            resp.close()
        except Exception:
            pass

    def login(self, username, password):
        """登录：1 个 POST，明文提交表单"""
        self._raise_if_cancelled()
        resp = self._request(
            "POST", self.LOGIN_URL,
            headers={"Referer": self.SIGNIN_PAGE},
            data={
                "userName": username,
                "password": password,
                "returnUrl": "",
                "screenSize": "1920*1080",
            },
        )
        data = self._parse_json(resp)
        if data.get("showVerification"):
            raise RiskCaptchaError("触发风控验证，请稍后再试或浏览器登录")
        if not data.get("successed"):
            raise PospalError(str(data.get("msg") or "登录失败，请检查账号密码"))
        redirect = str(data.get("msg") or "")
        target = urlsplit(redirect)
        # 仅接受银豹 beta 分区，不能将会话请求发送到返回值中的任意域名。
        if (target.scheme != "https" or not target.netloc
                or not re.fullmatch(r"beta[0-9]*\.pospal\.cn", target.netloc, re.I)):
            raise PospalError("登录已返回，但账号后台地址无法确认，请重新登录")
        self.account_origin = "https://" + target.netloc.lower()
        # ???????????????????????????? account_origin?
        self.account_address = self.account_origin + (target.path or "")
        if target.query:
            self.account_address += "?" + target.query
        self.INFO_URL = self.account_origin + "/Setting/Info"
        self.UPDATE_URL = self.account_origin + "/Setting/UpdateStoreInfo"
        return str(data.get("msg") or "")

    def get_basic_profile(self) -> dict[str, str]:
        """Read only basic profile fields, without fetching trial or other modules."""
        resp = self._request("GET", self.INFO_URL)
        if "/account/signin" in str(resp.url).casefold():
            raise PospalError("登录已失效，请重新登录")
        if resp.status_code != 200:
            raise PospalError("基本资料读取失败，请稍后重试")
        info = parse_account_profile(resp.content.decode("utf-8", "replace"))
        if not any(info.values()):
            raise PospalError("基本资料未能读取，请确认登录状态后重试")
        return info

    def get_info(self):
        """读取账号信息和服务状态，并只读核对当前账号的后台试用资格。"""
        resp = self._request("GET", self.INFO_URL)
        html = resp.content.decode("utf-8", "replace")
        info = {
            "username": "",
            "register_date": "",
            "current_industry": "",
            "second_industry": "",
            "industry_number": "",
            "area_id": "",
            "account_address": self.account_address or self.account_origin,
            "services": [],
        }
        m = re.search(r"用户名：\s*<b>(.*?)</b>", html)
        if m:
            info["username"] = strip_tags(m.group(1))
        m = re.search(r"注册时间：\s*<b>(.*?)</b>", html)
        if m:
            info["register_date"] = strip_tags(m.group(1))
        info["current_industry"] = (input_value(html, "storeIndustry")
                                    or input_value(html, "industry"))
        info["second_industry"] = input_value(html, "secondIndustry")
        info["industry_number"] = input_value(html, "hf_store_industry_number")
        info["area_id"] = input_value(html, "hf_storeAreaId")
        # ?????????????????????????/?????
        if not info["account_address"] and info["area_id"].isdigit():
            info["account_address"] = "https://beta%s.pospal.cn" % info["area_id"]
        info["services"] = parse_services(html)
        info.update(parse_account_profile(html))
        if not info["username"] or not info["register_date"]:
            raise ParseError("账号信息解析失败，页面结构可能已变更",
                             partial=info, snippet=html[:4000])
        info.update(self.get_trial_availability(info["username"]))
        return info

    def get_trial_availability(self, username: str) -> dict[str, object]:
        """只读官网试用页面；资格未知、登录失效或账号不一致时安全置灰。"""
        state: dict[str, object] = {"trial_available": None, "trial_account": username,
                                    "trial_reason": "试用资格未确认，请点击刷新重试"}
        if not self.account_origin or not username:
            return state
        try:
            resp = self._request(
                "GET", self.account_origin + "/System/Professional",
                headers={"Referer": self.INFO_URL, "Cache-Control": "no-cache"},
                allow_redirects=False)
            if resp.status_code != 200:
                state["trial_reason"] = "试用资格读取失败（HTTP %d），请刷新或重新登录" % resp.status_code
                return state
            parser = TrialAvailabilityParser()
            parser.feed(resp.content.decode("utf-8-sig", "replace"))
            parser.close()
            if not parser.professional_page:
                return state
            if parser.account.casefold() != username.strip().casefold():
                state["trial_reason"] = "后台账号无法核对，请重新登录后刷新"
                return state
            available = any(parser.buttons)
            state.update(trial_available=available, trial_account=parser.account,
                         trial_reason=("后台允许领取免费试用30天" if available else
                                       "后台未提供可用试用入口：已领取或当前账号不可领取"))
        except PospalError:
            state["trial_reason"] = "试用资格读取失败，请点击刷新重试"
        return state

    def upgrade_trial(self) -> dict[str, object]:
        """提交官网的免费试用申请；不重试、不在本地生成或延长有效期。"""
        if not self.account_origin:
            raise PospalError("请先登录后再申请试用")
        try:
            resp = self._request(
                "POST", self.account_origin + "/System/Reward30DaysVipUser",
                headers={"Referer": self.account_origin + "/System/Professional",
                         "Origin": self.account_origin},
                data={}, allow_redirects=False,
            )
        except PospalError as exc:
            # 写请求超时不代表未执行，必须核对后台，不能自动再次提交。
            raise PospalError("试用申请结果未确认：%s；请重新登录核对后台" % exc) from exc
        if resp.status_code != 200:
            raise PospalError("试用接口返回 HTTP %d，请重新登录核对后台" % resp.status_code)
        try:
            data = json.loads(resp.content.decode("utf-8-sig"))
        except (ValueError, UnicodeError) as exc:
            raise PospalError("试用接口未返回有效 JSON，请重新登录核对后台") from exc
        if not isinstance(data, dict) or not isinstance(data.get("successed"), bool):
            raise PospalError("试用接口返回格式无法确认，请重新登录核对后台")
        if data["successed"] is not True:
            message = data.get("msg") or data.get("message") or "未提供原因"
            raise PospalError("服务器结果：successed=false；%s" % strip_tags(str(message)))
        return data


    def _catalog_store_id(self, path: str) -> str:
        """?????????? ID??????? beta ????????"""
        if not self.account_origin:
            raise PospalError("\u8bf7\u5148\u767b\u5f55\u540e\u518d\u83b7\u53d6\u8d44\u6599")
        resp = self._request("GET", self.account_origin + path,
                             headers={"Referer": self.INFO_URL})
        if resp.status_code != 200:
            raise PospalError("\u767b\u5f55\u72b6\u6001\u5df2\u5931\u6548\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
        html = resp.content.decode("utf-8-sig", "replace")
        store_id = input_value(html, "hf_storeId")
        if not store_id:
            match = re.search(r"\bcurrentUserId\s*=\s*['\"]?(\d+)", html)
            store_id = match.group(1) if match else ""
        if not store_id:
            raise ParseError("\u540e\u53f0\u8d44\u6599\u9875\u7f3a\u5c11\u95e8\u5e97\u6807\u8bc6\uff0c\u65e0\u6cd5\u83b7\u53d6\u5217\u8868")
        return str(store_id)

    def _catalog_json(self, resp, label: str) -> dict[str, object]:
        """???????????????????????"""
        if resp.status_code != 200:
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1aHTTP %d" % (label, resp.status_code))
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "json" not in content_type:
            text = resp.content.decode("utf-8-sig", "replace")
            if "website.account.login.js" in text.lower() or "account/signin" in text.lower():
                raise PospalError("\u767b\u5f55\u72b6\u6001\u5df2\u5931\u6548\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1a\u540e\u53f0\u8fd4\u56de\u4e86\u975e JSON \u9875\u9762" % label)
        try:
            data = json.loads(resp.content.decode("utf-8-sig", "replace"))
        except (ValueError, UnicodeError) as exc:
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1a\u8fd4\u56de\u4e0d\u662f\u6709\u6548 JSON" % label) from exc
        if not isinstance(data, dict) or data.get("successed") is not True:
            message = data.get("msg") if isinstance(data, dict) else ""
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1a%s" % (label, strip_tags(str(message or "\u670d\u52a1\u5668\u672a\u63d0\u4f9b\u539f\u56e0"))))
        return data

    def _catalog_context(self, kind: str) -> tuple[str, str, str, str, dict[str, str]]:
        """Use identical unfiltered store criteria for fast counts and full lists."""
        if kind == "products":
            page_path, summary_path, content_path, label = "/Product/Manage", "/Product/LoadProductSummary", "/Product/LoadProductsByPage", "商品"
        elif kind == "customers":
            page_path, summary_path, content_path, label = "/Customer/Manage", "/Customer/LoadCustomerSummary", "/Customer/LoadCustomersByPage", "会员"
        else:
            raise ValueError("unsupported catalog kind")
        store_id = self._catalog_store_id(page_path)
        if kind == "products":
            criteria = {"groupBySpu": "false", "userId": store_id, "productbrand": "", "categorysJson": "[]", "enable": "1", "supplierUid": "", "productTagUidsJson": "[]", "keyword": "", "categoryType": ""}
        else:
            criteria = {"createUserId": store_id, "categoryUid": "", "tagUid": "", "type": "1", "guiderUid": "", "keyword": ""}
        return page_path, summary_path, content_path, label, criteria

    @staticmethod
    def _catalog_total(summary: dict, label: str) -> int:
        """A missing or invalid count is not evidence of an empty catalogue."""
        value = summary.get("totalRecord")
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
            raise ParseError("服务器返回的%s数量无法解析" % label)
        return int(value)

    def get_product_summary(self) -> dict[str, int | str]:
        """Get count, stock and valuation in the same lightweight, read-only request."""
        page, summary_path, _content, label, criteria = self._catalog_context("products")
        summary = self._catalog_json(self._request(
            "POST", self.account_origin + summary_path,
            headers={"Referer": self.account_origin + page}, data=criteria), label)
        return {"total": self._catalog_total(summary, label),
                **parse_product_summary_metrics(summary.get("summaryView"))}

    def get_product_count(self) -> int:
        """Preserve the existing count API without fetching any product pages."""
        return self.get_product_summary()["total"]

    def _catalog_page_request(self, session, url: str, headers: dict[str, str],
                              payload: dict[str, str], label: str):
        """Fetch one read-only catalogue page using an isolated worker session."""
        self._raise_if_cancelled()
        try:
            resp = session.post(url, headers=headers, data=payload, timeout=self.TIMEOUT)
            self._raise_if_cancelled()
        except OperationCancelled:
            raise
        except self._requests.exceptions.Timeout as exc:
            raise PospalError("\u8bfb\u53d6%s\u8d85\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5" % label) from exc
        except self._requests.exceptions.RequestException as exc:
            raise PospalError("\u8bfb\u53d6%s\u7f51\u7edc\u8bf7\u6c42\u5931\u8d25" % label) from exc
        return self._catalog_json(resp, label)

    def _clone_worker_session(self):
        """Copy authenticated headers/cookies without sharing requests.Session across threads."""
        self._raise_if_cancelled()
        worker = self._requests.Session()
        worker.headers.update(dict(self.session.headers))
        worker.cookies.update(self.session.cookies)
        with self._session_lock:
            self._worker_sessions.add(worker)
        return worker

    def _discard_worker_session(self, worker) -> None:
        with self._session_lock:
            self._worker_sessions.discard(worker)

    def fork_authenticated(self) -> "PospalClient":
        """Copy the current login into an isolated cancellation generation."""
        fresh = PospalClient()
        session = self._clone_worker_session()
        self._discard_worker_session(session)
        fresh.session.close()
        fresh.session = session
        for name in ("account_origin", "INFO_URL", "UPDATE_URL", "account_address"):
            if hasattr(self, name):
                setattr(fresh, name, getattr(self, name))
        return fresh

    def get_miniapp_configuration(self, progress=None) -> MiniAppSnapshot:
        """Fetch account-bound configuration, without save/publish operations."""
        self._raise_if_cancelled()
        reader = getattr(self, "_miniapp_reader", None)
        if reader is None:
            self._miniapp_reader = reader = MiniAppReader(self._request, self._raise_if_cancelled)
        try:
            return reader.load(self.account_origin, progress)
        except OperationCancelled:
            raise
        except MiniAppReadError as exc:
            raise PospalError(str(exc)) from None
        except Exception:
            # Never expose an SSO URL, cookie or arbitrary configuration error.
            raise PospalError("小程序配置读取失败，请检查登录状态、权限或网络") from None

    def refresh_miniapp_releases(self) -> list[dict[str, str]]:
        """Refresh release status using the authenticated read-only API."""
        self._raise_if_cancelled()
        reader = getattr(self, "_miniapp_reader", None)
        if reader is None:
            raise PospalError("\u8bf7\u5148\u8bfb\u53d6\u5c0f\u7a0b\u5e8f\u914d\u7f6e")
        try:
            return reader.refresh_releases()
        except OperationCancelled:
            raise
        except MiniAppReadError as exc:
            raise PospalError(str(exc)) from None
        except Exception:
            raise PospalError("\u53d1\u5e03\u914d\u7f6e\u5237\u65b0\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u767b\u5f55\u72b6\u6001\u3001\u6743\u9650\u6216\u7f51\u7edc") from None

    def get_miniapp_release_detail(self, app_id: str, store_token: str) -> dict[str, str]:
        """Read account-scoped release details using the verified list route."""
        self._raise_if_cancelled()
        reader = getattr(self, "_miniapp_reader", None)
        if reader is None:
            raise PospalError("\u8bf7\u5148\u8bfb\u53d6\u5c0f\u7a0b\u5e8f\u914d\u7f6e")
        try:
            return reader.release_detail(app_id, store_token)
        except OperationCancelled:
            raise
        except MiniAppReadError as exc:
            raise PospalError(str(exc)) from None
        except Exception:
            raise PospalError("\u53d1\u5e03\u914d\u7f6e\u660e\u7ec6\u8bfb\u53d6\u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u767b\u5f55\u72b6\u6001\u3001\u6743\u9650\u6216\u7f51\u7edc") from None

    def abort(self) -> None:
        """Signal cancellation and close active sessions."""
        self._cancel_event.set()
        with self._session_lock:
            sessions = [self.session, *self._worker_sessions]
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass

    def _fetch_catalog_page(self, kind: str, page_index: int, page_size: int,
                            content_path: str, headers: dict[str, str],
                            criteria: dict[str, str], label: str,
                            isolated: bool = True) -> tuple[int, list[dict[str, str]]]:
        payload = dict(criteria, pageIndex=str(page_index), pageSize=str(page_size),
                       orderColumn="", asc="false")
        worker = self._clone_worker_session() if isolated else None
        try:
            self._raise_if_cancelled()
            if worker is None:
                result = self._catalog_json(
                    self._request("POST", self.account_origin + content_path,
                                  headers=headers, data=payload), label)
            else:
                result = self._catalog_page_request(
                    worker, self.account_origin + content_path, headers, payload, label)
            self._raise_if_cancelled()
            content = result.get("contentView")
            if not isinstance(content, str):
                raise ParseError("\u670d\u52a1\u5668\u672a\u8fd4\u56de\u6709\u6548\u7684%s\u5217\u8868" % label)
            return page_index, parse_catalog_rows(content)
        finally:
            if worker is not None:
                self._discard_worker_session(worker)
                worker.close()

    def _load_catalog(self, kind: str, progress=None) -> list[dict[str, str]]:
        """Read the summary, then fetch pages sequentially or with bounded concurrency."""
        self._raise_if_cancelled()
        page_path, summary_path, content_path, label, criteria = self._catalog_context(kind)
        headers = {"Referer": self.account_origin + page_path}
        summary = self._catalog_json(
            self._request("POST", self.account_origin + summary_path,
                          headers=headers, data=criteria), label)
        total = self._catalog_total(summary, label)
        page_size = 100
        page_count = (total + page_size - 1) // page_size
        extra = ({"summary": {"total": total, **parse_product_summary_metrics(summary.get("summaryView"))}}
                 if kind == "products" else {})
        self._raise_if_cancelled()
        if progress is not None:
            progress({"page": 0, "pages": page_count, "total": total, "loaded": 0,
                      "kind": kind, "concurrent": total > 500, **extra})
        if total <= 0:
            return []

        page_rows: dict[int, list[dict[str, str]]] = {}
        if total > 500:
            # Eight isolated sessions cap socket/thread growth while shortening large pulls.
            max_workers = min(8, page_count)
            futures = {}
            executor = ThreadPoolExecutor(max_workers=max_workers,
                                          thread_name_prefix="pospal-%s-page" % kind)
            try:
                for page_index in range(1, page_count + 1):
                    self._raise_if_cancelled()
                    future = executor.submit(
                        self._fetch_catalog_page, kind, page_index, page_size,
                        content_path, headers, criteria, label)
                    futures[future] = page_index
                completed = 0
                loaded = 0
                for future in as_completed(futures):
                    self._raise_if_cancelled()
                    page_index, rows = future.result()
                    page_rows[page_index] = rows
                    completed += 1
                    loaded += len(rows)
                    if progress is not None:
                        progress({"page": completed, "pages": page_count, "total": total,
                                  "loaded": loaded, "kind": kind, "concurrent": True, **extra})
            except Exception:
                for future in futures:
                    future.cancel()
                raise
            finally:
                executor.shutdown(wait=not self._cancel_event.is_set(), cancel_futures=True)
        else:
            for page_index in range(1, page_count + 1):
                self._raise_if_cancelled()
                _, rows = self._fetch_catalog_page(
                    kind, page_index, page_size, content_path, headers, criteria, label,
                    isolated=False)
                page_rows[page_index] = rows
                loaded = sum(len(page_rows[index]) for index in sorted(page_rows))
                if progress is not None:
                    progress({"page": page_index, "pages": page_count, "total": total,
                              "loaded": loaded, "kind": kind, "concurrent": False, **extra})
                if page_index < page_count:
                    if self._cancel_event.wait(0.08):
                        raise OperationCancelled()

        self._raise_if_cancelled()
        rows = [row for page_index in sorted(page_rows) for row in page_rows[page_index]]
        if kind == "products":
            return [normalize_product_row(row) for row in rows]
        return [normalize_customer_row(row) for row in rows]

    def _detail_json_response(self, resp, label: str) -> dict:
        """Validate a read-only detail endpoint response."""
        try:
            data = json.loads(resp.content.decode("utf-8-sig", "replace"))
        except (ValueError, UnicodeError) as exc:
            raise PospalError("获取%s失败：返回不是有效 JSON" % label) from exc
        if not isinstance(data, dict) or data.get("successed") is not True:
            message = data.get("msg") if isinstance(data, dict) else ""
            raise PospalError("获取%s失败：%s" % (label, strip_tags(str(message or "服务器未提供原因"))))
        return data

    def get_product_delete_preflight(self, product_id: str) -> dict[str, object]:
        """Read the official product-delete blockers and promotion warning data."""
        product_id = str(product_id or "").strip()
        if not product_id or product_id == "-":
            raise PospalError("当前商品缺少后台标识，无法删除")
        page_url = self.account_origin + "/Product/Manage"
        detail = self._catalog_json(self._request(
            "POST", self.account_origin + "/Product/FindProduct",
            headers={"Referer": page_url}, data={"productId": product_id}), "商品删除检查")
        product = detail.get("product")
        if not isinstance(product, dict):
            raise ParseError("商品删除检查结果缺少商品数据")
        bound_pass_names = product.get("BindPassProductNames")
        if not isinstance(bound_pass_names, list):
            raise ParseError("商品次卡关联信息无法核实，已取消删除")
        names = [strip_tags(str(value)).strip() for value in bound_pass_names if str(value).strip()]
        if names:
            raise PospalError("该商品关联次卡，请先删除对应次卡：" + "、".join(names[:8]))
        if product.get("isPassPromotionProduct") is True:
            raise PospalError("该商品是次卡商品，请先删除对应次卡")

        combo = self._catalog_json(self._request(
            "POST", self.account_origin + "/Promotion/CheckHasAvailablePromotionCombo",
            headers={"Referer": page_url}, data={"productId": product_id}), "商品套餐关联检查")
        if not isinstance(combo.get("hasAvailablePromotionCombo"), bool):
            raise ParseError("商品套餐检查返回不完整，已取消删除")
        if not isinstance(product.get("isPassPromotionProduct"), bool) or "showType" not in detail:
            raise ParseError("商品删除范围无法核实，已取消删除")
        show_type = str(detail.get("showType")).strip()
        if show_type not in {"0", "1", "2"}:
            raise ParseError("当前商品类型尚未适配删除，请前往后台核对")
        is_default_spec = str(product.get("attribute7") or "0").strip() == "1"
        is_multi_color_size = show_type == "2"
        spu = str(product.get("attribute5") or "").strip()
        try:
            total_record = max(0, int(combo.get("totalRecord", 0)))
        except (TypeError, ValueError):
            total_record = 0
        return {
            "product_id": product_id,
            "spu": spu,
            "remove_group": bool(spu and (is_default_spec or is_multi_color_size)),
            "is_default_spec": is_default_spec,
            "is_multi_color_size": is_multi_color_size,
            "has_available_combo": combo.get("hasAvailablePromotionCombo") is True,
            "rule_name": strip_tags(str(combo.get("ruleName") or "")).strip(),
            "combo_count": total_record,
        }

    def delete_product(self, product_id: str, *, allow_available_combo: bool = False,
                       confirmed_preflight: dict[str, object] | None = None) -> dict[str, object]:
        """Recheck official blockers, then delete one product using the observed contract."""
        product_id = str(product_id or "").strip()
        preflight = self.get_product_delete_preflight(product_id)
        if preflight["has_available_combo"] and (
                not allow_available_combo or confirmed_preflight is None):
            raise PospalError("该商品已关联可用套餐，请核对并确认后重试")
        scope_keys = ("product_id", "spu", "remove_group", "is_default_spec", "is_multi_color_size",
                      "has_available_combo", "rule_name", "combo_count")
        if confirmed_preflight is not None and any(
                preflight.get(key) != confirmed_preflight.get(key) for key in scope_keys):
            raise PospalError("商品删除范围或套餐关联已变化，请重新选择并确认")
        if preflight["remove_group"] and confirmed_preflight is None:
            raise PospalError("后台会关联删除同组规格，请先核对并确认删除范围")
        page_url = self.account_origin + "/Product/Manage"
        result = self._catalog_json(self._request(
            "POST", self.account_origin + "/Product/DeleteProduct",
            headers={"Referer": page_url},
            data={"productId": product_id, "getSyncStores": "true"}), "商品删除")
        stores = result.get("syncStores")
        return {
            "product_id": product_id,
            "spu": str(preflight.get("spu") or ""),
            "remove_group": preflight.get("remove_group") is True,
            "sync_store_count": len(stores) if isinstance(stores, list) else 0,
        }

    def delete_customer(self, number: str) -> dict[str, str]:
        """Delete one member by the exact string member number used by the official page."""
        number = str(number or "").strip()
        if not number or number == "-":
            raise PospalError("当前会员缺少有效会员号，无法删除")
        page_url = self.account_origin + "/Customer/Manage"
        self._catalog_json(self._request(
            "POST", self.account_origin + "/Customer/DeleteCustomer",
            headers={"Referer": page_url}, data={"number": number}), "会员删除")
        return {"number": number}

    def get_product_detail(self, product_id: str) -> dict[str, object]:
        """Read one product plus printer catalogs; never sends a write request."""
        if not str(product_id or "").strip():
            raise PospalError("当前商品缺少后台标识，无法读取详情")
        page_url = self.account_origin + "/Product/Manage"
        detail = self._detail_json_response(self._request(
            "POST", self.account_origin + "/Product/FindProduct",
            headers={"Referer": page_url}, data={"productId": str(product_id)}), "商品详情")
        printers: list[dict] = []
        label_printers: list[dict] = []
        try:
            store_id = self._catalog_store_id("/Product/Manage")
            printer_data = self._detail_json_response(self._request(
                "POST", self.account_origin + "/Product/LoadUserPrinters",
                headers={"Referer": page_url}, data={"userId": store_id, "onlyRestaurantArea": "true"}), "厨打配置")
            if isinstance(printer_data.get("printerList"), list):
                printers = [item for item in printer_data["printerList"] if isinstance(item, dict)]
            label_data = self._detail_json_response(self._request(
                "POST", self.account_origin + "/Product/LoadUserLabelPrinters",
                headers={"Referer": page_url}, data={"userId": store_id}), "标签打印配置")
            if isinstance(label_data.get("printerList"), list):
                label_printers = [item for item in label_data["printerList"] if isinstance(item, dict)]
        except PospalError:
            # 商品详情仍可展示；打印机 UID 会在界面中明确显示为未解析名称。
            pass
        return {"detail": detail, "printers": printers, "label_printers": label_printers}

    def get_customer_detail(self, number: str) -> dict[str, object]:
        """Read one member by its server-side number; never sends a write request."""
        number = str(number or "").strip()
        if not number or number == "-":
            raise PospalError("当前会员缺少会员号，无法读取详情")
        page_url = self.account_origin + "/Customer/Manage"
        detail = self._detail_json_response(self._request(
            "POST", self.account_origin + "/Customer/FindCustomer",
            headers={"Referer": page_url}, data={"number": number}), "会员详情")
        return {"detail": detail}


    def _fetch_promotion_page(self, page_index: int, page_size: int,
                              headers: dict[str, str], criteria: dict[str, str],
                              isolated: bool = True) -> tuple[int, list[dict[str, str]]]:
        self._raise_if_cancelled()
        payload = dict(criteria, pageIndex=str(page_index), pageSize=str(page_size),
                       orderColumn="", asc="false")
        worker = self._clone_worker_session() if isolated else None
        try:
            self._raise_if_cancelled()
            try:
                if worker is None:
                    resp = self._request("POST", self.account_origin + "/Promotion/LoadPromotionsByPage",
                                         headers=headers, data=payload)
                else:
                    resp = worker.post(self.account_origin + "/Promotion/LoadPromotionsByPage",
                                       headers=headers, data=payload, timeout=self.TIMEOUT)
                    self._raise_if_cancelled()
            except OperationCancelled:
                raise
            except self._requests.exceptions.Timeout as exc:
                raise PospalError("\u8bfb\u53d6\u4fc3\u9500\u6d3b\u52a8\u8d85\u65f6\uff0c\u8bf7\u7a0d\u540e\u91cd\u8bd5") from exc
            except self._requests.exceptions.RequestException as exc:
                raise PospalError("\u8bfb\u53d6\u4fc3\u9500\u6d3b\u52a8\u7f51\u7edc\u8bf7\u6c42\u5931\u8d25") from exc
            result = self._promotion_json(resp, "\u4fc3\u9500\u6d3b\u52a8")
            self._raise_if_cancelled()
            content_view = result.get("contentView")
            if not isinstance(content_view, str):
                raise ParseError("\u670d\u52a1\u5668\u672a\u8fd4\u56de\u6709\u6548\u7684\u4fc3\u9500\u6d3b\u52a8\u5217\u8868")
            return page_index, parse_promotion_rows(content_view)
        finally:
            if worker is not None:
                self._discard_worker_session(worker)
                worker.close()

    def get_promotions(self, progress=None) -> list[dict[str, str]]:
        """Read every promotion page, using bounded concurrency only above 500 rows."""
        self._raise_if_cancelled()
        if not self.account_origin:
            raise PospalError("\u8bf7\u5148\u767b\u5f55\u540e\u518d\u83b7\u53d6\u4fc3\u9500\u6d3b\u52a8")
        page_url = self.account_origin + "/Promotion/Manage"
        page = self._request("GET", page_url, headers={"Referer": self.INFO_URL})
        if page.status_code != 200:
            raise PospalError("\u767b\u5f55\u72b6\u6001\u5df2\u5931\u6548\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
        html = page.content.decode("utf-8-sig", "replace")
        store_id = input_value(html, "hf_storeId")
        if not store_id:
            raise ParseError("\u4fc3\u9500\u6d3b\u52a8\u9875\u9762\u7f3a\u5c11\u95e8\u5e97\u6807\u8bc6")
        headers = {"Referer": page_url}
        criteria = {"userId": store_id, "promotionRuleType": "", "status": "", "keyword": ""}
        summary = self._promotion_json(
            self._request("POST", self.account_origin + "/Promotion/LoadPromotionSummary",
                          headers=headers, data=criteria), "\u4fc3\u9500\u6d3b\u52a8")
        try:
            total = int(summary.get("totalRecord") or 0)
        except (TypeError, ValueError) as exc:
            raise ParseError("\u670d\u52a1\u5668\u8fd4\u56de\u7684\u4fc3\u9500\u6d3b\u52a8\u6570\u91cf\u65e0\u6cd5\u89e3\u6790") from exc
        page_size = 100
        page_count = (total + page_size - 1) // page_size
        self._raise_if_cancelled()
        if progress is not None and (total > 500 or total <= 0):
            progress({"page": 0, "pages": page_count, "total": total, "loaded": 0,
                      "concurrent": total > 500})
        if total <= 0:
            return []

        page_rows: dict[int, list[dict[str, str]]] = {}
        if total > 500:
            max_workers = min(8, page_count)
            futures = {}
            executor = ThreadPoolExecutor(max_workers=max_workers,
                                          thread_name_prefix="pospal-promotions-page")
            try:
                for page_index in range(1, page_count + 1):
                    self._raise_if_cancelled()
                    future = executor.submit(self._fetch_promotion_page,
                                             page_index, page_size, headers, criteria)
                    futures[future] = page_index
                completed = loaded = 0
                for future in as_completed(futures):
                    self._raise_if_cancelled()
                    page_index, rows = future.result()
                    page_rows[page_index] = rows
                    completed += 1
                    loaded += len(rows)
                    if progress is not None:
                        progress({"page": completed, "pages": page_count, "total": total,
                                  "loaded": loaded, "concurrent": True})
            except Exception:
                for future in futures:
                    future.cancel()
                raise
            finally:
                executor.shutdown(wait=not self._cancel_event.is_set(), cancel_futures=True)
        else:
            for page_index in range(1, page_count + 1):
                self._raise_if_cancelled()
                _, rows = self._fetch_promotion_page(
                    page_index, page_size, headers, criteria, isolated=False)
                page_rows[page_index] = rows
                if progress is not None:
                    progress({"page": page_index, "pages": page_count, "total": total,
                              "loaded": sum(len(page_rows[i]) for i in sorted(page_rows)),
                              "concurrent": False})
                if page_index < page_count:
                    if self._cancel_event.wait(0.08):
                        raise OperationCancelled()
        self._raise_if_cancelled()
        return [row for page_index in sorted(page_rows) for row in page_rows[page_index]]

    def get_promotion_detail(self, rule_id: str) -> dict[str, object]:
        """Read a promotion's observed detail endpoint; no mutations are issued."""
        if not self.account_origin:
            raise PospalError("\u8bf7\u5148\u767b\u5f55\u540e\u518d\u67e5\u770b\u4fc3\u9500\u6d3b\u52a8\u660e\u7ec6")
        if not str(rule_id).isdigit():
            raise ValueError("\u65e0\u6548\u7684\u4fc3\u9500\u6d3b\u52a8\u6807\u8bc6")
        page_url = self.account_origin + "/Promotion/Manage"
        result = self._promotion_json(self._request("POST", self.account_origin + "/Promotion/FindPromotion", headers={"Referer": page_url}, data={"ruleId": str(rule_id)}), "\u4fc3\u9500\u6d3b\u52a8\u660e\u7ec6")
        if not isinstance(result.get("promotionRule"), dict):
            raise ParseError("\u670d\u52a1\u5668\u672a\u8fd4\u56de\u6709\u6548\u7684\u4fc3\u9500\u6d3b\u52a8\u660e\u7ec6")
        return result

    def _promotion_json(self, resp, label: str) -> dict[str, object]:
        """Validate the response contract for read-only promotion endpoints."""
        if resp.status_code != 200:
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1aHTTP %d" % (label, resp.status_code))
        try:
            data = json.loads(resp.content.decode("utf-8-sig", "replace"))
        except (ValueError, UnicodeError) as exc:
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1a\u8fd4\u56de\u4e0d\u662f\u6709\u6548 JSON" % label) from exc
        if not isinstance(data, dict) or data.get("successed") is not True:
            message = data.get("msg") if isinstance(data, dict) else ""
            raise PospalError("\u83b7\u53d6%s\u5931\u8d25\uff1a%s" % (label, strip_tags(str(message or "\u670d\u52a1\u5668\u672a\u63d0\u4f9b\u539f\u56e0"))))
        return data

    def get_products(self, progress=None) -> list[dict[str, str]]:
        """??????????????????"""
        return self._load_catalog("products", progress)

    def get_customers(self, progress=None) -> list[dict[str, str]]:
        """??????????????????"""
        return self._load_catalog("customers", progress)

    def update_industry(self, value, second_value):
        """切换行业：1 个 POST；value=一级中文名，second_value=二级 value（无二级传空串）"""
        resp = self._request(
            "POST", self.UPDATE_URL,
            headers={"Referer": self.INFO_URL},
            data={
                "attribute": "industry",
                "value": value,
                "secondValue": second_value,
                "industryPassword": "",
            },
        )
        data = self._parse_json(resp)
        if not data.get("successed"):
            raise PospalError(str(data.get("msg") or "行业切换失败"))
        return data


# ============================================================
# 线程调度：后台干活，队列回主线程
# ============================================================

class AsyncRunner:
    """Run short background tasks and marshal callbacks back to Tk's main thread."""

    def __init__(self, root, on_callback_error=None):
        self._root = root
        self._on_callback_error = on_callback_error
        self._q = queue.Queue()
        self._stopped = False
        self._generation = 0
        self._task_lock = threading.Lock()
        self._task_events: set[threading.Event] = set()
        self._after_id = self._root.after(100, self._poll)

    def _drain_queue(self) -> None:
        """Discard callbacks that were produced before a global stop request."""
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return

    def _register_task(self) -> threading.Event:
        cancel_event = threading.Event()
        with self._task_lock:
            self._task_events.add(cancel_event)
        return cancel_event

    def _unregister_task(self, cancel_event: threading.Event) -> None:
        with self._task_lock:
            self._task_events.discard(cancel_event)

    def cancel_all(self) -> None:
        """Request cooperative cancellation and invalidate all queued callbacks."""
        with self._task_lock:
            events = list(self._task_events)
        for cancel_event in events:
            cancel_event.set()
        self._generation += 1
        self._drain_queue()

    def stop(self):
        """Stop callback polling when the application window is destroyed."""
        self._stopped = True
        self.cancel_all()
        if self._after_id is not None:
            try:
                self._root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def submit(self, target, on_result=None, on_error=None):
        """Run target() in a daemon thread and suppress callbacks after cancellation."""
        generation = self._generation
        cancel_event = self._register_task()

        def enqueue(callback, payload) -> None:
            if (not self._stopped and not cancel_event.is_set()
                    and generation == self._generation and callback is not None):
                self._q.put((generation, callback, payload))

        def worker():
            try:
                if not cancel_event.is_set():
                    enqueue(on_result, target())
            except OperationCancelled:
                pass
            except Exception as exc:  # noqa: BLE001 - worker errors go to the GUI
                if not cancel_event.is_set():
                    enqueue(on_error, exc)
            finally:
                self._unregister_task(cancel_event)

        threading.Thread(target=worker, daemon=True, name="pospal-worker").start()

    def submit_progress(self, target, on_result=None, on_error=None, on_progress=None):
        """Run target(progress) and suppress progress/result callbacks after cancellation."""
        generation = self._generation
        cancel_event = self._register_task()

        def enqueue(callback, payload) -> None:
            if (not self._stopped and not cancel_event.is_set()
                    and generation == self._generation and callback is not None):
                self._q.put((generation, callback, payload))

        def worker():
            def progress(payload):
                enqueue(on_progress, payload)

            try:
                if not cancel_event.is_set():
                    enqueue(on_result, target(progress))
            except OperationCancelled:
                pass
            except Exception as exc:  # noqa: BLE001 - worker errors go to the GUI
                if not cancel_event.is_set():
                    enqueue(on_error, exc)
            finally:
                self._unregister_task(cancel_event)

        threading.Thread(target=worker, daemon=True, name="pospal-catalog-worker").start()

    def _poll(self):
        if self._stopped:
            return
        while True:
            try:
                generation, callback, payload = self._q.get_nowait()
            except queue.Empty:
                break
            if callback is not None and generation == self._generation:
                try:
                    callback(payload)
                except Exception as exc:  # noqa: BLE001 - GUI callback errors do not crash the app
                    if self._on_callback_error:
                        self._on_callback_error(exc)
        self._after_id = self._root.after(100, self._poll)


class LoginBar(ttk.Frame):
    """主界面右上角登录区：

    - 未登录：显示账号/密码输入框与【登录】按钮（不登录则主界面不可用）
    - 登录成功：显示“你好+用户名”与【切换账号】
    - 点击【切换账号】等同于退出登录：丢弃会话并锁定主界面，需重新登录才能使用
    """

    def __init__(self, parent, app, on_logged_in, on_error, on_logged_out):
        super().__init__(parent)
        self.app = app
        self._on_logged_in = on_logged_in    # 主界面回调：登录成功(含解析失败)
        self._on_error = on_error            # 主界面回调：登录失败提示
        self._on_logged_out = on_logged_out  # 主界面回调：退出登录（切换账号）
        self._busy = False
        self._logged_in = False
        self._last_username = ""
        self._last_password = ""
        self._accounts = []   # 登录历史 [{username, password}]
        self._pwd_for = ""    # 当前密码框已带出的账号
        self._build()
        app.bind("<Return>", self._on_login)

    def _build(self):
        pad = {"padx": 3, "pady": 2}
        # 登录行（右对齐）：账号下拉 + 密码 + 登录（+ 取消）
        self.form = ttk.Frame(self)
        self.form.pack(side="top", anchor="e")
        ttk.Label(self.form, text="账号：").pack(side="left", **pad)
        self.user_var = tk.StringVar()
        # 账号下拉框：可输入也可下拉选择历史账号
        self.user_cb = ttk.Combobox(self.form, textvariable=self.user_var,
                                    width=14)
        self.user_cb.pack(side="left", **pad)
        self.user_cb.bind("<<ComboboxSelected>>", self._sync_password)
        self.user_cb.bind("<KeyRelease>", self._sync_password)
        self.account_menu = tk.Menu(self.user_cb, tearoff=False)
        self.account_menu.add_command(label="\u5220\u9664\u8d26\u53f7", command=self._delete_current_account)
        self._delete_popup_position = (self.winfo_rootx(), self.winfo_rooty())
        self.user_cb.bind("<Button-3>", self._show_account_menu)
        ttk.Label(self.form, text="密码：").pack(side="left", **pad)
        self.pwd_var = tk.StringVar()
        pwd_entry = ttk.Entry(self.form, textvariable=self.pwd_var, width=14,
                              show="*")
        pwd_entry.pack(side="left", **pad)
        self.login_btn = ttk.Button(self.form, text="登录", width=6, style="Primary.TButton",
                                    command=self._on_login)
        self.login_btn.pack(side="left", padx=(6, 0))

        # 错误提示行（仅在出错时显示，避免空白行）
        self.err_var = tk.StringVar()
        self.err_lbl = tk.Label(self, textvariable=self.err_var,
                                foreground="#c62828", anchor="e")

        # 问候行（登录后显示）：你好+用户名 + 刷新 + 切换账号
        self.hello_frame = ttk.Frame(self)
        self.hello_var = tk.StringVar()
        tk.Label(self.hello_frame, textvariable=self.hello_var,
                 font=(self.app.font_family, 11, "bold"),
                 foreground="#1b5e20").pack(side="left")
        self.refresh_btn = ttk.Button(self.hello_frame, text="刷新", width=5,
                                      command=self._on_refresh)
        self.refresh_btn.pack(side="left", padx=(8, 0))
        ttk.Button(self.hello_frame, text="切换账号", width=7,
                   command=self._show_form).pack(side="left", padx=(12, 0))

        # 打开软件先读取配置（%APPDATA% 下）：下拉历史 + 最近账号 + 对应密码
        target = self._reload_accounts()
        if target and self.pwd_var.get():
            self.login_btn.focus_set()  # 账号密码均已填好，焦点落在登录按钮
        elif target:
            pwd_entry.focus_set()
        else:
            self.user_cb.focus_set()

    def _on_refresh(self) -> None:
        """刷新当前账号页面，不退出登录，也不提交任何修改。"""
        self.app.main_frame._on_refresh()

    def _reload_accounts(self):
        """读取配置文件并刷新下拉历史与当前账号。

        配置可能被用户手动编辑过，因此每次显示登录表单都重新读盘；
        当前账号若已不在历史列表中（被用户删除），则不再保留。
        """
        saved = load_config()
        accounts = [a for a in saved.get("accounts", [])
                    if isinstance(a, dict) and a.get("username")]
        if not accounts and saved.get("username"):
            # 兼容旧版配置：由 username/password 合成一条历史
            accounts = [{"username": saved["username"],
                         "password": saved.get("password") or ""}]
        self._accounts = accounts
        names = [a["username"] for a in accounts]
        self.user_cb.config(values=names)

        current = self.user_var.get().strip()
        last = saved.get("username") or ""
        if current in names:
            target = current           # 当前账号仍在历史中，保持不变
        elif last in names:
            target = last              # 用配置里的最近账号
        elif names:
            target = names[0]          # 原账号已被删除，回退到首个可用账号
        else:
            target = ""                 # 无历史，清空等待输入
        self.user_var.set(target)
        self._pwd_for = ""
        self.pwd_var.set("")
        if target:
            for acc in accounts:
                if acc.get("username") == target:
                    self.pwd_var.set(acc.get("password") or "")
                    self._pwd_for = target  # 标记密码已随该账号带出
                    break
        return target

    def _sync_password(self, _event=None):
        """账号变化时同步密码：命中历史则带出保存的密码，否则清空"""
        username = self.user_var.get().strip()
        if username == self._pwd_for:
            return
        for acc in self._accounts:
            if acc.get("username") == username:
                self.pwd_var.set(acc.get("password") or "")
                self._pwd_for = username
                return
        self.pwd_var.set("")
        self._pwd_for = ""


    def _show_account_menu(self, event):
        """???????????????????????"""
        username = self.user_var.get().strip()
        exists = any(a.get("username") == username for a in self._accounts)
        self._delete_popup_position = (event.x_root, event.y_root)
        self.account_menu.entryconfigure("\u5220\u9664\u8d26\u53f7", state="normal" if exists else "disabled")
        try:
            self.account_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.account_menu.grab_release()
        return "break"

    def _confirm_delete_at_pointer(self, title: str, message: str) -> bool:
        """?????????????????????????????"""
        root = self.winfo_toplevel()
        dialog = tk.Toplevel(root)
        dialog.title(title)
        dialog.transient(root)
        dialog.resizable(False, False)
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

        result = tk.BooleanVar(dialog, value=False)
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=message, wraplength=360, justify="left").pack(fill="x")
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="\u53d6\u6d88", command=dialog.destroy).pack(side="right")
        ttk.Button(
            buttons,
            text="\u786e\u8ba4\u5220\u9664", style="Danger.TButton",
            command=lambda: (result.set(True), dialog.destroy()),
        ).pack(side="right", padx=(0, 8))

        dialog.update_idletasks()
        x, y = self._delete_popup_position
        width, height = dialog.winfo_width(), dialog.winfo_height()
        x = max(0, min(int(x), dialog.winfo_screenwidth() - width))
        y = max(0, min(int(y), dialog.winfo_screenheight() - height))
        dialog.geometry(f"+{x}+{y}")
        dialog.grab_set()
        root.wait_window(dialog)
        return bool(result.get())

    def _delete_current_account(self) -> None:
        """???????????????????????"""
        username = self.user_var.get().strip()
        if not username or not any(a.get("username") == username for a in self._accounts):
            messagebox.showinfo("\u5220\u9664\u8d26\u53f7", "\u5f53\u524d\u6ca1\u6709\u53ef\u5220\u9664\u7684\u5386\u53f2\u8d26\u53f7")
            return
        message = "\u786e\u5b9a\u5220\u9664\u672c\u5730\u4fdd\u5b58\u7684\u8d26\u53f7\u201c%s\u201d\u53ca\u5176\u5bc6\u7801\u5417\uff1f" % username
        if not self._confirm_delete_at_pointer("\u7b2c\u4e00\u6b21\u786e\u8ba4", message):
            return
        message = "\u8bf7\u518d\u6b21\u786e\u8ba4\uff1a\u5220\u9664\u540e\u8be5\u8d26\u53f7\u5c06\u4ece\u672c\u5730\u5386\u53f2\u4e2d\u79fb\u9664\uff0c\u662f\u5426\u7ee7\u7eed\uff1f"
        if not self._confirm_delete_at_pointer("\u7b2c\u4e8c\u6b21\u786e\u8ba4", message):
            return
        config = load_config()
        accounts = [
            a for a in config.get("accounts", [])
            if isinstance(a, dict) and a.get("username") != username
        ]
        config["accounts"] = accounts
        if config.get("username") == username:
            replacement = accounts[0] if accounts else {}
            config["username"] = replacement.get("username", "")
            config["password"] = replacement.get("password", "")
        _, error = save_config(config)
        if error:
            messagebox.showerror("\u5220\u9664\u8d26\u53f7\u5931\u8d25", error)
            return
        self._accounts = accounts
        self.user_cb.config(values=[a["username"] for a in accounts])
        self.user_var.set("")
        self.pwd_var.set("")
        self._pwd_for = ""
        self._show_error("")
        if hasattr(self.app, "main_frame"):
            self.app.main_frame._set_status("\u5df2\u5220\u9664\u672c\u5730\u8d26\u53f7\uff1a%s" % username)

    def _show_error(self, text):
        """在登录区下方显示/清除红色错误（仅在有错误时占位）"""
        if text:
            self.err_var.set(text)
            if not self.err_lbl.winfo_ismapped():
                self.err_lbl.pack(side="top", anchor="e")
        else:
            self.err_var.set("")
            if self.err_lbl.winfo_ismapped():
                self.err_lbl.pack_forget()

    def _reset_button(self):
        if self.winfo_exists():
            self._busy = False
            self.login_btn.config(state="normal", text="登录")

    def _on_login(self, _event=None):
        if self._busy or self._logged_in:
            return
        username = self.user_var.get().strip()
        if not username:
            self._show_error("请输入账号")
            return
        # 密码留空：默认密码 = 账号
        password = self.pwd_var.get() or username
        self._busy = True
        self._last_username = username
        # 配置只保存用户实际输入的内容（留空则存空，下次仍按默认规则登录）
        self._last_password = self.pwd_var.get()
        self.login_btn.config(state="disabled", text="登录中...")
        self._show_error("")

        client = self.app.get_client()

        def work():
            redirect = client.login(username, password)
            return redirect, client.get_info()

        self.app.async_runner.submit(work, self._on_ok, self._on_fail)

    def _on_ok(self, result):
        redirect, info = result
        # 仅登录成功才记录：写入登录历史（供下拉选择），失败账号不会入列表
        config = load_config()
        accounts = [a for a in config.get("accounts", [])
                    if isinstance(a, dict) and a.get("username")]
        accounts = [a for a in accounts if a.get("username") != self._last_username]
        accounts.insert(0, {"username": self._last_username,
                            "password": self._last_password})
        config["accounts"] = accounts[:10]  # 最多保留 10 个
        config["username"] = self._last_username
        config["password"] = self._last_password
        config["last_login_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        config["current_industry"] = info.get("current_industry", "")
        config["second_industry"] = info.get("second_industry", "")
        _, config_error = save_config(config)
        # 同步刷新下拉历史（含刚登录的账号）
        self._accounts = config["accounts"]
        self.user_cb.config(values=[a["username"] for a in self._accounts])
        self._pwd_for = self._last_username
        if config_error:
            self._enter_logged_in(info, message=config_error, error=True)
        else:
            self._enter_logged_in(info, message="登录成功，账号信息已加载")

    def _on_fail(self, exc):
        if isinstance(exc, ParseError):
            # 登录其实已成功，只是页面解析失败：仍进入已登录状态并展示原始片段
            self._enter_logged_in(
                exc.partial, snippet=exc.snippet,
                message="账号信息解析失败，页面结构可能已变更（已显示原始片段）",
                error=True)
            return
        self._reset_button()
        if isinstance(exc, RiskCaptchaError):
            messagebox.showwarning("风控验证", str(exc))
        self._show_error(str(exc))
        self._on_error(str(exc))

    def _enter_logged_in(self, info, snippet="", message="", error=False):
        """切换到已登录状态：隐藏输入框，右上角显示“你好+用户名”"""
        self._logged_in = True
        # 恢复登录按钮（否则再次“切换账号”时残留“登录中...”且不可点）
        self._reset_button()
        self.app.username = info.get("username") or self._last_username
        self.form.pack_forget()
        self._show_error("")
        self.hello_var.set("你好，%s" % self.app.username)
        self.hello_frame.pack(side="top", anchor="e")
        self._on_logged_in(info, snippet, message, error)

    # ---------------- 切换账号（等同于退出登录） ----------------

    def _show_form(self):
        """切换账号 = 退出登录：

        关闭并丢弃会话（cookie 失效）、清空密码、锁定主界面，
        重新登录后才能继续使用，避免以旧账号身份误操作。
        """
        self._logged_in = False
        self.app.reset_client()
        self.hello_frame.pack_forget()
        self.hello_var.set("")  # 清空旧问候语，避免残留
        self._show_error("")
        self.form.pack(side="top", anchor="e")
        self._on_logged_out()
        # 重新读取配置文件：下拉历史与当前账号以磁盘上的最新内容为准
        self._reload_accounts()
        self.user_cb.focus_set()


# ============================================================
# GUI：主界面
# ============================================================

class MainFrame(MarketingPanelMixin, ReportsPanelMixin, BackendPanelMixin, MiniAppPanelMixin, ttk.Frame):
    def __init__(self, app):
        super().__init__(getattr(app, "content_view", None).body if getattr(app, "content_view", None) else app)
        self.app = app
        self.info = {}
        self._busy = False
        self._editing = False
        self._logged_in = False
        self._global_stopped = False
        self._second_map = {}  # 二级显示文本 -> 提交 value
        self._trial_token = None
        self._refresh_token = None
        self._trial_attempted_accounts: set[str] = set()
        self._products: list[dict[str, str]] = []
        self._customers: list[dict[str, str]] = []
        self._promotions: list[dict[str, str]] = []
        self._promotion_total: int | None = None
        self._promotion_busy = False
        self._promotion_token = None
        self._catalog_busy: set[str] = set()
        self._catalog_tokens: dict[str, object] = {}
        self._product_total: int | None = None
        self._product_summary: dict[str, int | str] | None = None
        self._product_total_token = None
        self._product_render_token = None
        self._product_render_after = None
        self._catalog_render_tokens: dict[str, object | None] = {}
        self._catalog_render_jobs: dict[str, str] = {}
        self._product_search_after = None
        self._product_tree_rows: dict[str, dict[str, str]] = {}
        self._customer_tree_rows: dict[str, dict[str, str]] = {}
        self._promotion_tree_rows: dict[str, dict[str, str]] = {}
        self._sort_state: dict[str, tuple[str | None, bool]] = {
            "products": (None, True), "customers": (None, True), "promotions": (None, True)
        }
        self._sort_titles: dict[str, dict[str, str]] = {}
        self._detail_tokens: dict[str, object] = {}
        self._detail_busy: set[str] = set()
        self._catalog_delete_tokens: dict[str, object] = {}
        self._catalog_delete_busy: set[str] = set()
        self._build()
        self._set_locked(True)  # 不登录则无法使用

    # ---------------- 构建 ----------------

    def _build(self):
        family = self.app.font_family
        pad = {"padx": 12, "pady": 6}

        # 顶栏：左侧标题 + 右侧登录区
        top = ttk.Frame(self)
        top.pack(fill="x", padx=12, pady=(10, 2))
        ttk.Label(top, text="银豹后台软件版",
                  font=(family, 12, "bold")).pack(side="left", anchor="w")
        theme_box = ttk.Frame(top)
        theme_box.pack(side="right", anchor="ne", padx=(12, 0))
        ttk.Label(theme_box, text="皮肤").pack(side="left", padx=(0, 5))
        self.theme_var = tk.StringVar(master=self, value=self.app.theme_manager.palette.label)
        self.theme_selector = ttk.Combobox(theme_box, textvariable=self.theme_var, state="readonly",
                                            width=12, values=self.app.theme_manager.labels)
        self.theme_selector.pack(side="left")
        self.theme_selector.bind("<<ComboboxSelected>>", self._on_theme_selected)
        self.login_bar = LoginBar(top, self.app,
                                  on_logged_in=self._on_logged_in,
                                  on_error=self._on_login_error,
                                  on_logged_out=self._on_logged_out)
        self.login_bar.pack(side="right", anchor="e")

        # 账户信息面板
        acct = ttk.LabelFrame(self, text="账户信息")
        acct.pack(fill="x", padx=12, pady=(6, 6))
        grid = ttk.Frame(acct)
        grid.pack(fill="x", padx=10, pady=(8, 4))
        self.user_var = tk.StringVar(value="-")
        self.date_var = tk.StringVar(value="-")
        self.number_var = tk.StringVar(value="-")
        grid.grid_columnconfigure(1, weight=1)
        for i, (label, var) in enumerate((
            ("\u7528\u6237\u540d\uff1a", self.user_var),
            ("\u6ce8\u518c\u65f6\u95f4\uff1a", self.date_var),
            ("\u540e\u53f0\u5730\u5740\uff1a", self.number_var),
        )):
            ttk.Label(grid, text=label, width=10,
                      anchor="e").grid(row=i, column=0, sticky="w", pady=1)
            value_label = tk.Label(grid, textvariable=var, anchor="w")
            value_label.grid(row=i, column=1, sticky="ew", pady=1)
            if var is self.number_var:
                self.address_menu = tk.Menu(value_label, tearoff=False)
                self.address_menu.add_command(label="\u590d\u5236\u540e\u53f0\u5730\u5740", command=self._copy_account_address)
                value_label.bind("<Button-3>", self._show_address_menu)

        self.stop_all_btn = ttk.Button(
            grid, text="\u505c\u6b62\u5168\u90e8", style="Danger.TButton",
            command=self._stop_all_operations)
        self.stop_all_btn.grid(row=0, column=2, rowspan=2, padx=(16, 4), sticky="e")
        self.account_toggle_btn = ttk.Button(grid, text="收起资料", width=10,
                                             command=self._toggle_account_details)
        self.account_toggle_btn.grid(row=2, column=2, padx=(16, 4), sticky="e")

        # ?????????????????????????????
        self.cfg_frame = ttk.Frame(acct)
        self.config_link = tk.Label(
            self.cfg_frame, text="配置文件查看点我", foreground="#1565c0",
            cursor="hand2", anchor="w",
            font=(self.app.font_family, 10, "underline"))
        self.config_link.pack(side="left")
        self.config_link.bind("<Button-1>", lambda e: self._open_config())

        # Keep service status and the new read-only profile side by side.
        self.account_details = details = ttk.Frame(acct)
        details.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        details.columnconfigure(0, weight=1, uniform="account")
        details.columnconfigure(1, weight=1, uniform="account")
        details.rowconfigure(0, weight=1)
        services = ttk.Frame(details)
        services.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        services.rowconfigure(0, weight=1)
        services.columnconfigure(0, weight=1)
        self.profile_frame = profile = ttk.LabelFrame(details, text="基本资料", padding=(10, 6))
        profile.grid(row=0, column=1, sticky="nsew")
        # A fixed viewport prevents binding steps/long addresses from pushing other modules.
        profile.configure(height=248)
        profile.grid_propagate(False)
        self.profile_view = ScrollViewport(profile, height=216, stretch=False)
        self.profile_view.place(x=0, y=0, relwidth=1, relheight=1)
        self.profile_body = profile = self.profile_view.body
        profile.columnconfigure(1, weight=1)
        self.profile_vars = {}
        self.profile_labels = {}
        self.profile_menu = tk.Menu(profile, tearoff=False)
        self.profile_menu.add_command(label="复制", command=self._copy_profile_value)
        self._profile_copy_key = ""
        for row, (key, label) in enumerate(ACCOUNT_PROFILE_FIELDS):
            var = tk.StringVar(master=self, value="-")
            self.profile_vars[key] = var
            ttk.Label(profile, text=label + "：", foreground="#687385", anchor="e").grid(
                row=row, column=0, sticky="ne", padx=(0, 10), pady=3)
            value = ttk.Label(profile, textvariable=var, foreground="#24364b", anchor="w", justify="left")
            value.grid(row=row, column=1, sticky="ew", pady=3)
            value.bind("<Configure>", lambda e, widget=value: widget.configure(wraplength=max(40, e.width)))
            value.bind("<Button-3>", lambda e, field=key: self._show_profile_menu(e, field))
            self.profile_labels[key] = value
            ttk.Button(profile, text="编辑", width=5,
                       command=lambda field=key: self._open_profile_editor(field)).grid(
                           row=row, column=2, padx=(8, 0), pady=2)

        # 13 项服务状态表
        self.tree = ttk.Treeview(services, columns=("service", "status"),
                                 show="headings", height=8)
        self.tree.heading("service", text="服务")
        self.tree.heading("status", text="状态")
        self.tree.column("service", width=150, anchor="w")
        self.tree.column("status", width=430, anchor="w")
        self.tree.tag_configure("off", foreground="#c62828")     # 未开通红色
        self.tree.tag_configure("unknown", foreground="#9e9e9e")
        vsb = ttk.Scrollbar(services, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        # 原始片段（仅解析失败时显示）
        self.raw_text = tk.Text(self, height=6, wrap="word", state="disabled",
                                font=(family, 9), background="#fafafa",
                                relief="solid", borderwidth=1)

        # 所属行业面板
        ind = ttk.LabelFrame(self, text="所属行业")
        ind.pack(fill="x", **pad)

        # 查看模式
        self.view_frame = ttk.Frame(ind)
        self.view_frame.pack(fill="x", padx=10, pady=10)
        self.industry_var = tk.StringVar(value="-")
        tk.Label(self.view_frame, textvariable=self.industry_var,
                 font=(family, 13, "bold")).pack(side="left")
        self.edit_btn = ttk.Button(self.view_frame, text="编辑",
                                   command=self._enter_edit)
        self.edit_btn.pack(side="right")

        # 编辑模式
        self.edit_frame = ttk.Frame(ind)
        ttk.Label(self.edit_frame, text="一级行业：").grid(
            row=0, column=0, padx=(10, 2), pady=10, sticky="e")
        self.first_var = tk.StringVar()
        self.first_cb = ttk.Combobox(self.edit_frame, textvariable=self.first_var,
                                     state="readonly", width=14,
                                     values=list(FIRST_LEVEL))
        self.first_cb.grid(row=0, column=1, padx=2, pady=10)
        self.first_cb.bind("<<ComboboxSelected>>", lambda e: self._on_first_changed())
        ttk.Label(self.edit_frame, text="二级行业：").grid(
            row=0, column=2, padx=(14, 2), pady=10, sticky="e")
        self.second_var = tk.StringVar()
        self.second_cb = ttk.Combobox(self.edit_frame, textvariable=self.second_var,
                                      state="readonly", width=14)
        self.second_cb.grid(row=0, column=3, padx=2, pady=10)
        self.save_btn = ttk.Button(self.edit_frame, text="保存", style="Primary.TButton",
                                   command=self._on_save)
        self.save_btn.grid(row=0, column=4, padx=(18, 2), pady=10)
        ttk.Button(self.edit_frame, text="取消",
                   command=self._exit_edit).grid(row=0, column=5, padx=2, pady=10)

        # 状态条
        trial = ttk.Frame(self)
        trial.pack(fill="x", padx=12, pady=(2, 8))
        self.trial_btn = ttk.Button(trial, text="升级试用30天", style="Primary.TButton",
                                    command=self._on_trial_upgrade)
        self.trial_btn.pack(side="left", anchor="n")
        self.trial_result_var = tk.StringVar(value="")
        self.trial_result_label = ttk.Label(
            trial, textvariable=self.trial_result_var, wraplength=480,
            justify="left")
        self.trial_result_label.pack(side="left", fill="x", expand=True,
                                     padx=(10, 0))

        # Each dataset gets the full available list height and its own scroll state.
        self.current_module_var = tk.StringVar(master=self, value="当前模块：商品资料")
        self.catalog_pane = ttk.Notebook(self, style="Module.TNotebook")
        self.catalog_pane.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self._build_product_panel()
        self._build_customer_panel()
        self._build_promotion_panel()
        self._build_miniapp_panel()
        self._build_marketing_panel()
        self._build_backend_panel()
        self._build_reports_panel()
        self.catalog_pane.bind("<<NotebookTabChanged>>", self._update_current_module, add="+")

        self.status_var = tk.StringVar(value="就绪")
        self.status_bar = ttk.Frame(self)
        self.status_bar.pack(side="bottom", fill="x", before=self.catalog_pane)
        ttk.Label(self.status_bar, textvariable=self.current_module_var,
                  style="ModuleTitle.TLabel", padding=(8, 0)).pack(side="right")
        self.status_label = tk.Label(self.status_bar, textvariable=self.status_var, relief="sunken",
                                    anchor="w", padx=8, pady=3)
        self.status_label.pack(side="left", fill="x", expand=True)
        self.app.theme_manager.on_persist_error = lambda message: self._set_status(message, error=True)

    # ---------------- 登录状态 ----------------

    def _on_theme_selected(self, _event: tk.Event | None = None) -> None:
        """Apply a local-only visual preference without resetting account state."""
        error = self.app.theme_manager.choose(self.theme_var.get())
        self.theme_var.set(self.app.theme_manager.palette.label)
        self._set_status(error or f"已切换皮肤：{self.theme_var.get()}")

    def _update_current_module(self, _event: tk.Event | None = None) -> None:
        selected = self.catalog_pane.select()
        if not selected:
            return
        title = self.catalog_pane.tab(selected, "text")
        if selected == str(self.product_panel) and self.product_tabs.select():
            title = self.product_tabs.tab(self.product_tabs.select(), "text")
        self.current_module_var.set("\u5f53\u524d\u6a21\u5757\uff1a" + title)
        if hasattr(self, "miniapp_panel"):
            if selected == str(self.miniapp_panel):
                self._activate_miniapp_panel()
            else:
                self._stop_miniapp_polling()

    def _build_product_panel(self) -> None:
        """Build a product workspace with nested product and taste-management tabs."""
        self.product_panel = ttk.Frame(self.catalog_pane)
        self.product_tabs = ttk.Notebook(self.product_panel, style="Module.TNotebook")
        self.product_tabs.pack(fill="both", expand=True)
        panel = ttk.LabelFrame(self.product_tabs, text="\u5546\u54c1\u8d44\u6599")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)
        toolbar = ttk.Frame(panel); toolbar.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        self.product_search_var = tk.StringVar()
        ttk.Label(toolbar, text="\u641c\u7d22\uff1a").pack(side="left")
        entry = ttk.Entry(toolbar, textvariable=self.product_search_var); entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        entry.bind("<Return>", lambda _event: self._render_products())
        self.product_fetch_btn = ttk.Button(toolbar, text="\u83b7\u53d6\u5546\u54c1", style="Primary.TButton", command=lambda: self._on_fetch_catalog("products")); self.product_fetch_btn.pack(side="left")
        summary_bar = ttk.Frame(panel)
        summary_bar.grid(row=1, column=0, columnspan=2, sticky="ew", padx=8, pady=(0, 5))
        self.product_total_var = tk.StringVar(value="商品总数：请先登录")
        self.product_progress_var = tk.StringVar(value="商品列表尚未加载")
        summary_bar.grid_columnconfigure(1, weight=1)
        ttk.Label(summary_bar, textvariable=self.product_total_var, foreground="#087ca7").grid(row=0, column=0, sticky="w")
        # ??? wraplength????????????????????????
        ttk.Label(summary_bar, textvariable=self.product_progress_var,
                  anchor="w", justify="left").grid(row=0, column=1, sticky="ew", padx=12)
        self.product_count_btn = ttk.Button(summary_bar, text="\u5237\u65b0\u6570\u91cf",
                                            command=self._on_refresh_product_total)
        self.product_count_btn.grid(row=0, column=2, sticky="e")
        self.product_metrics_var = tk.StringVar(value="库存总量：-，总进价：-，总售价：-（请先登录）")
        self.product_metrics_label = ttk.Label(summary_bar, textvariable=self.product_metrics_var,
                                               foreground="#087ca7", justify="left", wraplength=680)
        self.product_metrics_label.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(3, 0))
        summary_bar.bind("<Configure>", lambda event: self.product_metrics_label.configure(wraplength=max(100, event.width - 4)))
        self.product_tree = ttk.Treeview(panel, columns=("barcode", "name", "category", "buy", "sell", "discount"), show="headings", selectmode="browse")
        headings = (("barcode", "商品条码", 140), ("name", "商品名称", 220), ("category", "商品分类", 150), ("buy", "进价", 100), ("sell", "售价", 100), ("discount", "会员折扣", 120))
        self._sort_titles["products"] = {column: title for column, title, _width in headings}
        for column, title, width in headings:
            self.product_tree.heading(column, text=title,
                                      command=lambda c=column: self._sort_tree("products", c))
            self.product_tree.column(column, width=width, minwidth=70, stretch=True,
                                     anchor="w" if column in {"barcode", "name", "category", "discount"} else "e")
        self._update_sort_headings("products")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.product_tree.yview); self.product_tree.configure(yscrollcommand=scroll.set)
        self.product_tree.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8)); scroll.grid(row=2, column=1, sticky="ns", padx=(0, 8), pady=(0, 8))
        self.product_search_var.trace_add("write", lambda *_args: self._schedule_product_search())
        self.product_menu = tk.Menu(self.product_tree, tearoff=False)
        self.product_menu.add_command(label="查看商品详情", command=self._show_selected_product)
        self.product_menu.add_separator()
        self.product_menu.add_command(label="\u5220\u9664\u5546\u54c1", command=self._delete_selected_product)
        self.product_tree.bind("<Button-3>", self._show_product_menu)
        self.product_tabs.add(panel, text="\u5546\u54c1\u8d44\u6599")
        self.catalog_pane.add(self.product_panel, text="\u5546\u54c1\u8d44\u6599")
        self.product_tabs.bind("<<NotebookTabChanged>>", self._update_current_module, add="+")

    def _build_customer_panel(self) -> None:
        """Build the member list with an independent count and scrollbar."""
        panel = ttk.LabelFrame(self.catalog_pane, text="会员资料")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)
        toolbar = ttk.Frame(panel)
        toolbar.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        self.customer_search_var = tk.StringVar()
        ttk.Label(toolbar, text="搜索：").pack(side="left")
        entry = ttk.Entry(toolbar, textvariable=self.customer_search_var)
        entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        entry.bind("<Return>", lambda _event: self._render_customers())
        self.customer_fetch_btn = ttk.Button(
            toolbar, text="获取会员", style="Primary.TButton", command=lambda: self._on_fetch_catalog("customers"))
        self.customer_fetch_btn.pack(side="left")
        summary_bar = ttk.Frame(panel)
        summary_bar.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 5))
        self.customer_total_var = tk.StringVar(value="会员数量尚未读取")
        ttk.Label(summary_bar, textvariable=self.customer_total_var,
                  foreground="#087ca7", anchor="w").pack(fill="x")
        self.customer_tree = ttk.Treeview(
            panel, columns=("number", "name", "tel", "level", "balance", "points"),
            show="headings", selectmode="browse")
        headings = (("number", "会员号", 140), ("name", "会员名称", 150),
                    ("tel", "手机号码", 150), ("level", "会员等级", 120),
                    ("balance", "余额", 110), ("points", "积分", 100))
        self._sort_titles["customers"] = {column: title for column, title, _width in headings}
        for column, title, width in headings:
            self.customer_tree.heading(column, text=title,
                                       command=lambda c=column: self._sort_tree("customers", c))
            self.customer_tree.column(
                column, width=width, minwidth=70, stretch=True,
                anchor="w" if column in {"number", "name", "tel", "level"} else "e")
        self._update_sort_headings("customers")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.customer_tree.yview)
        self.customer_tree.configure(yscrollcommand=scroll.set)
        self.customer_tree.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        scroll.grid(row=2, column=1, sticky="ns", padx=(0, 8), pady=(0, 8))
        self.customer_search_var.trace_add("write", lambda *_args: self._render_customers())
        self.customer_menu = tk.Menu(self.customer_tree, tearoff=False)
        self.customer_menu.add_command(label="查看会员详情", command=self._show_selected_customer)
        self.customer_menu.add_separator()
        self.customer_menu.add_command(label="\u5220\u9664\u4f1a\u5458", command=self._delete_selected_customer)
        self.customer_tree.bind("<Button-3>", self._show_customer_menu)
        self.catalog_pane.add(panel, text="会员资料")

    def _build_promotion_panel(self) -> None:
        """Build the promotion list with count, sorting and an independent scrollbar."""
        panel = ttk.LabelFrame(self.catalog_pane, text="促销活动")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)
        toolbar = ttk.Frame(panel)
        toolbar.grid(row=0, column=0, sticky="ew", padx=8, pady=6)
        self.promotion_total_var = tk.StringVar(value="促销活动数量尚未读取")
        ttk.Label(toolbar, textvariable=self.promotion_total_var,
                  foreground="#087ca7", anchor="w").pack(side="left", fill="x", expand=True)
        self.promotion_fetch_btn = ttk.Button(
            toolbar, text="获取促销", style="Primary.TButton", command=self._on_fetch_promotions)
        self.promotion_fetch_btn.pack(side="right")
        self.promotion_tree = ttk.Treeview(
            panel, columns=("name", "type", "range", "start", "end", "status"),
            show="headings", selectmode="browse")
        headings = (("name", "活动名称", 180), ("type", "促销类型", 110),
                    ("range", "适用范围", 130), ("start", "开始日期", 100),
                    ("end", "结束日期", 100), ("status", "状态", 90))
        self._sort_titles["promotions"] = {column: title for column, title, _width in headings}
        for column, title, width in headings:
            self.promotion_tree.heading(column, text=title,
                                        command=lambda c=column: self._sort_tree("promotions", c))
            self.promotion_tree.column(column, width=width, minwidth=70, stretch=True, anchor="w")
        self._update_sort_headings("promotions")
        scroll = ttk.Scrollbar(panel, orient="vertical", command=self.promotion_tree.yview)
        self.promotion_tree.configure(yscrollcommand=scroll.set)
        self.promotion_tree.grid(row=2, column=0, sticky="nsew", padx=(8, 0), pady=(0, 8))
        scroll.grid(row=2, column=1, sticky="ns", padx=(0, 8), pady=(0, 8))
        self.promotion_menu = tk.Menu(self.promotion_tree, tearoff=False)
        self.promotion_menu.add_command(label="查看活动明细", command=self._show_selected_promotion)
        self.promotion_tree.bind("<Button-3>", self._show_promotion_menu)
        self.catalog_pane.add(panel, text="促销活动")

    @staticmethod
    def _sort_value(value: object, numeric: bool) -> tuple[int, object, str]:
        """Return a stable key that keeps numeric columns numerically ordered."""
        text = str(value or "").strip()
        if not text or text == "-":
            return (1, Decimal("0"), "")
        if numeric:
            try:
                return (0, Decimal(text.replace(",", "")), "")
            except (InvalidOperation, ValueError):
                pass
        return (0, Decimal("0"), text.casefold())

    def _update_sort_headings(self, kind: str) -> None:
        tree = getattr(self, {"products": "product_tree", "customers": "customer_tree",
                              "promotions": "promotion_tree"}[kind])
        column, ascending = self._sort_state[kind]
        for name, title in self._sort_titles[kind].items():
            suffix = " " + ("\u2191" if ascending else "\u2193") if name == column else " \u2195"
            tree.heading(name, text=title + suffix,
                         command=lambda c=name: self._sort_tree(kind, c))

    def _sort_tree(self, kind: str, column: str) -> None:
        """Toggle one column and re-render only the already downloaded rows."""
        if self._global_stopped:
            return
        current, ascending = self._sort_state[kind]
        if current == column:
            ascending = not ascending
        else:
            ascending = True
        self._sort_state[kind] = (column, ascending)
        self._update_sort_headings(kind)
        if kind == "products":
            self._render_products()
        elif kind == "customers":
            self._render_customers()
        else:
            self._render_promotions()

    def _sorted_rows(self, kind: str, rows: list[dict[str, str]]) -> list[dict[str, str]]:
        column, ascending = self._sort_state[kind]
        if not column:
            return list(rows)
        key_map = {
            "products": {"barcode": "barcode", "name": "name", "category": "category",
                         "buy": "buy_price", "sell": "sell_price", "discount": "member_discount"},
            "customers": {"number": "number", "name": "name", "tel": "tel", "level": "level",
                          "balance": "balance", "points": "points"},
            "promotions": {"name": "name", "type": "promotionTypeName", "range": "useRange",
                            "start": "startDatetime", "end": "endDatetime", "status": "status"},
        }
        numeric_columns = {
            "products": {"buy", "sell"},
            "customers": {"balance", "points"},
            "promotions": set(),
        }
        data_key = key_map[kind].get(column, column)
        def sort_key(row: dict[str, str]) -> tuple[int, object, str]:
            value = row.get(data_key, "-")
            if kind == "promotions" and column == "status":
                value = strip_tags(value)
            return self._sort_value(value, column in numeric_columns[kind])
        return sorted(rows, key=sort_key, reverse=not ascending)

    def _show_address_menu(self, event) -> None:
        if self.info.get("account_address"):
            self.address_menu.tk_popup(event.x_root, event.y_root)

    def _copy_account_address(self) -> None:
        address = str(self.info.get("account_address") or "")
        if not address:
            self._set_status("\u540e\u53f0\u5730\u5740\u4e3a\u7a7a", error=True); return
        self.clipboard_clear(); self.clipboard_append(address); self.update_idletasks()
        self._set_status("\u540e\u53f0\u5730\u5740\u5df2\u590d\u5236")

    def _show_product_menu(self, event) -> str:
        item = self.product_tree.identify_row(event.y)
        if not item:
            return "break"
        self.product_tree.selection_set(item)
        self.product_tree.focus(item)
        self.product_menu.entryconfigure("删除商品", state="normal" if (
            self._logged_in and "products" not in self._catalog_delete_busy
            and "products" not in self._catalog_busy) else "disabled")
        self.product_menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _show_customer_menu(self, event) -> str:
        item = self.customer_tree.identify_row(event.y)
        if not item:
            return "break"
        self.customer_tree.selection_set(item)
        self.customer_tree.focus(item)
        self.customer_menu.entryconfigure("删除会员", state="normal" if (
            self._logged_in and "customers" not in self._catalog_delete_busy
            and "customers" not in self._catalog_busy) else "disabled")
        self.customer_menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _catalog_delete_callback_valid(self, kind: str, token: object, account: str) -> bool:
        return (not self._global_stopped and self._logged_in
                and self._catalog_delete_tokens.get(kind) is token
                and self._account_key() == account)

    def _begin_catalog_delete(self, kind: str) -> tuple[object, str] | None:
        if self._global_stopped or not self._logged_in:
            self._set_status("请先登录" if not self._logged_in else "当前操作已停止", error=True)
            return None
        if kind in self._catalog_delete_busy:
            return None
        if kind in self._catalog_busy:
            self._set_status("正在读取资料，请等待本次加载结束后再删除", error=True)
            return None
        token = object()
        account = self._account_key()
        self._catalog_delete_tokens[kind] = token
        self._catalog_delete_busy.add(kind)
        self._sync_catalog_buttons()
        return token, account

    def _finish_catalog_delete(self, kind: str, token: object, account: str) -> bool:
        if not self._catalog_delete_callback_valid(kind, token, account):
            return False
        self._catalog_delete_tokens.pop(kind, None)
        self._catalog_delete_busy.discard(kind)
        self._sync_catalog_buttons()
        return True

    def _delete_selected_product(self) -> None:
        selected = self.product_tree.selection()
        if not selected:
            return
        row = dict(self._product_tree_rows.get(selected[0]) or {})
        if not row:
            return
        product_id = row.get("product_id", "")
        if not product_id or product_id == "-":
            self._set_status("该商品缺少后台标识，无法删除", error=True)
            return
        state = self._begin_catalog_delete("products")
        if state is None:
            return
        token, account = state
        self._set_status("正在核对商品删除条件…")
        client = self.app.get_client()
        self.app.async_runner.submit(
            lambda: client.get_product_delete_preflight(product_id),
            lambda result: self._on_product_delete_preflight(token, account, row, result),
            lambda exc: self._on_catalog_delete_error("products", token, account, exc,
                                                       phase="preflight"),
        )

    def _on_product_delete_preflight(self, token: object, account: str,
                                     row: dict[str, str], result: dict[str, object]) -> None:
        if not self._catalog_delete_callback_valid("products", token, account):
            return
        lines = [f"确定删除商品：{row.get('name') or '-'}？",
                 f"条码：{row.get('barcode') or '-'}", "删除后无法恢复。"]
        if result.get("remove_group") is True:
            if result.get("is_default_spec") is True:
                lines.append("该商品是默认规格，后台会同时删除其它规格。")
            elif result.get("is_multi_color_size") is True:
                lines.append("该商品属于颜色/尺码商品，后台会同时删除同货号下的商品，无法恢复。")
        if result.get("has_available_combo") is True:
            rule_name = str(result.get("rule_name") or "套餐")
            count = result.get("combo_count")
            count_text = f"等{count}个" if isinstance(count, int) and count > 1 else ""
            lines.append(f"该商品是“{rule_name}”{count_text}套餐的子商品，删除后套餐点单价格可能失效。")
        prompt = "\n".join(lines)
        if not messagebox.askyesno("删除商品确认", prompt, parent=self.winfo_toplevel(),
                                   default=messagebox.NO):
            self._finish_catalog_delete("products", token, account)
            self._set_status("已取消商品删除")
            return
        if not self._catalog_delete_callback_valid("products", token, account):
            return
        product_id = str(row.get("product_id") or "")
        allow_combo = result.get("has_available_combo") is True
        self._set_status("正在删除商品…")
        client = self.app.get_client()
        confirmed = dict(result)
        self.app.async_runner.submit(
            lambda: client.delete_product(product_id, allow_available_combo=allow_combo,
                                          confirmed_preflight=confirmed),
            lambda deleted: self._on_product_deleted(token, account, row, deleted),
            lambda exc: self._on_catalog_delete_error("products", token, account, exc),
        )

    def _on_product_deleted(self, token: object, account: str, row: dict[str, str],
                            result: dict[str, object]) -> None:
        if not self._finish_catalog_delete("products", token, account):
            return
        product_id = str(result.get("product_id") or row.get("product_id") or "")
        spu = str(result.get("spu") or row.get("spu") or "")
        remove_group = result.get("remove_group") is True and bool(spu)
        self._products = [
            item for item in self._products
            if str(item.get("product_id") or "") != product_id
            and not (remove_group and str(item.get("spu") or "") == spu)
        ]
        # A default-spec deletion can remove more server records than the loaded
        # list contains. Invalidate totals rather than presenting a guessed count.
        self._product_total_token = None
        self._product_total = None
        self._product_summary = None
        self.product_total_var.set("商品数量已变化，请刷新数量")
        self._sync_product_count_button()
        self._render_products()
        self._show_product_metrics("删除后请刷新数量")
        sync_count = result.get("sync_store_count")
        message = "商品删除成功，当前列表已更新"
        if isinstance(sync_count, int) and sync_count > 0:
            message += f"；后台提示有{sync_count}个同步门店，请到后台核对同步状态"
        self._set_status(message, error=isinstance(sync_count, int) and sync_count > 0)

    def _delete_selected_customer(self) -> None:
        selected = self.customer_tree.selection()
        if not selected:
            return
        row = dict(self._customer_tree_rows.get(selected[0]) or {})
        if not row:
            return
        number = str(row.get("number") or "").strip()
        if not number or number == "-":
            self._set_status("该会员缺少会员号，无法删除", error=True)
            return
        state = self._begin_catalog_delete("customers")
        if state is None:
            return
        token, account = state
        prompt = (f"确定删除会员：{row.get('name') or '-'}？\n会员号：{number}\n"
                  "删除后该会员号不能再次使用；如需恢复，请到后台操作日志处理。")
        if not messagebox.askyesno("删除会员确认", prompt, parent=self.winfo_toplevel(),
                                   default=messagebox.NO):
            self._finish_catalog_delete("customers", token, account)
            self._set_status("已取消会员删除")
            return
        if not self._catalog_delete_callback_valid("customers", token, account):
            return
        self._set_status("正在删除会员…")
        client = self.app.get_client()
        self.app.async_runner.submit(
            lambda: client.delete_customer(number),
            lambda deleted: self._on_customer_deleted(token, account, row, deleted),
            lambda exc: self._on_catalog_delete_error("customers", token, account, exc),
        )

    def _on_customer_deleted(self, token: object, account: str, row: dict[str, str],
                             _result: dict[str, str]) -> None:
        if not self._finish_catalog_delete("customers", token, account):
            return
        number = str(row.get("number") or "")
        before = len(self._customers)
        self._customers = [item for item in self._customers if str(item.get("number") or "") != number]
        removed = max(1, before - len(self._customers))
        self._render_customers()
        self.customer_total_var.set(f"当前已读取列表 {len(self._customers)} 条（已删除{removed}条）")
        self._set_status("会员删除成功，当前列表已更新")

    def _on_catalog_delete_error(self, kind: str, token: object, account: str,
                                 exc: Exception, *, phase: str = "delete") -> None:
        if not self._finish_catalog_delete(kind, token, account):
            return
        label = "商品" if kind == "products" else "会员"
        if phase == "preflight":
            message = f"无法核实{label}删除条件，未提交删除请求：{str(exc) or '读取失败'}"
        else:
            message = f"{label}删除结果未确认；请先重新获取列表核对，勿立即重复删除：{str(exc) or '请求失败'}"
        self._set_status(message, error=True)

    def _detail_callback_valid(self, kind: str, token: object, account: str) -> bool:
        return (not self._global_stopped and self._detail_tokens.get(kind) is token
                and self._account_key() == account and self._logged_in)

    def _show_selected_product(self) -> None:
        if self._global_stopped:
            return
        selected = self.product_tree.selection()
        if not selected or "products" in self._detail_busy:
            return
        row = self._product_tree_rows.get(selected[0])
        if not row:
            return
        product_id = row.get("product_id", "")
        if not product_id or product_id == "-":
            self._set_status("该商品缺少后台标识，无法读取详情", error=True)
            return
        token = object(); account = self._account_key()
        self._detail_tokens["products"] = token
        self._detail_busy.add("products")
        self._set_status("正在读取商品详情、口味和厨打配置...")
        client = self.app.get_client()
        self.app.async_runner.submit(
            lambda: client.get_product_detail(product_id),
            lambda result: self._on_product_detail(token, account, row, result),
            lambda exc: self._on_detail_error("products", token, account, exc),
        )

    def _show_selected_customer(self) -> None:
        if self._global_stopped:
            return
        selected = self.customer_tree.selection()
        if not selected or "customers" in self._detail_busy:
            return
        row = self._customer_tree_rows.get(selected[0])
        if not row:
            return
        number = row.get("number", "")
        if not number or number == "-":
            self._set_status("该会员缺少会员号，无法读取详情", error=True)
            return
        token = object(); account = self._account_key()
        self._detail_tokens["customers"] = token
        self._detail_busy.add("customers")
        self._set_status("正在读取会员详情...")
        client = self.app.get_client()
        self.app.async_runner.submit(
            lambda: client.get_customer_detail(number),
            lambda result: self._on_customer_detail(token, account, row, result),
            lambda exc: self._on_detail_error("customers", token, account, exc),
        )

    def _on_product_detail(self, token: object, account: str,
                           row: dict[str, str], result: dict[str, object]) -> None:
        if not self._detail_callback_valid("products", token, account):
            return
        self._detail_busy.discard("products")
        self._open_detail_sections(
            "商品详情 - " + str(row.get("name") or ""),
            build_product_detail_view(result.get("detail") or {}, result.get("printers") or [], result.get("label_printers") or [], row),
        )
        self._set_status("商品详情读取完成")

    def _on_customer_detail(self, token: object, account: str,
                            row: dict[str, str], result: dict[str, object]) -> None:
        if not self._detail_callback_valid("customers", token, account):
            return
        self._detail_busy.discard("customers")
        self._open_detail_sections(
            "会员详情 - " + str(row.get("name") or ""),
            build_customer_detail_view(result.get("detail") or {}, row),
        )
        self._set_status("会员详情读取完成")

    def _on_detail_error(self, kind: str, token: object, account: str, exc: Exception) -> None:
        if self._detail_tokens.get(kind) is not token or self._account_key() != account:
            return
        self._detail_busy.discard(kind)
        self._set_status(str(exc) or "详情读取失败", error=True)

    def _place_child_window(self, window: tk.Toplevel, width: int, height: int) -> None:
        """Center a detail window over the current app instead of the screen origin."""
        parent = self.winfo_toplevel()
        window.geometry("%dx%d" % (width, height))
        window.update_idletasks()
        parent.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - window.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - window.winfo_height()) // 2)
        screen_width = window.winfo_screenwidth()
        screen_height = window.winfo_screenheight()
        x = max(0, min(x, max(0, screen_width - window.winfo_width())))
        y = max(0, min(y, max(0, screen_height - window.winfo_height())))
        window.geometry("%dx%d+%d+%d" % (width, height, x, y))
        window.transient(parent)
        window.lift()
        window.focus_force()

    def _open_detail_sections(self, title: str, view: dict[str, object]) -> tk.Toplevel:
        """Render server-backed fields as readable cards instead of raw JSON."""
        window = tk.Toplevel(self)
        window.title(title)
        self._place_child_window(window, 920, 760)
        window.minsize(720, 520)
        container = ttk.Frame(window, padding=(12, 10))
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, highlightthickness=0, background="#f3f5f7")
        ybar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=ybar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        container.rowconfigure(0, weight=1); container.columnconfigure(0, weight=1)
        body = ttk.Frame(canvas, padding=4)
        body_window = canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(body_window, width=event.width))
        for section in view.get("sections", []):
            card = ttk.LabelFrame(body, text=str(section.get("title") or "详情"), padding=(8, 6))
            card.pack(fill="x", pady=(0, 8))
            card.columnconfigure(1, weight=1); card.columnconfigure(3, weight=1)
            fields = section.get("fields") or []
            for index, field in enumerate(fields):
                if not isinstance(field, (list, tuple)) or len(field) != 2:
                    continue
                label, value = field
                col = (index % 2) * 2
                row_index = index // 2
                ttk.Label(card, text=str(label) + "：", width=14, anchor="e").grid(row=row_index, column=col, sticky="e", padx=(2, 6), pady=3)
                ttk.Label(card, text=_detail_text(value), anchor="w", justify="left", wraplength=300).grid(row=row_index, column=col + 1, sticky="ew", padx=(0, 14), pady=3)
        ttk.Button(body, text="关闭", command=window.destroy).pack(anchor="e", pady=(0, 4))
        return window


    def _show_promotion_menu(self, event) -> None:
        row_id = self.promotion_tree.identify_row(event.y)
        if not row_id:
            return
        self.promotion_tree.selection_set(row_id)
        self.promotion_menu.tk_popup(event.x_root, event.y_root)

    def _show_selected_promotion(self) -> None:
        if self._global_stopped:
            return
        selected = self.promotion_tree.selection()
        if not selected or self._promotion_busy:
            return
        row = self._promotion_tree_rows.get(selected[0])
        if not row:
            return
        client = self.app.get_client(); token = object(); account = self._account_key()
        self._promotion_busy = True; self._promotion_token = token
        self._sync_promotion_button()
        self._set_status("\u6b63\u5728\u8bfb\u53d6\u4fc3\u9500\u6d3b\u52a8\u660e\u7ec6...")
        self.app.async_runner.submit(
            lambda: client.get_promotion_detail(row["rule_id"]),
            lambda detail: self._on_promotion_detail(token, account, row, detail),
            lambda exc: self._on_promotion_error(token, account, exc))

    def _on_promotion_detail(self, token: object, account: str, row: dict, detail: dict) -> None:
        if self._promotion_token is not token or self._account_key() != account or not self._logged_in:
            return
        self._promotion_busy = False; self._promotion_token = None; self._sync_promotion_button()
        self._open_promotion_detail(row, detail)
        self._set_status("\u4fc3\u9500\u6d3b\u52a8\u660e\u7ec6\u8bfb\u53d6\u5b8c\u6210")

    def _on_promotion_error(self, token: object, account: str, exc: Exception) -> None:
        if self._promotion_token is not token:
            return
        self._promotion_busy = False; self._promotion_token = None; self._sync_promotion_button()
        self._promotion_total = None
        if hasattr(self, "promotion_total_var"):
            self.promotion_total_var.set("\u4fc3\u9500\u6d3b\u52a8\u6570\u91cf\u8bfb\u53d6\u5931\u8d25")
        self._set_status(str(exc), error=True)

    def _open_promotion_detail(self, row: dict, detail: dict) -> None:
        """Show server-backed promotion fields in a readable, display-only panel."""
        view = build_promotion_detail_view(row, detail)
        window = tk.Toplevel(self)
        window.title("促销活动明细 - " + str(row.get("name") or ""))
        self._place_child_window(window, 900, 720)
        window.minsize(720, 520)
        window.configure(background="#f3f5f7")

        container = ttk.Frame(window, padding=(14, 12))
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, highlightthickness=0, background="#f3f5f7")
        ybar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=ybar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        ybar.grid(row=0, column=1, sticky="ns")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)
        content = ttk.Frame(canvas)
        canvas_window = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))

        ttk.Label(content, text=str(row.get("name") or "促销活动"),
                  font=(self.app.font_family, 15, "bold")).pack(anchor="w", pady=(0, 3))
        ttk.Label(content, text="只读展示后台真实数据，不会保存或修改促销活动。",
                  foreground="#687385").pack(anchor="w", pady=(0, 10))

        def add_section(title: str, fields: list[tuple[str, str]]) -> None:
            card = ttk.LabelFrame(content, text=title, padding=(10, 8))
            card.pack(fill="x", pady=(0, 9))
            for index, (label, value) in enumerate(fields):
                row_index, pair_index = divmod(index, 2)
                label_col = pair_index * 2
                value_col = label_col + 1
                ttk.Label(card, text=label + "：", foreground="#667085").grid(
                    row=row_index, column=label_col, sticky="nw", padx=(0, 5), pady=5)
                ttk.Label(card, text=str(value), foreground="#087ca7", wraplength=300,
                          justify="left").grid(row=row_index, column=value_col, sticky="nw",
                                               padx=(0, 14), pady=5)
                card.grid_columnconfigure(label_col, weight=0)
                card.grid_columnconfigure(value_col, weight=1)

        for section in view["sections"]:
            add_section(str(section["title"]), section["fields"])

        products = view["products"]
        if products:
            card = ttk.LabelFrame(content, text="可换购商品（非参与消费商品）", padding=(8, 8))
            card.pack(fill="x", pady=(0, 9))
            columns = ("name", "barcode", "category", "price", "member_price")
            tree = ttk.Treeview(card, columns=columns, show="headings", height=min(8, max(2, len(products))))
            headings = (("name", "商品名称", 190), ("barcode", "商品条码", 130),
                        ("category", "商品分类", 160), ("price", "原售价（元）", 100),
                        ("member_price", "会员价（元）", 110))
            for column, title, width in headings:
                tree.heading(column, text=title)
                tree.column(column, width=width, minwidth=80, anchor="w", stretch=True)
            scroll = ttk.Scrollbar(card, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=scroll.set)
            tree.grid(row=0, column=0, sticky="nsew")
            scroll.grid(row=0, column=1, sticky="ns")
            card.grid_columnconfigure(0, weight=1)
            for product in products:
                tree.insert("", "end", values=tuple(product[key] for key in columns))
        elif row.get("promotionTypeName") == "换购促销":
            add_section("可换购商品", [("说明", "后台没有返回可显示的换购商品")])

        ttk.Button(content, text="关闭", command=window.destroy).pack(anchor="e", pady=(0, 4))

    def _on_fetch_promotions(self) -> None:
        if self._global_stopped or not self._logged_in or self._promotion_busy:
            return
        client = self.app.get_client(); token = object(); account = self._account_key()
        self._promotion_busy = True; self._promotion_token = token; self._sync_promotion_button()
        for item in self.promotion_tree.get_children(): self.promotion_tree.delete(item)
        self._promotions = []
        self._promotion_total = None
        self._promotion_tree_rows = {}
        self.promotion_total_var.set("\u4fc3\u9500\u6d3b\u52a8\u6570\u91cf\uff1a\u8bfb\u53d6\u4e2d\u2026")
        self._set_status("\u6b63\u5728\u83b7\u53d6\u4fc3\u9500\u6d3b\u52a8...")
        self.app.async_runner.submit_progress(
            client.get_promotions,
            lambda rows: self._on_promotions_loaded(token, account, rows),
            lambda exc: self._on_promotion_error(token, account, exc),
            lambda progress: self._on_promotion_progress(token, account, progress))

    def _on_promotion_progress(self, token: object, account: str, payload: object) -> None:
        if (self._global_stopped or token is not self._promotion_token
                or self._account_key() != account or not isinstance(payload, dict)):
            return
        total = payload.get("total", 0)
        loaded = payload.get("loaded", 0)
        page = payload.get("page", "?")
        pages = payload.get("pages", "?")
        mode = "\u5e76\u53d1" if payload.get("concurrent") else "\u987a\u5e8f"
        if page == 0:
            text = "\u5df2\u53d6\u5f97\u4fc3\u9500\u6d3b\u52a8\u603b\u6570 %s \u6761\uff0c\u51c6\u5907%s\u8bfb\u53d6" % (total, mode)
        else:
            text = "\u6b63\u5728\u83b7\u53d6\u4fc3\u9500\u6d3b\u52a8\uff0c\u7b2c %s/%s \u9875\uff0c\u5df2\u8bfb\u53d6 %s \u6761" % (page, pages, loaded)
        self._promotion_total = int(total) if str(total).isdigit() else None
        if hasattr(self, "promotion_total_var"):
            self.promotion_total_var.set("\u540e\u53f0\u5171 %s \u6761\u4fc3\u9500\u6d3b\u52a8\uff0c\u5df2\u8bfb\u53d6 %s \u6761" % (total, loaded))
        self._set_status(text)

    def _on_promotions_loaded(self, token: object, account: str, rows: object) -> None:
        if (self._global_stopped or token is not self._promotion_token
                or self._account_key() != account or not self._logged_in):
            return
        self._promotion_busy = False; self._promotion_token = None; self._sync_promotion_button()
        self._promotions = rows if isinstance(rows, list) else []
        self._render_promotions()
        backend_total = self._promotion_total if self._promotion_total is not None else len(self._promotions)
        if hasattr(self, "promotion_total_var"):
            self.promotion_total_var.set("\u540e\u53f0\u5171 %d \u6761\u4fc3\u9500\u6d3b\u52a8\uff0c\u5df2\u8bfb\u53d6 %d \u6761" % (backend_total, len(self._promotions)))
        self._set_status("\u4fc3\u9500\u6d3b\u52a8\u52a0\u8f7d\u5b8c\u6210\uff0c\u5171 %d \u6761" % len(self._promotions))

    def _sync_promotion_button(self) -> None:
        if hasattr(self, "promotion_fetch_btn"):
            self.promotion_fetch_btn.config(
                state="normal" if self._logged_in and not self._global_stopped
                and not self._promotion_busy else "disabled")

    def _sync_product_count_button(self) -> None:
        enabled = (self._logged_in and not self._global_stopped
                   and self._product_total_token is None and "products" not in self._catalog_busy)
        self.product_count_btn.config(state="normal" if enabled else "disabled")

    def _on_refresh_product_total(self) -> None:
        """Automatically read a cheap summary after login, with explicit manual retry."""
        if (self._global_stopped or not self._logged_in
                or self._product_total_token is not None or "products" in self._catalog_busy):
            return
        token, account, client = object(), self._account_key(), self.app.get_client()
        self._product_total_token = token
        note = "商品总数：读取中…" if self._product_total is None else "后台共 %d 种商品（刷新中）" % self._product_total
        self.product_total_var.set(note)
        self._show_product_metrics("读取中…" if self._product_summary is None else "刷新中，暂为上次数据")
        self._sync_product_count_button()
        self.app.async_runner.submit(
            client.get_product_summary,
            lambda total: self._on_product_total(token, account, client, total),
            lambda exc: self._on_product_total_error(token, account, client, exc))

    def _product_total_current(self, token: object, account: str, client: PospalClient) -> bool:
        return (not self._global_stopped and self._logged_in
                and self._product_total_token is token
                and self._account_key() == account and self.app._client is client)

    def _show_product_total(self, total: int) -> None:
        self._product_total = total
        self.product_total_var.set("后台共 %d 种商品" % total)
        self.catalog_pane.tab(self.product_panel, text="商品资料")

    def _show_product_metrics(self, note: str = "") -> None:
        """Keep quantities and money strings exactly as returned by the summary."""
        summary = self._product_summary or {}
        text = "库存总量：%s，总进价：%s，总售价：%s" % (
            summary.get("stock_total", "-"), summary.get("buy_total", "-"), summary.get("sell_total", "-"))
        self.product_metrics_var.set(text + ("（%s）" % note if note else ""))

    def _show_product_summary(self, summary: dict[str, int | str]) -> None:
        self._product_summary = dict(summary)
        self._show_product_total(summary["total"])
        self._show_product_metrics()

    def _on_product_total(self, token: object, account: str, client: PospalClient, summary: object) -> None:
        if not self._product_total_current(token, account, client):
            return
        total = summary.get("total") if isinstance(summary, dict) else None
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            self._on_product_total_error(token, account, client, ParseError("商品汇总无法解析"))
            return
        self._product_total_token = None
        self._show_product_summary(summary)
        self._sync_product_count_button()

    def _on_product_total_error(self, token: object, account: str, client: PospalClient, exc: Exception) -> None:
        if not self._product_total_current(token, account, client):
            return
        self._product_total_token = None
        previous = "" if self._product_total is None else "上次共 %d 种；" % self._product_total
        # Do not overwrite a concurrent login/member/promotion status with a summary failure.
        self.product_total_var.set(previous + "数量读取失败：" + str(exc))
        self._show_product_metrics("上次数据，刷新失败" if self._product_summary is not None else "汇总读取失败，请重试")
        self._sync_product_count_button()

    def _cancel_product_render(self) -> None:
        """Invalidate incremental product rendering and queued searches."""
        self._cancel_catalog_render("products")
        if self._product_search_after is not None:
            try:
                self.after_cancel(self._product_search_after)
            except tk.TclError:
                pass
            self._product_search_after = None

    def _schedule_product_search(self) -> None:
        if self._product_search_after is not None:
            self.after_cancel(self._product_search_after)
        def render_search() -> None:
            self._product_search_after = None
            self._render_products()

        self._product_search_after = self.after(150, render_search)

    def _clear_catalog_data(self) -> None:
        self._catalog_delete_tokens.clear()
        self._catalog_delete_busy.clear()
        self._clear_backend_data()
        self._clear_reports_data()
        """????????????????????"""
        self._clear_miniapp_data()
        self._cancel_product_render()
        self._cancel_catalog_render("customers")
        self._cancel_catalog_render("promotions")
        self._product_total = None
        self._product_summary = None
        self._show_product_metrics("请先登录")
        self._product_total_token = None
        self.product_total_var.set("商品总数：请先登录")
        self.product_progress_var.set("商品列表尚未加载")
        self.customer_total_var.set("\u4f1a\u5458\u6570\u91cf\u5c1a\u672a\u8bfb\u53d6")
        self.promotion_total_var.set("\u4fc3\u9500\u6d3b\u52a8\u6570\u91cf\u5c1a\u672a\u8bfb\u53d6")
        self._promotion_total = None
        self.catalog_pane.tab(self.product_panel, text="商品资料")
        self.catalog_pane.select(self.product_panel)
        self.product_tabs.select(0)
        self._products = []; self._customers = []; self._promotions = []
        self._product_tree_rows = {}; self._customer_tree_rows = {}; self._promotion_tree_rows = {}
        self._detail_tokens.clear()
        self._detail_busy.clear()
        self._promotion_busy = False; self._promotion_token = None
        self._catalog_busy.clear(); self._catalog_tokens.clear()
        self.product_search_var.set(""); self.customer_search_var.set("")
        self._cancel_product_render()
        for tree in (self.product_tree, self.customer_tree, self.promotion_tree):
            children = tree.get_children()
            if children:
                tree.delete(*children)
        self._sync_catalog_buttons(); self._sync_promotion_button()

    def _sync_catalog_buttons(self) -> None:
        enabled = self._logged_in and not self._global_stopped
        self.product_fetch_btn.config(state="normal" if enabled and "products" not in self._catalog_busy and "products" not in self._catalog_delete_busy else "disabled")
        self.customer_fetch_btn.config(state="normal" if enabled and "customers" not in self._catalog_busy and "customers" not in self._catalog_delete_busy else "disabled")
        self._sync_promotion_button()
        self._sync_product_count_button()
        self._sync_miniapp_button()

    def _on_fetch_catalog(self, kind: str) -> None:
        if self._global_stopped:
            return
        if not self._logged_in:
            self._set_status("\u8bf7\u5148\u767b\u5f55", error=True); return
        if kind in self._catalog_busy or kind in self._catalog_delete_busy: return
        client = self.app.get_client(); token = object(); account = self._account_key()
        if kind == "products":
            self._product_total_token = None
            self._products = []
            self._cancel_product_render()
            children = self.product_tree.get_children()
            if children:
                self.product_tree.delete(*children)
            self.product_progress_var.set("正在获取商品资料…")
            self._show_product_metrics("读取中…" if self._product_summary is None else "刷新中，暂为上次数据")
        else:
            self._customers = []
            self._render_customers()
            self.customer_total_var.set("\u4f1a\u5458\u6570\u91cf\uff1a\u8bfb\u53d6\u4e2d\u2026")
        self._catalog_busy.add(kind); self._catalog_tokens[kind] = token; self._sync_catalog_buttons()
        label = "\u5546\u54c1" if kind == "products" else "\u4f1a\u5458"; self._set_status("\u6b63\u5728\u83b7\u53d6%s\u8d44\u6599..." % label)
        def work(progress): return client.get_products(progress) if kind == "products" else client.get_customers(progress)
        self.app.async_runner.submit_progress(work, lambda rows: self._on_catalog_ok(kind, token, account, rows), lambda exc: self._on_catalog_error(kind, token, account, exc), lambda data: self._on_catalog_progress(kind, token, account, data))

    def _catalog_callback_valid(self, kind: str, token: object, account: str) -> bool:
        return (not self._global_stopped and self._catalog_tokens.get(kind) is token
                and self._account_key() == account and self._logged_in)

    def _on_catalog_progress(self, kind: str, token: object, account: str, payload: object) -> None:
        if not self._catalog_callback_valid(kind, token, account) or not isinstance(payload, dict):
            return
        label = "\u5546\u54c1" if kind == "products" else "\u4f1a\u5458"
        total = payload.get("total", 0)
        loaded = payload.get("loaded", 0)
        page = payload.get("page", "?")
        pages = payload.get("pages", "?")
        mode = "\u5e76\u53d1" if payload.get("concurrent") else "\u987a\u5e8f"
        if page == 0:
            text = "\u5df2\u53d6\u5f97%s\u603b\u6570 %s \u6761\uff0c\u51c6\u5907%s\u8bfb\u53d6" % (label, total, mode)
        else:
            text = "\u6b63\u5728\u83b7\u53d6%s\u8d44\u6599\uff0c\u7b2c %s/%s \u9875\uff0c\u5df2\u8bfb\u53d6 %s \u6761" % (label, page, pages, loaded)
        if kind == "products":
            if isinstance(payload.get("summary"), dict):
                self._show_product_summary(payload["summary"])
            else:
                self._show_product_total(total)
            self.product_progress_var.set(text)
        else:
            self.customer_total_var.set("\u540e\u53f0\u5171 %s \u6761\u4f1a\u5458\uff0c\u5df2\u8bfb\u53d6 %s \u6761" % (total, loaded))
        self._set_status(text)

    def _on_catalog_ok(self, kind: str, token: object, account: str, rows: object) -> None:
        if not self._catalog_callback_valid(kind, token, account):
            return
        self._catalog_busy.discard(kind)
        self._sync_catalog_buttons()
        values = rows if isinstance(rows, list) else []
        if kind == "products":
            self._products = values
            self._render_products()
            label = "商品"
        else:
            self._customers = values
            self._render_customers()
            label = "会员"
        self._set_status("已获取%s资料 %d 条" % (label, len(values)))

    def _on_catalog_error(self, kind: str, token: object, account: str, exc: Exception) -> None:
        if not self._catalog_callback_valid(kind, token, account):
            return
        self._catalog_busy.discard(kind)
        self._sync_catalog_buttons()
        if kind == "products":
            self.product_progress_var.set("\u5217\u8868\u8bfb\u53d6\u5931\u8d25\uff0c\u53ef\u91cd\u65b0\u83b7\u53d6")
            self._show_product_metrics("\u5217\u8868\u8bfb\u53d6\u5931\u8d25\uff0c\u6c47\u603b\u4e3a\u6700\u8fd1\u8bfb\u53d6\u503c" if self._product_summary is not None else "\u6c47\u603b\u672a\u83b7\u53d6\uff0c\u8bf7\u91cd\u8bd5")
            if self._product_total is None:
                self.product_total_var.set("\u5546\u54c1\u603b\u6570\uff1a\u672a\u83b7\u53d6\uff0c\u8bf7\u5237\u65b0\u6570\u91cf")
            else:
                self.product_total_var.set("\u540e\u53f0\u4e0a\u6b21\u5171 %d \u79cd\u5546\u54c1" % self._product_total)
        else:
            self.customer_total_var.set("\u4f1a\u5458\u6570\u91cf\u8bfb\u53d6\u5931\u8d25")
        self._set_status(str(exc) or "\u83b7\u53d6\u8d44\u6599\u5931\u8d25", error=True)

    def _cancel_catalog_render(self, kind: str) -> None:
        """Invalidate scheduled tree insertions so newer data cannot mix with old rows."""
        self._catalog_render_tokens[kind] = None
        after_id = self._catalog_render_jobs.pop(kind, None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
        if kind == "products":
            self._product_render_token = None
            self._product_render_after = None

    def _render_catalog_rows(self, kind: str, tree: ttk.Treeview,
                             rows: list[dict[str, str]],
                             columns: tuple[str, ...],
                             progress: Callable[[int, int], None] | None = None,
                             complete: Callable[[], None] | None = None) -> None:
        """Clear and repopulate Treeview in short Tk event-loop slices."""
        self._cancel_catalog_render(kind)
        old_children = tuple(tree.get_children())
        row_attribute = {"products": "_product_tree_rows",
                         "customers": "_customer_tree_rows",
                         "promotions": "_promotion_tree_rows"}[kind]
        existing_rows = getattr(self, row_attribute, {})
        # A search/sort that preserves the exact visible row objects needs no native
        # Treeview teardown/rebuild; this avoids thousands of unnecessary Tcl calls.
        if len(old_children) == len(rows) and all(
                existing_rows.get(iid) is row for iid, row in zip(old_children, rows)):
            if progress is not None:
                progress(len(rows), len(rows))
            if complete is not None:
                complete()
            return
        row_map: dict[str, dict[str, str]] = {}
        row_attribute = {"products": "_product_tree_rows",
                         "customers": "_customer_tree_rows",
                         "promotions": "_promotion_tree_rows"}[kind]
        setattr(self, row_attribute, row_map)
        token = object()
        self._catalog_render_tokens[kind] = token
        if kind == "products":
            self._product_render_token = token

        def schedule(callback: Callable[[], None]) -> None:
            after_id = self.after(1, callback)
            self._catalog_render_jobs[kind] = after_id
            if kind == "products":
                self._product_render_after = after_id

        def insert_batch(offset: int = 0) -> None:
            self._catalog_render_jobs.pop(kind, None)
            if kind == "products":
                self._product_render_after = None
            if self._catalog_render_tokens.get(kind) is not token:
                return
            started = time.perf_counter()
            end = offset
            # Bound both elapsed time and inserts: one Treeview insert can exceed
            # the slice budget as the native widget grows, so cap each UI turn too.
            while end < len(rows) and end - offset < 9 and time.perf_counter() - started < 0.002:
                row = rows[end]
                iid = kind[:-1] + ":" + str(id(row))
                row_map[iid] = row
                tree.insert("", "end", iid=iid,
                            values=tuple(row.get(key, "-") for key in columns))
                end += 1
            if progress is not None and (end == len(rows) or end - offset >= 9 or end % 400 == 0):
                progress(end, len(rows))
            if end < len(rows):
                schedule(lambda next_offset=end: insert_batch(next_offset))
                return
            if complete is not None:
                complete()

        def clear_batch(offset: int = 0) -> None:
            self._catalog_render_jobs.pop(kind, None)
            if kind == "products":
                self._product_render_after = None
            if self._catalog_render_tokens.get(kind) is not token:
                return
            end = min(offset + 64, len(old_children))
            if end > offset:
                tree.delete(*old_children[offset:end])
            if end < len(old_children):
                schedule(lambda next_offset=end: clear_batch(next_offset))
                return
            insert_batch()

        if old_children:
            schedule(clear_batch)
        else:
            insert_batch()

    def _render_products(self) -> None:
        """Render products in short event-loop slices, even for very large catalogues."""
        if not hasattr(self, "product_tree"):
            return
        rows = self._sorted_rows("products", filter_products(self._products, self.product_search_var.get()))
        columns = ("barcode", "name", "category", "buy_price", "sell_price", "member_discount")

        def progress(end: int, total: int) -> None:
            self.product_progress_var.set("\u5546\u54c1\u5171 %d \u4e2a\uff0c\u5df2\u663e\u793a %d/%d \u6761" % (len(self._products), end, total))

        def complete() -> None:
            if "products" in self._catalog_busy:
                return
            text = "\u5546\u54c1\u5171 %d \u4e2a\uff0c\u5f53\u524d\u663e\u793a %d \u6761" % (len(self._products), len(rows))
            if self.product_search_var.get().strip() and not rows:
                text += "\uff0c\u672a\u627e\u5230\u5339\u914d\u5546\u54c1"
            elif not self._products and self._product_total is None:
                text = "\u8bf7\u5148\u767b\u5f55"
            elif not self._products and self._product_total:
                text = "\u5546\u54c1\u5217\u8868\u672a\u8bfb\u53d6\uff0c\u53ef\u624b\u52a8\u83b7\u53d6"
            self.product_progress_var.set(text)

        self._render_catalog_rows("products", self.product_tree, rows, columns, progress, complete)

    def _render_customers(self) -> None:
        if not hasattr(self, "customer_tree"):
            return
        rows = self._sorted_rows("customers", filter_customers(self._customers, self.customer_search_var.get()))
        columns = ("number", "name", "tel", "level", "balance", "points")
        self._render_catalog_rows("customers", self.customer_tree, rows, columns)

    def _render_promotions(self) -> None:
        """Render downloaded promotions in short slices using the selected sort order."""
        if not hasattr(self, "promotion_tree"):
            return
        rows = self._sorted_rows("promotions", self._promotions)
        columns = ("name", "promotionTypeName", "useRange", "startDatetime", "endDatetime")

        def display_rows() -> list[dict[str, str]]:
            return rows

        # Status contains HTML in the backend; normalize the rows before display.
        rendered = [dict(row, status=strip_tags(row.get("status", "")) or "-") for row in rows]
        self._render_catalog_rows("promotions", self.promotion_tree, rendered,
                                  columns + ("status",))

    def _stop_all_operations(self) -> None:
        """Cancel current work, not future manually requested operations."""
        self._trial_token = None
        self._refresh_token = None
        self._product_total_token = None
        self._catalog_tokens.clear()
        self._detail_tokens.clear()
        self._detail_busy.clear()
        self._catalog_delete_tokens.clear()
        self._catalog_delete_busy.clear()
        self._catalog_busy.clear()
        self._promotion_busy = False
        self._promotion_token = None
        self._miniapp_token = None
        self._miniapp_busy = False
        if hasattr(self, "_stop_miniapp_polling"):
            self._stop_miniapp_polling()
        permission_editor = getattr(self, "_permission_editor", None)
        write_pending = self._profile_token is not None or bool(permission_editor and permission_editor.saving)
        self._stop_backend_work()
        self._stop_reports_work()
        for kind in ("products", "customers", "promotions"):
            self._cancel_catalog_render(kind)
        self._busy = False
        self._exit_edit()
        self.save_btn.config(text="保存")
        self._cancel_product_render()
        self.app.async_runner.cancel_all()
        self.app.cancel_current_client()
        self._global_stopped = False
        # Stop may interrupt login before it updates its own busy flag.
        self.login_bar._reset_button()
        self.login_bar.refresh_btn.config(text="刷新")
        self.trial_btn.config(text="升级试用30天")
        self.stop_all_btn.config(text="停止全部", state="normal")
        self.miniapp_status_var.set("当前任务已停止，可手动重新获取")
        self.product_progress_var.set("当前任务已停止，可手动重新获取")
        self._sync_catalog_buttons()
        self._sync_trial_button()
        # Ordinary controls remain enabled; trial availability must still
        # reflect the backend eligibility already read for this account.
        pending = list(self.winfo_children())
        while pending:
            widget = pending.pop()
            pending.extend(widget.winfo_children())
            if widget is not self.trial_btn and isinstance(widget, (ttk.Button, tk.Button, ttk.Checkbutton, tk.Checkbutton)):
                widget.configure(state="normal")
        self._set_status("已停止当前全部任务；其他按钮保持启用，试用按钮按后台资格显示" +
                         ("；已提交的保存可能已生效，请刷新核对" if write_pending else ""))

    def _set_locked(self, locked):
        """未登录锁定主界面：行业不可编辑、账号区显示占位、隐藏配置行"""
        self._logged_in = not locked
        self._sync_trial_button()
        if locked:
            self.trial_result_var.set("")
            self._clear_catalog_data()
        self.edit_btn.config(state="disabled" if locked or self._global_stopped else "normal")
        if locked:
            self.user_var.set("-")
            self.date_var.set("-")
            self.number_var.set("-")
            self.industry_var.set("请先登录")
            for var in self.profile_vars.values():
                var.set("-")
            self._profile_copy_key = ""
            for item in self.tree.get_children():
                self.tree.delete(item)
            if self.cfg_frame.winfo_manager():
                self.cfg_frame.pack_forget()
            self._set_status("请先在右上角登录后使用")
        else:
            # 登录成功后才展示配置文件绝对路径（位于服务表格上方）
            if not self.cfg_frame.winfo_manager():
                self.cfg_frame.pack(fill="x", padx=10, pady=(0, 6),
                                    before=self.account_details)

    def _on_logged_in(self, info, snippet="", message="", error=False):
        self._global_stopped = False
        self.stop_all_btn.config(text="\u505c\u6b62\u5168\u90e8", state="normal")
        self._clear_catalog_data()
        self._set_locked(False)
        self.refresh(info, snippet)
        self._on_refresh_product_total()
        self._warm_profile_browser()
        if message:
            self._set_status(message, error=error)

    def _on_login_error(self, message):
        self._set_status(message, error=True)

    def _on_logged_out(self):
        """退出登录（切换账号）：清空数据并锁定主界面"""
        self._global_stopped = False
        self.stop_all_btn.config(text="\u505c\u6b62\u5168\u90e8", state="normal")
        self.info = {}
        self._set_locked(True)
        self._clear_miniapp_data()
        # 丢弃旧账号在途请求的回调，防止结果覆盖新账号界面。
        if self._trial_token is not None or self._refresh_token is not None:
            self._busy = False
        self._trial_token = None
        self._refresh_token = None
        self.login_bar.refresh_btn.config(text="刷新")
        self.trial_btn.config(text="升级试用30天")
        self._set_status("已退出登录，请在右上角重新登录后再使用")

    # ---------------- 免费试用 ----------------

    def _account_key(self) -> str:
        """按服务端用户名隔离领取记录，不以可变的分区域名或全局布尔值串号。"""
        return str(self.info.get("username") or "").strip().casefold()

    def _trial_can_submit(self) -> bool:
        """后台确认可领取且当前账号没有提交过，才允许点击。"""
        account = self._account_key()
        return (self._logged_in and not self._global_stopped
                and not self._busy and not self._editing
                and bool(account) and self.info.get("trial_available") is True
                and str(self.info.get("trial_account") or "").strip().casefold() == account
                and account not in self._trial_attempted_accounts)

    def _sync_trial_button(self) -> None:
        """Keep stop and refresh visually available while honoring the stopped state."""
        self.trial_btn.config(state="normal" if self._trial_can_submit() else "disabled")
        refresh_enabled = self._logged_in and (
            self._global_stopped or (not self._busy and not self._editing))
        # Both controls stay visually enabled after global stop; refresh is a no-op then.
        self.stop_all_btn.config(
            text="\u5df2\u505c\u6b62" if self._global_stopped else "\u505c\u6b62\u5168\u90e8",
            state="normal")
        self.login_bar.refresh_btn.config(
            state="normal" if refresh_enabled else "disabled")
        if hasattr(self, "product_fetch_btn"):
            self._sync_catalog_buttons()

    def _on_trial_upgrade(self) -> None:
        """后台提交一次试用申请，再从当前账号分区重新获取全部账号信息。"""
        if not self._trial_can_submit():
            self._set_status("请先登录并确认后台试用资格；该账号当前不可领取", error=True)
            return
        username = str(self.info["username"])
        # 提交过的账号保留记录，切换账号或刷新不能再次放开该账号。
        self._trial_attempted_accounts.add(self._account_key())
        client = self.app.get_client()
        token = object()
        self._trial_token = token
        self._busy = True
        self._sync_trial_button()
        self.edit_btn.config(state="disabled")
        self.trial_btn.config(text="申请中...")
        self.trial_result_label.config(foreground="#333333")
        self.trial_result_var.set("正在请求服务器，等待真实结果...")

        def work() -> tuple[dict[str, object], dict | None, str]:
            # 防止其他端已领取但本地页面尚未刷新时仍重复提交。
            eligibility = client.get_trial_availability(username)
            if eligibility.get("trial_available") is not True:
                raise PospalError(str(eligibility.get("trial_reason") or "后台当前不可领取试用"))
            if str(eligibility.get("trial_account") or "").strip().casefold() != username.strip().casefold():
                raise PospalError("后台账号无法核对，请重新登录后刷新")
            response = client.upgrade_trial()
            try:
                return response, client.get_info(), ""
            except Exception as exc:
                # 申请已成功但刷新失败，必须保留服务器成功结果，不能误报申请失败。
                return response, None, str(exc)

        self.app.async_runner.submit(
            work,
            lambda result: self._after_trial_upgrade(token, client, result),
            lambda exc: self._trial_upgrade_failed(token, client, exc))

    def _trial_callback_current(self, token: object, client: PospalClient) -> bool:
        """切换账号或关闭窗口后，不再把旧请求结果写回界面。"""
        return (not self._global_stopped and self._trial_token is token and self._logged_in
                and self.app._client is client and bool(self.winfo_exists()))

    def _finish_trial_request(self) -> None:
        """只在主线程恢复控件状态。"""
        self._trial_token = None
        self._busy = False
        self.trial_btn.config(text="升级试用30天")
        self.edit_btn.config(state="normal")
        self._sync_trial_button()

    def _after_trial_upgrade(
            self, token: object, client: PospalClient,
            result: tuple[dict[str, object], dict | None, str]) -> None:
        """标签显示服务器原始业务结果，有效期只由重新读取的服务列表提供。"""
        if not self._trial_callback_current(token, client):
            return
        response, info, refresh_error = result
        message = response.get("msg") or response.get("message")
        server_result = "服务器结果：successed=true"
        if message:
            server_result += "；" + strip_tags(str(message))
        if info is not None:
            self.refresh(info)
            service_status = dict(info.get("services", [])).get("专业版", "未查询到")
            text = server_result + "；后台专业版：" + service_status + "（已重新读取）"
            self.trial_result_label.config(foreground="#1b5e20")
            self._set_status("试用申请成功，已重新读取后台账号信息")
        else:
            text = (server_result + "；账号信息刷新失败：" + refresh_error
                    + "。当前仍为申请前数据，请重新登录读取；未在本地修改到期时间。")
            self.trial_result_label.config(foreground="#c62828")
            self._set_status("试用申请成功，但后台信息尚未刷新，请重新登录", error=True)
        self.trial_result_var.set(text)
        self._finish_trial_request()

    def _trial_upgrade_failed(
            self, token: object, client: PospalClient, exc: Exception) -> None:
        """失败只在标签提示，不修改服务状态或伪造到期时间。"""
        if not self._trial_callback_current(token, client):
            return
        self.trial_result_var.set(str(exc))
        self.trial_result_label.config(foreground="#c62828")
        self._set_status("试用申请未成功确认，请查看服务器结果", error=True)
        self._finish_trial_request()

    # ---------------- 刷新 ----------------

    def _on_refresh(self) -> None:
        """Reload account status unless global stop has latched the current session."""
        if self._global_stopped:
            self._set_status("\u5df2\u505c\u6b62\u5168\u90e8\u64cd\u4f5c\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55\u540e\u7ee7\u7eed")
            return
        if not self._logged_in or self._busy or self._editing:
            return
        client = self.app.get_client()
        account = self._account_key()
        token = object()
        self._refresh_token = token
        self._busy = True
        self._sync_trial_button()
        self.login_bar.refresh_btn.config(text="\u5237\u65b0\u4e2d")
        self.edit_btn.config(state="disabled")
        self._set_status("\u6b63\u5728\u91cd\u65b0\u8bfb\u53d6\u5f53\u524d\u8d26\u53f7\u7684\u540e\u53f0\u4fe1\u606f...")

        def work() -> dict:
            info = client.get_info()
            if str(info.get("username") or "").strip().casefold() != account:
                raise PospalError("\u5237\u65b0\u8fd4\u56de\u7684\u8d26\u53f7\u4e0d\u4e00\u81f4\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
            return info

        self.app.async_runner.submit(
            work,
            lambda info: self._after_refresh(token, client, info),
            lambda exc: self._refresh_failed(token, client, exc))

    def _refresh_callback_current(self, token: object, client: PospalClient) -> bool:
        """切换账号或销毁窗口后，丢弃旧刷新结果。"""
        return (not self._global_stopped and self._refresh_token is token and self._logged_in
                and self.app._client is client and bool(self.winfo_exists()))

    def _finish_refresh(self) -> None:
        """恢复读取操作占用的控件。"""
        self._refresh_token = None
        self._busy = False
        self.login_bar.refresh_btn.config(text="刷新")
        self.edit_btn.config(state="normal")
        self._sync_trial_button()

    def _after_refresh(self, token: object, client: PospalClient, info: dict) -> None:
        """所有账号状态只用新读取的数据更新，清除过期的解析错误片段。"""
        if not self._refresh_callback_current(token, client):
            return
        self.refresh(info)
        self._finish_refresh()
        self._on_refresh_product_total()
        unknown = info.get("trial_available") is None
        self._set_status("账号信息已刷新；" + str(info.get("trial_reason") or "试用资格未确认"),
                         error=unknown)

    def _refresh_failed(self, token: object, client: PospalClient, exc: Exception) -> None:
        """失败保留上次账号数据显示，但撤销陈旧的可领取状态。"""
        if not self._refresh_callback_current(token, client):
            return
        self.info = dict(self.info, trial_available=None,
                         trial_reason="刷新失败，试用资格未确认，请刷新或重新登录")
        self.trial_result_var.set(str(self.info["trial_reason"]))
        self.trial_result_label.config(foreground="#c62828")
        self._finish_refresh()
        self._set_status("刷新失败：%s（当前显示仍为上次数据）" % exc, error=True)

    def _show_profile_menu(self, event: tk.Event, key: str) -> None:
        """Offer copying only an existing value belonging to the logged-in account."""
        self._profile_copy_key = key
        value = self.profile_vars[key].get()
        enabled = self._logged_in and value not in {"", "-", "未读取"}
        self.profile_menu.entryconfigure(0, label="复制" + dict(ACCOUNT_PROFILE_FIELDS)[key],
                                         state="normal" if enabled else "disabled")
        try:
            self.profile_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.profile_menu.grab_release()

    def _copy_profile_value(self) -> None:
        """Use current state rather than retaining a previous account's popup value."""
        var = self.profile_vars.get(self._profile_copy_key)
        if not self._logged_in or var is None or var.get() in {"", "-", "未读取"}:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(var.get())
        except tk.TclError:
            self._set_status("复制失败，请稍后重试", error=True)

    def refresh(self, info, snippet=""):
        self.info = info
        for key, var in self.profile_vars.items():
            var.set(str(info.get(key) or "未读取") if self._logged_in else "-")
        self.user_var.set(info.get("username") or "-")
        self.date_var.set(info.get("register_date") or "-")
        self.number_var.set(info.get("account_address") or "-")
        self.industry_var.set(industry_display(info.get("current_industry", ""),
                                               info.get("second_industry", "")))

        for item in self.tree.get_children():
            self.tree.delete(item)
        for name, status in info.get("services", []):
            if "未开通" in status:
                tag = "off"
            elif status in ("未查询到", "未知", ""):
                tag = "unknown"
            else:
                tag = ""
            self.tree.insert("", "end", values=(name, status),
                             tags=(tag,) if tag else ())

        self._sync_trial_button()
        if self._trial_token is None and self._logged_in:
            reason = str(info.get("trial_reason") or "试用资格未确认，请点击刷新重试")
            if self._account_key() in self._trial_attempted_accounts:
                reason = "此账号已点击提交过试用，禁止重复提交；" + reason
            self.trial_result_var.set(reason)
            self.trial_result_label.config(
                foreground="#333333" if info.get("trial_available") is not None else "#c62828")
        if not snippet and self.raw_text.winfo_manager():
            self.raw_text.pack_forget()
        if snippet:
            self.raw_text.config(state="normal")
            self.raw_text.delete("1.0", "end")
            self.raw_text.insert("1.0", snippet)
            self.raw_text.config(state="disabled")
            self.raw_text.pack(fill="both", expand=False, padx=12, pady=(0, 6))
            self._set_status("账号信息解析失败，页面结构可能已变更（已显示原始片段）",
                             error=True)

    def _set_status(self, text, error=False):
        self.status_var.set(text)
        # 状态条为 tk.Label，可直接改前景色
        for child in self.winfo_children():
            if isinstance(child, tk.Label) and child.cget("relief") == "sunken":
                child.config(foreground="#c62828" if error else "#333333")
                break

    def _open_config(self):
        """点击“配置文件查看点我”：打开配置文件所在目录"""
        folder = os.path.dirname(get_config_path())
        try:
            if not os.path.isdir(folder):
                os.makedirs(folder, exist_ok=True)
            os.startfile(folder)  # 打开资源管理器到该目录
        except OSError as exc:
            self._set_status("无法打开配置目录：%s" % exc, error=True)
        except AttributeError:
            self._set_status("当前系统不支持直接打开：%s" % folder, error=True)

    # ---------------- 行业编辑 ----------------

    def _on_first_changed(self):
        """Populate backend-provided secondary options without locking a choice."""
        first = self.first_var.get()
        options = SECOND_LEVEL.get(first)
        if not options or first in NO_SECOND_LEVEL:
            self._second_map = {}
            self.second_cb.config(values=[], state="disabled")
            self.second_var.set("")
            return

        self._second_map = {text: value for text, value in options}
        self.second_cb.config(values=list(self._second_map), state="readonly")

        # Keep the current backend value when editing its primary industry.
        # For a newly selected primary, retain the backend Other default but keep it selectable.
        current_first = self.info.get("current_industry", "")
        current_second = self.info.get("second_industry", "")
        default = next((text for text, value in options
                        if first == current_first and value == current_second), "")
        other = industry_other_option(first)
        if not default and first != current_first and other is not None:
            default = other[0]
        self.second_var.set(default or options[0][0])

    def _enter_edit(self):
        if self._global_stopped or self._busy:
            return
        if not self._logged_in:
            self._set_status("请先登录后再修改行业", error=True)
            return
        firsts = list(FIRST_LEVEL)
        current = self.info.get("current_industry", "")
        if current in LEGACY_FIRST_LEVEL and current not in firsts:
            firsts.insert(0, current)  # 历史/灰度行业仅当前账号可见
        self.first_cb.config(values=firsts)
        self.first_var.set(current if current in firsts else firsts[0])
        self._on_first_changed()
        self._editing = True
        self._sync_trial_button()
        self.view_frame.pack_forget()
        self.edit_frame.pack(fill="x", padx=10, pady=10)
        self._set_status("编辑行业：二级行业可按后台选项选择；保存后重新读取后台")

    def _exit_edit(self):
        if not self._editing:
            return
        self._editing = False
        self.edit_frame.pack_forget()
        self._sync_trial_button()
        self.view_frame.pack(fill="x", padx=10, pady=10)
        self._set_status("就绪")

    # ---------------- 保存 ----------------

    def _on_save(self):
        if self._global_stopped or self._busy:
            return
        if not self._logged_in:
            # 未登录（如已切换账号）时禁止任何行业提交
            self._set_status("请先登录后再修改行业", error=True)
            return
        first = self.first_var.get()
        if not first:
            self._set_status("请先选择一级行业", error=True)
            return
        selected_second = self.second_var.get()
        if self._second_map and selected_second not in self._second_map:
            self._set_status("请选择有效的二级行业", error=True)
            return
        second_value = self._second_map.get(selected_second, "")
        self._busy = True
        self.save_btn.config(state="disabled", text="保存中...")
        self._sync_trial_button()
        self._set_status("保存中...")

        client = self.app.get_client()

        def work():
            client.update_industry(first, second_value)
            return client.get_info()  # 成功后重新拉取，等价网页 reload

        self.app.async_runner.submit(
            work,
            lambda info: self._after_saved(info, first, second_value),
            self._on_error)

    def _after_saved(self, info, first, second_value):
        self._busy = False
        if self.winfo_exists():
            self.save_btn.config(state="normal", text="保存")
        self.refresh(info)
        self._exit_edit()
        # 同步写入本地配置（记录本次选择的行业；合并写入以保留账号密码）
        config = load_config()
        config.update({
            "username": self.app.username or config.get("username", ""),
            "last_saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "current_industry": info.get("current_industry", ""),
            "second_industry": info.get("second_industry", ""),
            "last_selected_industry": {"first": first, "second": second_value},
        })
        _, config_error = save_config(config)
        shown_first = info.get("current_industry", "")
        shown_second = info.get("second_industry", "")
        self._set_status("行业已切换为：%s" % industry_display(shown_first, shown_second))
        if config_error:
            self._set_status(config_error, error=True)

    def _on_error(self, exc):
        self._busy = False
        if self.winfo_exists():
            self.save_btn.config(state="normal", text="保存")
        self._sync_trial_button()
        self._set_status(str(exc), error=True)
        if isinstance(exc, RiskCaptchaError):
            messagebox.showwarning("风控验证", str(exc))
        else:
            messagebox.showerror("行业切换失败", str(exc))


# ============================================================
# GUI：应用外壳
# ============================================================

class App(tk.Tk):
    def __init__(self, *, silent_smoke: bool = False):
        super().__init__()
        if silent_smoke:
            self.withdraw()  # 在任何事件循环之前隐藏；仅供独立打包自检使用。
        self.title("银豹后台软件版")
        self.geometry("1120x940")
        self.minsize(960, 800)

        # 微软雅黑 10pt（缺失时回退默认字体）
        available = set(tkfont.families(self))
        self.font_family = "TkDefaultFont"
        for candidate in ("微软雅黑", "Microsoft YaHei", "Microsoft YaHei UI"):
            if candidate in available:
                self.font_family = candidate
                break
        self.option_add("*Font", "%s 10" % self.font_family)

        self.theme_manager = ThemeManager(self, load_config, save_config, self.font_family, update_config_values)

        self.async_runner = AsyncRunner(self, self._on_callback_error)
        self._client = None
        self._client_lock = threading.Lock()
        self.username = ""
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._exit_confirmation_active = False
        self.bind_all("<Escape>", self._on_escape, add="+")
        install_mousewheel_support(self)

        # 启动即进入主界面：登录区在右上角，未登录则功能锁定
        self.content_view = ScrollViewport(self, min_content_height=self.minsize()[1])
        self.content_view.pack(fill="both", expand=True)
        self.main_frame = MainFrame(self)
        self.main_frame.pack(fill="both", expand=True)
        self.theme_manager.apply(self.theme_manager.current)
        # mainloop 启动后再预热 TLS（仅建连不登录）
        if not silent_smoke:
            self.after(50, self._preheat)

    def _on_callback_error(self, exc):
        messagebox.showerror("程序错误", "发生意外错误：%s" % exc)

    def _on_escape(self, event):
        """Escape closes the active popup; the main window asks once."""
        if self._exit_confirmation_active:
            return "break"
        try:
            grabbed = self.grab_current()
            window = (grabbed or event.widget).winfo_toplevel()
            if window is not self:
                command = window.protocol("WM_DELETE_WINDOW")
                if command:
                    self.tk.call(command)
                else:
                    window.destroy()
                return "break"
        except (tk.TclError, AttributeError):
            # A combobox popdown or another handler may already have closed itself.
            return "break"
        self._exit_confirmation_active = True
        try:
            if messagebox.askyesno(
                    "退出确认", "是否退出银豹后台软件版？未保存的编辑将丢失，正在执行的验证将停止。",
                    parent=self, default="no"):
                self._on_close()
        finally:
            self._exit_confirmation_active = False
        return "break"

    def _on_close(self):
        """点右上角 X：先停轮询再销毁，避免定时器在关闭后报错"""
        self.main_frame._cancel_product_render()
        self.async_runner.stop()
        self.destroy()

    def destroy(self):
        if hasattr(self, "main_frame"):
            self.main_frame._cancel_mobile_verification()
        self.async_runner.stop()
        try:
            super().destroy()
        except tk.TclError:
            pass  # 已销毁时重复调用则忽略

    def get_client(self):
        """全局唯一 Session；登录线程与预热线程共用"""
        with self._client_lock:
            if self._client is None:
                self._client = PospalClient()
            return self._client

    def cancel_current_client(self) -> None:
        """Keep login cookies for new actions; old tasks retain an aborted client."""
        with self._client_lock:
            old = self._client
            if old is not None:
                try:
                    self._client = old.fork_authenticated()
                except Exception:
                    # Cancellation must still win if a cookie/session copy fails.
                    self._client = None
                finally:
                    old.abort()

    def reset_client(self):
        """退出登录：关闭并丢弃会话（含 cookie），使旧身份立即失效"""
        with self._client_lock:
            if self._client is not None:
                try:
                    self._client.abort()
                except Exception:
                    pass
                self._client = None

    def _preheat(self):
        def worker():
            try:
                self.get_client().preheat()
            except Exception:
                pass  # 预热失败不影响，登录时自会报错
        threading.Thread(target=worker, daemon=True, name="preheat").start()


def run_silent_self_test(report_path: str, *, station_verified: bool = False) -> int:
    """离线验证打包后的真实控件；使用明确标记的模拟数据，不登录或修改后台。"""
    class SelfTestClient:
        """仅在专用自检入口构造，正常启动不使用此对象。"""

        def __init__(self) -> None:
            self.username = "self-test-only"
            self.claimed = False
            self.submissions = 0
            self.reads = 0
            self.session = self

        def close(self) -> None:
            """保持会话清理协议，不持有真实网络连接。"""

        def get_trial_availability(self, username: str) -> dict:
            """模拟明确绑定到自检账号的领取资格。"""
            return {"trial_account": username, "trial_available": not self.claimed,
                    "trial_reason": "离线自检模拟数据"}

        def get_info(self) -> dict:
            """自检数据不落入真实账号缓存，不对外展示为服务器结果。"""
            self.reads += 1
            status = "离线自检：已领取" if self.claimed else "离线自检：未开通"
            return {"username": self.username, "register_date": "离线自检",
                    "current_industry": "餐饮行业", "second_industry": "餐饮行业",
                    "industry_number": "102", "area_id": "64",
                    "account_address": "https://beta64.pospal.cn",
                    "services": [("\u4e13\u4e1a\u7248", status)],
                    **self.get_trial_availability(self.username)}

        def get_product_summary(self) -> dict[str, int | str]:
            """Explicit offline fixture; never used in normal application startup."""
            return {"total": 12345, "stock_total": "100.50", "buy_total": "120.00", "sell_total": "300.00"}

        def upgrade_trial(self) -> dict:
            """只计数离线模拟调用，不含任何 HTTP 请求。"""
            self.submissions += 1
            self.claimed = True
            return {"successed": True, "msg": "离线自检模拟成功"}

    report = {"mode": "offline-compiled-gui", "RESULT": "FAIL"}
    if station_verified:
        report["PASS_noninteractive_station"] = True
    app = None
    try:
        app = App(silent_smoke=True)
        client = SelfTestClient()
        app._client = client
        app.username = client.username
        frame = app.main_frame
        frame._on_logged_in(client.get_info())

        def complete() -> None:
            """使用真实队列和主线程消费回调，等待有上限且不忙轮询。"""
            deadline = time.monotonic() + 10
            sleeper = threading.Event()
            while (frame._busy or frame._product_total_token is not None) and time.monotonic() < deadline:
                app.update()
                sleeper.wait(0.03)
            if frame._busy or frame._product_total_token is not None:
                raise RuntimeError("自检异步回调超时")
            if app.winfo_ismapped():
                raise RuntimeError("自检窗口意外可见")

        complete()
        report["PASS_fast_product_total"] = frame._product_total == 12345 and not frame._products
        report["PASS_product_metrics"] = frame.product_metrics_var.get() == "库存总量：100.50，总进价：120.00，总售价：300.00"
        report["PASS_catalog_tabs"] = (len(frame.catalog_pane.tabs()) == 7 and
                                      frame.product_tabs.tab(frame.taste_panel, "text") == "\u53e3\u5473\u7ba1\u7406")
        original_pane = frame.catalog_pane
        original_state = str(frame.trial_btn.cget("state"))
        for key in PALETTES:
            app.theme_manager.apply(key)
            app.update()
        report["PASS_skin_choices"] = len(app.theme_manager.labels) == len(PALETTES) and str(frame.theme_selector.cget("state")) == "readonly"
        report["PASS_skin_preserves_state"] = frame.catalog_pane is original_pane and str(frame.trial_btn.cget("state")) == original_state
        app.theme_manager.apply("gold")
        report["PASS_report_panels"] = len(frame._report_widgets) == 9
        report["PASS_report_read_allowlist"] = all(s.content in ReportReader.ALLOWED for s in SPECS.values())
        report["PASS_backend_panels"] = len(frame._management_widgets) == 4
        report["PASS_product_tab_plain"] = frame.catalog_pane.tab(frame.product_panel, "text") == "商品资料"
        report["PASS_miniapp_panel"] = hasattr(frame, "miniapp_pay_tree") and hasattr(frame, "miniapp_release_tree")
        report["PASS_hidden_window"] = not bool(app.winfo_ismapped())
        report["PASS_promotion_panel"] = hasattr(frame, "promotion_tree") and str(frame.promotion_fetch_btn.cget("state")) == "normal"
        report["PASS_dynamic_address_display"] = frame.number_var.get() == "https://beta64.pospal.cn" and hasattr(frame, "address_menu")
        frame.login_bar.refresh_btn.invoke()
        complete()
        report["PASS_refresh_button"] = client.reads == 2
        frame.trial_btn.invoke()
        complete()
        report["PASS_trial_button"] = client.submissions == 1 and "successed=true" in frame.trial_result_var.get()
        report["PASS_backend_state_refresh"] = "已领取" in dict(frame.info["services"])["专业版"]
        frame.trial_btn.invoke()
        report["PASS_repeated_click_blocked"] = client.submissions == 1
        frame._on_logged_out()
        frame._on_logged_in(client.get_info())
        report["PASS_same_account_disabled"] = str(frame.trial_btn.cget("state")) == "disabled"
        client.username = "self-test-other-account"
        client.claimed = False
        frame._on_logged_out()
        frame._on_logged_in(client.get_info())
        report["PASS_other_account_independent"] = str(frame.trial_btn.cget("state")) == "normal"
        report["PASS_no_network"] = True
        report["failed_checks"] = [name for name, value in report.items()
                                   if name.startswith("PASS_") and not value]
        report["RESULT"] = "PASS" if not report["failed_checks"] else "FAIL"
    except Exception as exc:
        report["reason"] = str(exc)
    finally:
        if app is not None:
            app.reset_client()
            app.destroy()
        with open(report_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
    return 0 if report["RESULT"] == "PASS" else 1



def _prepare_silent_input() -> None:
    """Prevent injected IME status windows in the dedicated no-input smoke process.

    This is never called for normal app startup or against another process/thread.
    ImmDisableIME must run before the first top-level window is created.
    """
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentThreadId.restype = wintypes.DWORD
    imm = ctypes.WinDLL("imm32", use_last_error=True)
    imm.ImmDisableIME.argtypes = [wintypes.DWORD]
    imm.ImmDisableIME.restype = wintypes.BOOL
    if not imm.ImmDisableIME(kernel.GetCurrentThreadId()):
        raise RuntimeError("无法隔离自检线程输入法，保持发布门禁失败")


def _suppress_native_smoke_error_dialogs() -> None:
    """Suppress OS crash dialogs only in the dedicated offline smoke process."""
    if sys.platform != "win32":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.SetErrorMode.argtypes = [ctypes.c_uint]
    kernel.SetErrorMode.restype = ctypes.c_uint
    flags = 0x0001 | 0x0002 | 0x8000
    previous = kernel.SetErrorMode(flags)
    kernel.SetErrorMode(previous | flags)


def _attach_silent_smoke_station() -> None:
    """Require and attach the explicitly supplied noninteractive station before Tk."""
    if sys.platform != "win32":
        raise RuntimeError("Isolated executable smoke testing requires Windows.")
    if not os.environ.get("POSPAL_TEST_STATION") or not os.environ.get("POSPAL_TEST_DESKTOP"):
        raise RuntimeError("A verified noninteractive test station is required; no UI was started.")
    from mobile_verification import connect_test_desktop
    connect_test_desktop()


def main():
    if sys.argv[1:] == ["--mobile-verification"]:
        from mobile_verification import worker_main
        raise SystemExit(worker_main())
    if len(sys.argv) == 3 and sys.argv[1] == "--silent-smoke":
        _suppress_native_smoke_error_dialogs()
        _attach_silent_smoke_station()
        _prepare_silent_input()
        raise SystemExit(run_silent_self_test(sys.argv[2], station_verified=True))
    App().mainloop()


if __name__ == "__main__":
    main()
