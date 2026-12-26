"""Native product/taste batch contracts verified from official website scripts."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
import threading
from typing import Any

from reports import Fragment, cells, display_text


class TasteBatchError(ValueError):
    """A safe, actionable server or validation error."""


class TasteBatchUncertain(TasteBatchError):
    """A write may have reached the server; query before another write."""


@dataclass(frozen=True)
class BatchProduct:
    uid: str
    name: str
    barcode: str
    category: str
    stock: str


@dataclass(frozen=True)
class TasteOption:
    uid: str
    name: str


@dataclass(frozen=True)
class TasteGroup:
    uid: str
    name: str
    options: tuple[TasteOption, ...]


@dataclass(frozen=True)
class ProductPage:
    products: tuple[BatchProduct, ...]
    total: int
    page: int
    page_size: int
    keyword: str
    store_id: str
    requested_store: bool


def _text(value: Any, default: str = "") -> str:
    if value is None or isinstance(value, bool):
        return default
    return str(value).strip()


def _message(value: Any) -> str:
    text = _text(value, "\u670d\u52a1\u5668\u672a\u63d0\u4f9b\u539f\u56e0")
    return re.sub(r"<[^>]+>", " ", text).strip() or "\u670d\u52a1\u5668\u672a\u63d0\u4f9b\u539f\u56e0"


def _result_json(response: Any, label: str) -> dict[str, Any]:
    status = int(getattr(response, "status_code", 0) or 0)
    final_url = _text(getattr(response, "url", "")).lower()
    if status in (401, 403) or "/account/signin" in final_url:
        raise TasteBatchError("\u767b\u5f55\u5df2\u5931\u6548\u6216\u6ca1\u6709\u6279\u91cf\u8bbe\u7f6e\u6743\u9650\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
    if status != 200:
        raise TasteBatchError("\u8bfb\u53d6%s\u5931\u8d25\uff08HTTP %d\uff09" % (label, status))
    try:
        data = json.loads(response.content.decode("utf-8-sig", "replace"))
    except (AttributeError, UnicodeError, ValueError) as exc:
        raise TasteBatchError("\u540e\u53f0\u672a\u8fd4\u56de\u6709\u6548\u7684%s\u6570\u636e" % label) from exc
    if not isinstance(data, dict):
        raise TasteBatchError("\u540e\u53f0\u8fd4\u56de\u7684%s\u683c\u5f0f\u65e0\u6cd5\u8bc6\u522b" % label)
    if data.get("successed") is not True:
        raise TasteBatchError("\u8bfb\u53d6%s\u5931\u8d25\uff1a%s" % (label, _message(data.get("msg"))))
    return data


def _post_json(client: Any, path: str, data: dict[str, Any], label: str) -> dict[str, Any]:
    client._raise_if_cancelled()
    response = client._request(
        "POST", client.account_origin + path,
        headers={
            "Referer": client.account_origin + "/Product/BatchUpdate?menuTabId=productTaste",
            "X-Requested-With": "XMLHttpRequest",
        },
        data=data,
    )
    return _result_json(response, label)


def _parse_products(html: str) -> list[BatchProduct]:
    """Parse only server row UIDs; never substitute displayed IDs or barcodes."""
    fragment = Fragment(html)
    all_rows = fragment.rows()
    header = next((row for row in all_rows
                   if cells(row) and any(cell.tag == "th" for cell in cells(row))), None)
    if header is None:
        return []
    headers = [cell.attrs.get("data", "") or display_text(cell, multiline=False)
               for cell in cells(header)]
    normalized = [re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", value.lower()) for value in headers]

    def find_index(*aliases: str, fallback: int = -1) -> int:
        for alias in aliases:
            target = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", alias.lower())
            if target in normalized:
                return normalized.index(target)
        return fallback

    name_index = find_index("productName", "name", "\u5546\u54c1\u540d\u79f0", "\u5546\u54c1\u540d", fallback=2)
    barcode_index = find_index("barcode", "productBarcode", "\u5546\u54c1\u6761\u7801", "\u6761\u7801", fallback=3)
    category_index = find_index("categoryName", "category", "\u5546\u54c1\u5206\u7c7b", fallback=6)
    stock_index = find_index("stock", "stockQuantity", "\u5e93\u5b58", fallback=5)
    result: list[BatchProduct] = []
    for row in all_rows:
        row_cells = cells(row)
        if not row_cells or any(cell.tag == "th" for cell in row_cells):
            continue
        uid = _text(row.attrs.get("uid") or row.attrs.get("data-uid"))
        if not uid:
            continue
        values = [display_text(cell, multiline=False) or "-" for cell in row_cells]
        def value_at(index: int) -> str:
            return values[index] if 0 <= index < len(values) else "-"
        result.append(BatchProduct(uid, value_at(name_index), value_at(barcode_index),
                                   value_at(category_index), value_at(stock_index)))
    return result


def _normalize_taste_groups(value: Any) -> tuple[TasteGroup, ...]:
    if not isinstance(value, list):
        return ()
    groups: list[TasteGroup] = []
    for group_index, raw in enumerate(value):
        if not isinstance(raw, dict):
            continue
        group_uid = _text(raw.get("uid") or raw.get("packageUid") or raw.get("_id"), "g:%d" % group_index)
        group_name = _text(raw.get("packageName") or raw.get("packageDisplayName"))
        raw_options = raw.get("productAttributes")
        if not isinstance(raw_options, list):
            raw_options = raw.get("attributes")
        if not isinstance(raw_options, list):
            raw_options = []
        options: list[TasteOption] = []
        for option_index, item in enumerate(raw_options):
            if not isinstance(item, dict):
                continue
            name = _text(item.get("attributeName") or item.get("attributeValue"))
            if name:
                uid = _text(item.get("uid") or item.get("attributeUid") or item.get("_id"),
                            "%s:o:%d" % (group_uid, option_index))
                options.append(TasteOption(uid, name))
        if group_name and options:
            groups.append(TasteGroup(group_uid, group_name, tuple(options)))
    return tuple(groups)


class TasteBatchService:
    """Read lists and submit one explicitly selected product/taste batch."""

    PRODUCTS_SUMMARY = "/Product/LoadProductSummaryForBatchUpdate"
    PRODUCTS_PAGE = "/Product/LoadProductsForBatchUpdate"
    TASTE_GROUPS = "/Product/LoadStoreProductTasteGroups"
    SAVE_TASTES = "/Product/ProductBatchUpdateTaste"
    STORE_REQUESTED = "/Account/IsRequestedStore"

    def __init__(self, client: Any) -> None:
        self.client = client
        self._write_pending = False
        self._write_lock = threading.Lock()
        self.write_uncertain = False

    def store_id(self) -> str:
        store_id = _text(self.client._catalog_store_id("/Product/Manage"))
        if not store_id:
            raise TasteBatchError("\u672a\u80fd\u786e\u8ba4\u5f53\u524d\u95e8\u5e97\uff0c\u5df2\u505c\u6b62\u6279\u91cf\u64cd\u4f5c")
        return store_id

    def load_scope(self) -> tuple[str, bool]:
        store_id = self.store_id()
        data = _post_json(self.client, self.STORE_REQUESTED, {"userId": store_id}, "\u95e8\u5e97\u5546\u54c1\u72b6\u6001")
        raw = data.get("isRequested")
        if isinstance(raw, bool):
            requested = raw
        elif raw in (0, 1, "0", "1"):
            requested = str(raw) == "1"
        elif isinstance(raw, str) and raw.lower() in {"true", "false"}:
            requested = raw.lower() == "true"
        else:
            raise TasteBatchError("\u540e\u53f0\u672a\u8fd4\u56de\u6709\u6548\u7684\u95e8\u5e97\u5546\u54c1\u72b6\u6001\uff0c\u5df2\u505c\u6b62\u6279\u91cf\u64cd\u4f5c")
        return store_id, requested

    def load_taste_groups(self, store_id: str) -> tuple[TasteGroup, ...]:
        data = _post_json(self.client, self.TASTE_GROUPS, {"userId": store_id}, "\u53e3\u5473\u7ec4")
        return _normalize_taste_groups(data.get("productTasteGroups"))

    def load_product_page(self, page: int, page_size: int, keyword: str,
                          store_id: str, requested_store: bool) -> ProductPage:
        if page < 1 or page_size not in {20, 50, 100}:
            raise TasteBatchError("\u5546\u54c1\u5206\u9875\u53c2\u6570\u65e0\u6548")
        if not store_id or not isinstance(requested_store, bool):
            raise TasteBatchError("\u95e8\u5e97\u4e0a\u4e0b\u6587\u65e0\u6548\uff0c\u5df2\u505c\u6b62\u6279\u91cf\u64cd\u4f5c")
        criteria: dict[str, Any] = {
            "userId": store_id,
            "categorysJson": "[]",
            "productbrand": "",
            "enable": "1",
            "supplierUid": "",
            "productTagUidsJson": "[]",
            "productAttributeUids": "[]",
            "keyword": _text(keyword),
            "isProductRequestedStore": "true" if requested_store else "false",
            "menuTabId": "productTaste",
        }
        summary = _post_json(self.client, self.PRODUCTS_SUMMARY, criteria, "\u5546\u54c1\u6570\u91cf")
        total_value = summary.get("totalRecord")
        if isinstance(total_value, bool) or not re.fullmatch(r"\d+", _text(total_value)):
            raise TasteBatchError("\u540e\u53f0\u5546\u54c1\u6570\u91cf\u65e0\u6cd5\u89e3\u6790")
        total = int(total_value)
        payload = dict(criteria, pageIndex=str(page), pageSize=str(page_size), orderColumn="", asc="false")
        page_data = _post_json(self.client, self.PRODUCTS_PAGE, payload, "\u5546\u54c1\u5217\u8868")
        html = page_data.get("contentView", page_data.get("view", page_data.get("mainTableView")))
        if not isinstance(html, str):
            raise TasteBatchError("\u540e\u53f0\u672a\u8fd4\u56de\u6709\u6548\u5546\u54c1\u5217\u8868")
        products = _parse_products(html)
        if total > 0 and not products:
            raise TasteBatchError("\u540e\u53f0\u5546\u54c1\u884c\u7f3a\u5c11\u6279\u91cf\u63a5\u53e3\u6240\u9700\u7684 UID\uff0c\u672a\u53ef\u9760\u8bc6\u522b\u5546\u54c1\uff0c\u5df2\u505c\u6b62\u4fdd\u5b58")
        return ProductPage(tuple(products), total, page, page_size, _text(keyword), store_id, requested_store)

    @staticmethod
    def build_mapping(groups: tuple[TasteGroup, ...], selected: dict[str, set[str]],
                      recommended: dict[str, str] | None = None) -> list[dict[str, Any]]:
        """Build official mappingList items in the backend's visible order."""
        recommended = recommended or {}
        result: list[dict[str, Any]] = []
        for group in groups:
            for option in group.options:
                if option.uid in selected.get(group.uid, set()):
                    result.append({
                        "AttributeName": option.name,
                        "PackageName": group.name,
                        "suggest": int(recommended.get(group.uid, "") == option.uid),
                    })
        return result

    @staticmethod
    def build_product_range(store_id: str, product_uids: list[str], requested_store: bool) -> dict[str, Any]:
        if not store_id or not isinstance(requested_store, bool):
            raise TasteBatchError("\u95e8\u5e97\u4e0a\u4e0b\u6587\u65e0\u6548")
        ids = list(dict.fromkeys(_text(uid) for uid in product_uids if _text(uid)))
        if not ids:
            raise TasteBatchError("\u8bf7\u81f3\u5c11\u9009\u62e9\u4e00\u4e2a\u5546\u54c1")
        return {
            "userId": store_id,
            "categorysJson": "[]",
            "productbrand": "",
            "enable": "1",
            "supplierUid": "",
            "productTagUidsJson": "[]",
            "productAttributeUids": "[]",
            "keyword": "",
            "isProductRequestedStore": "true" if requested_store else "false",
            "menuTabId": "productTaste",
            "fromUserId": store_id,
            "isAddvancedSearch": "false",
            "isUpdateAllProduct": "false",
            "productUidsJson": json.dumps(ids, ensure_ascii=False),
            "brandUid": "",
            "UpdateAllType": 1,
        }

    def save(self, store_id: str, requested_store: bool, product_uids: list[str],
             action_type: str, groups: tuple[TasteGroup, ...],
             selected: dict[str, set[str]], recommended: dict[str, str]) -> str:
        """Submit once, including when two worker calls arrive concurrently."""
        if not self._write_lock.acquire(blocking=False):
            raise TasteBatchError("\u6279\u91cf\u8bbe\u7f6e\u6b63\u5728\u63d0\u4ea4")
        try:
            return self._save(store_id, requested_store, product_uids, action_type,
                              groups, selected, recommended)
        finally:
            self._write_lock.release()

    def _save(self, store_id: str, requested_store: bool, product_uids: list[str],
              action_type: str, groups: tuple[TasteGroup, ...],
              selected: dict[str, set[str]], recommended: dict[str, str]) -> str:
        if self.write_uncertain:
            raise TasteBatchUncertain("\u4e0a\u4e00\u6b21\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff1b\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u786e\u8ba4\u540e\u518d\u64cd\u4f5c")
        if self._write_pending:
            raise TasteBatchError("\u6279\u91cf\u8bbe\u7f6e\u6b63\u5728\u63d0\u4ea4")
        if action_type not in {"1", "2", "3"}:
            raise TasteBatchError("\u53e3\u5473\u64cd\u4f5c\u7c7b\u578b\u65e0\u6548")
        mapping = self.build_mapping(groups, selected, {} if action_type == "2" else recommended)
        if not mapping:
            if action_type == "3":
                raise TasteBatchError("\u66f4\u65b0\u53e3\u5473\u662f\u8986\u76d6\u64cd\u4f5c\uff0c\u8bf7\u81f3\u5c11\u9009\u62e9\u4e00\u4e2a\u53e3\u5473")
            raise TasteBatchError("\u8bf7\u81f3\u5c11\u9009\u62e9\u4e00\u4e2a\u53e3\u5473")
        product_range = self.build_product_range(store_id, product_uids, requested_store)
        # requests reproduces jQuery's normal nested-form encoding used by the page.
        payload = {"productRange[" + key + "]": value for key, value in product_range.items()}
        payload.update({
            "mappingList": json.dumps(mapping, ensure_ascii=False, separators=(",", ":")),
            "actionType": action_type,
        })
        self.client._raise_if_cancelled()
        self._write_pending = True
        self.write_uncertain = False
        try:
            try:
                response = self.client._request(
                    "POST", self.client.account_origin + self.SAVE_TASTES,
                    headers={
                        "Referer": self.client.account_origin + "/Product/BatchUpdate?menuTabId=productTaste",
                        "X-Requested-With": "XMLHttpRequest",
                    },
                    data=payload,
                )
            except Exception as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff1b\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u6838\u5bf9\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4") from exc
            status = int(getattr(response, "status_code", 0) or 0)
            final_url = _text(getattr(response, "url", "")).lower()
            if status in (401, 403) or "/account/signin" in final_url:
                raise TasteBatchError("\u767b\u5f55\u5df2\u5931\u6548\u6216\u6ca1\u6709\u6279\u91cf\u8bbe\u7f6e\u6743\u9650\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
            if status != 200:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff1b\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u6838\u5bf9\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4")
            try:
                result = json.loads(response.content.decode("utf-8-sig", "replace"))
            except (AttributeError, UnicodeError, ValueError) as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff1b\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u6838\u5bf9\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4") from exc
            if not isinstance(result, dict) or not isinstance(result.get("successed"), bool):
                self.write_uncertain = True
                raise TasteBatchUncertain("\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff1b\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u6838\u5bf9\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4")
            if result["successed"] is not True:
                raise TasteBatchError(_message(result.get("msg")))
            success_text = "商品口味设置成功"
            extra = _message(result.get("msg")) if result.get("msg") else ""
            return success_text if not extra or extra == success_text else success_text + "；" + extra
        finally:
            self._write_pending = False
