"""Validated native creation contract for product taste groups."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re
import threading
from typing import Any

from taste_batch import TasteBatchError, TasteBatchUncertain, TasteBatchService


@dataclass(frozen=True)
class TasteOptionDraft:
    """Editable values for one new taste option."""
    name: str
    price: str = "0"
    sort_value: str = ""
    limit_for_sell: str = "1"
    min_sell_quantity: str = "0"
    uid: str = "0"


@dataclass(frozen=True)
class TasteGroupDraft:
    """User-entered values for creating a taste group."""
    name: str
    group_type: str
    required: bool
    sort_value: str
    min_tastes: str
    max_tastes: str
    options: tuple[TasteOptionDraft, ...]
    display_name: str = ""
    remark: str = ""
    one_ingredient_multi_dish: bool = False
    enjoy_discount: bool = False


def _is_integer(value: str, *, minimum: int | None = None, maximum: int | None = None) -> bool:
    """Validate a decimal integer without accepting signs, floats, or booleans."""
    text = str(value).strip()
    if not text or not text.isdecimal():
        return False
    number = int(text)
    return (minimum is None or number >= minimum) and (maximum is None or number <= maximum)


def build_taste_group_payload(store_id: str, draft: TasteGroupDraft) -> dict[str, Any]:
    """Build the observed productPackage JSON structure used by the official page."""
    store_id = str(store_id or "").strip()
    if not store_id:
        raise TasteBatchError("\u8d26\u53f7\u95e8\u5e97\u6807\u8bc6\u7f3a\u5931\uff0c\u4e0d\u80fd\u65b0\u589e")
    name = draft.name.strip()
    if not name:
        raise TasteBatchError("\u53e3\u5473\u7ec4\u540d\u79f0\u5fc5\u586b")
    if draft.group_type not in {"single", "multiple"}:
        raise TasteBatchError("\u53e3\u5473\u7ec4\u7c7b\u578b\u65e0\u6548")
    if draft.sort_value.strip() and not re.fullmatch(r"[+-]?\d+", draft.sort_value.strip()):
        raise TasteBatchError("\u53e3\u5473\u7ec4\u6392\u5e8f\u8bf7\u8f93\u5165\u6574\u6570")
    if not draft.options:
        raise TasteBatchError("\u8bf7\u81f3\u5c11\u6dfb\u52a0\u4e00\u79cd\u53e3\u5473")
    if draft.group_type == "multiple":
        if not _is_integer(draft.min_tastes, minimum=1, maximum=999):
            raise TasteBatchError("\u6700\u5c11\u9009\u62e9\u53e3\u5473\u6570\u91cf\u5fc5\u987b\u662f 1-999 \u4e4b\u95f4\u7684\u6574\u6570")
        if not _is_integer(draft.max_tastes, minimum=1, maximum=999):
            raise TasteBatchError("\u6700\u591a\u9009\u62e9\u53e3\u5473\u6570\u91cf\u5fc5\u987b\u662f 1-999 \u4e4b\u95f4\u7684\u6574\u6570")
        if int(draft.min_tastes) > int(draft.max_tastes):
            raise TasteBatchError("\u6700\u5c11\u9009\u62e9\u6570\u4e0d\u80fd\u5927\u4e8e\u6700\u591a\u9009\u62e9\u6570")

    seen: set[str] = set()
    attributes: list[dict[str, Any]] = []
    for option in draft.options:
        option_name = option.name.strip()
        if not option_name:
            raise TasteBatchError("\u53e3\u5473\u540d\u79f0\u5fc5\u586b")
        if len(option_name) > 24:
            raise TasteBatchError("\u53e3\u5473\u540d\u79f0\u4e0d\u5f97\u8d85\u8fc7 24 \u4e2a\u5b57\u7b26")
        if option_name in seen:
            raise TasteBatchError(f"\u53e3\u5473{option_name}\u91cd\u590d\uff0c\u8bf7\u786e\u8ba4")
        seen.add(option_name)
        price = option.price.strip()
        try:
            parsed_price = Decimal(price)
        except (InvalidOperation, ValueError) as exc:
            raise TasteBatchError(f"\u60a8\u586b\u5199\u7684{option_name}\u4ef7\u683c\u4e0d\u6b63\u786e") from exc
        if not parsed_price.is_finite() or parsed_price < 0 or len(price) > 8:
            raise TasteBatchError(f"\u60a8\u586b\u5199\u7684{option_name}\u4ef7\u683c\u4e0d\u6b63\u786e")
        if option.sort_value.strip() and not re.fullmatch(r"[+-]?\d+", option.sort_value.strip()):
            raise TasteBatchError("\u53e3\u5473\u6392\u5e8f\u8bf7\u8f93\u5165\u6574\u6570")
        if not _is_integer(option.limit_for_sell, minimum=0):
            raise TasteBatchError("\u53e3\u5473\u9650\u8d2d\u6570\u8bf7\u8f93\u5165\u975e\u8d1f\u6574\u6570")
        if not _is_integer(option.min_sell_quantity, minimum=0):
            raise TasteBatchError("\u53e3\u5473\u8d77\u552e\u91cf\u8bf7\u8f93\u5165\u6b63\u6574\u6570\u6216 0")
        if int(option.limit_for_sell) < int(option.min_sell_quantity):
            raise TasteBatchError("\u9650\u8d2d\u4efd\u6570\u4e0d\u80fd\u5c0f\u4e8e\u8d77\u552e\u91cf")
        attributes.append({
            "userId": store_id,
            "uid": str(option.uid or "0"),
            "attributeGroup": "\u6807\u7b7e",
            "attributeName": option_name,
            "attributeValue": price,
            "packageUid": 0,
            "sortValue": option.sort_value.strip(),
            "limitForSell": option.limit_for_sell.strip(),
            "minSellQuantity": option.min_sell_quantity.strip(),
            "imagePath": None,
        })

    # Official packageType enum observed by live readback is opposite to the UI labels.
    type_value = "1" if draft.group_type == "multiple" else "2"
    required_value = "1" if draft.required else "0"
    package_type = {("1", "0"): 1, ("2", "0"): 2,
                    ("1", "1"): 3, ("2", "1"): 4}[(type_value, required_value)]
    display_name = draft.display_name.strip() or name
    payload: dict[str, Any] = {
        "userId": store_id,
        "uid": 0,
        "packageName": name,
        "packageDisplayName": display_name,
        "remark": draft.remark.strip(),
        "enjoyDiscount": "1" if draft.enjoy_discount else "0",
        "showAttributeImage": "0",
        "isOneIngredientMultiDish": "1" if draft.one_ingredient_multi_dish else "0",
        "sortValue": draft.sort_value.strip(),
        "packageType": package_type,
        "productAttributes": attributes,
        "PaticipateRules": [],
    }
    if draft.group_type == "multiple":
        payload["maxTastes"] = draft.max_tastes.strip()
        payload["minTastes"] = draft.min_tastes.strip()
    return payload


class TasteGroupCreateService:
    """Read and save taste groups through the official product-package contract."""
    SAVE_ROUTE = "/Product/SaveProductAttributePackage"

    def __init__(self, client: Any):
        self.client = client
        self.write_uncertain = False
        self.created = False
        self.updated = False
        self._lock = threading.Lock()


    LOAD_ROUTE = "/Product/LoadProductPackage"

    def load_package(self, store_id: str, package_uid: str) -> dict[str, Any]:
        """Load one existing group before showing the edit form; never write here."""
        store_id = str(store_id or "").strip()
        package_uid = str(package_uid or "").strip()
        if not store_id or not package_uid:
            raise TasteBatchError("\u53e3\u5473\u7ec4\u6216\u95e8\u5e97\u6807\u8bc6\u7f3a\u5931\uff0c\u65e0\u6cd5\u8bfb\u53d6\u7f16\u8f91\u5185\u5bb9")
        self.client._raise_if_cancelled()
        response = self.client._request(
            "POST", self.client.account_origin + self.LOAD_ROUTE,
            headers={"Referer": self.client.account_origin + "/Product/Tastes",
                     "X-Requested-With": "XMLHttpRequest"},
            data={"userId": store_id, "packageUid": package_uid})
        if int(getattr(response, "status_code", 0) or 0) != 200:
            raise TasteBatchError("\u8bfb\u53d6\u53e3\u5473\u7ec4\u7f16\u8f91\u5185\u5bb9\u5931\u8d25")
        try:
            result = json.loads(response.content.decode("utf-8-sig", "replace"))
        except (AttributeError, UnicodeError, ValueError) as exc:
            raise TasteBatchError("\u540e\u53f0\u53e3\u5473\u7ec4\u7f16\u8f91\u6570\u636e\u65e0\u6cd5\u89e3\u6790") from exc
        package = result.get("package") if isinstance(result, dict) and result.get("successed") is True else None
        if not isinstance(package, dict) or str(package.get("uid", "")).strip() != package_uid:
            raise TasteBatchError("\u540e\u53f0\u672a\u8fd4\u56de\u5339\u914d\u7684\u53e3\u5473\u7ec4\uff0c\u5df2\u505c\u6b62\u7f16\u8f91")
        if not isinstance(package.get("productAttributes"), list):
            raise TasteBatchError("\u540e\u53f0\u53e3\u5473\u9009\u9879\u7ed3\u6784\u4e0d\u5b8c\u6574\uff0c\u5df2\u505c\u6b62\u7f16\u8f91")
        return package

    def update(self, store_id: str, original: dict[str, Any], draft: TasteGroupDraft) -> str:
        """Update one loaded group once, retaining unedited backend fields and verifying by readback."""
        if not self._lock.acquire(blocking=False):
            raise TasteBatchError("\u53e3\u5473\u7ec4\u6b63\u5728\u4fdd\u5b58\uff0c\u8bf7\u52ff\u91cd\u590d\u63d0\u4ea4")
        try:
            if self.write_uncertain or self.updated:
                raise TasteBatchUncertain("\u7f16\u8f91\u63d0\u4ea4\u72b6\u6001\u4e0d\u53ef\u91cd\u8bd5\uff1b\u8bf7\u5148\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u786e\u8ba4")
            package_uid = str(original.get("uid", "")).strip()
            if not package_uid or str(original.get("userId", store_id)).strip() != str(store_id):
                raise TasteBatchError("\u53e3\u5473\u7ec4\u95e8\u5e97\u4e0a\u4e0b\u6587\u5df2\u53d8\u5316\uff0c\u5df2\u505c\u6b62\u4fdd\u5b58")
            payload = dict(original)
            payload.update(build_taste_group_payload(store_id, draft))
            payload["uid"] = package_uid
            payload["userId"] = str(store_id)
            originals = {str(item.get("uid", "")): item for item in original["productAttributes"]
                         if isinstance(item, dict) and str(item.get("uid", ""))}
            merged_attributes = []
            for item in payload["productAttributes"]:
                merged = dict(originals.get(str(item.get("uid", "")), {}))
                merged.update(item)
                merged["packageUid"] = int(package_uid) if package_uid.isdecimal() else package_uid
                merged_attributes.append(merged)
            payload["productAttributes"] = merged_attributes
            self.client._raise_if_cancelled()
            try:
                response = self.client._request(
                    "POST", self.client.account_origin + self.SAVE_ROUTE,
                    headers={"Referer": self.client.account_origin + "/Product/Tastes",
                             "X-Requested-With": "XMLHttpRequest"},
                    data={"productPackageJson": json.dumps(payload, ensure_ascii=False),
                          "userId": str(store_id), "getSyncStores": "true"})
            except Exception as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u7f16\u8f91\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4") from exc
            if int(getattr(response, "status_code", 0) or 0) != 200:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u7f16\u8f91\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4")
            try:
                result = json.loads(response.content.decode("utf-8-sig", "replace"))
            except (AttributeError, UnicodeError, ValueError) as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u7f16\u8f91\u63d0\u4ea4\u7ed3\u679c\u65e0\u6cd5\u786e\u8ba4\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0") from exc
            if not isinstance(result, dict) or not isinstance(result.get("successed"), bool):
                self.write_uncertain = True
                raise TasteBatchUncertain("\u7f16\u8f91\u63d0\u4ea4\u7ed3\u679c\u65e0\u6cd5\u786e\u8ba4\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0")
            if result["successed"] is not True:
                message = re.sub(r"<[^>]+>", " ", str(result.get("msg") or "")).strip()
                raise TasteBatchError(message or "\u540e\u53f0\u62d2\u7edd\u4fdd\u5b58\u53e3\u5473\u7ec4")
            try:
                verified = self.load_package(str(store_id), package_uid)
            except Exception as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u5df2\u63a5\u6536\u4fee\u6539\uff0c\u4f46\u8bfb\u56de\u6838\u5bf9\u5931\u8d25\uff1b\u8bf7\u5148\u91cd\u65b0\u67e5\u8be2\uff0c\u52ff\u91cd\u590d\u4fdd\u5b58") from exc
            expected_attributes = payload["productAttributes"]
            actual_attributes = verified.get("productAttributes")
            consistent = (
                str(verified.get("packageName", "")).strip() == draft.name.strip()
                and str(verified.get("packageType", "")) == str(payload.get("packageType", ""))
                and str(verified.get("enjoyDiscount", "0")) == str(payload.get("enjoyDiscount", "0"))
                and isinstance(actual_attributes, list)
                and len(actual_attributes) == len(expected_attributes)
                and all(isinstance(actual, dict)
                        and str(actual.get("uid", "")) == str(expected.get("uid", ""))
                        and str(actual.get("attributeName", "")).strip() == str(expected.get("attributeName", "")).strip()
                        and str(actual.get("attributeValue", "0")) == str(expected.get("attributeValue", "0"))
                        for actual, expected in zip(actual_attributes, expected_attributes)))
            if not consistent:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u5df2\u63a5\u6536\u7f16\u8f91\u4f46\u8bfb\u56de\u5185\u5bb9\u4e0d\u4e00\u81f4\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u786e\u8ba4")
            self.updated = True
            return "\u53e3\u5473\u7ec4\u5df2\u4fdd\u5b58\u5e76\u8bfb\u56de\u786e\u8ba4"
        finally:
            self._lock.release()

    def create(self, store_id: str, draft: TasteGroupDraft) -> str:
        """Write once and verify the newly created group through the official list API."""
        if not self._lock.acquire(blocking=False):
            raise TasteBatchError("\u65b0\u589e\u6b63\u5728\u5904\u7406\uff0c\u8bf7\u52ff\u91cd\u590d\u63d0\u4ea4")
        try:
            if self.write_uncertain:
                raise TasteBatchUncertain("\u4e0a\u6b21\u63d0\u4ea4\u7ed3\u679c\u4e0d\u786e\u5b9a\uff0c\u8bf7\u5148\u67e5\u8be2\u540e\u53f0\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4")
            if self.created:
                raise TasteBatchError("\u6b64\u7a97\u53e3\u5df2\u6210\u529f\u521b\u5efa\uff0c\u8bf7\u5173\u95ed\u5e76\u91cd\u65b0\u6253\u5f00\u540e\u518d\u65b0\u5efa")
            payload = build_taste_group_payload(store_id, draft)
            try:
                self.client._raise_if_cancelled()
                response = self.client._request(
                    "POST", self.client.account_origin + self.SAVE_ROUTE,
                    headers={"Referer": self.client.account_origin + "/Product/Tastes",
                             "X-Requested-With": "XMLHttpRequest"},
                    data={"productPackageJson": json.dumps(payload, ensure_ascii=False),
                          "userId": store_id, "getSyncStores": "true"})
            except Exception as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u63d0\u4ea4\u7ed3\u679c\u6682\u65f6\u65e0\u6cd5\u786e\u8ba4\uff0c\u8bf7\u91cd\u65b0\u67e5\u8be2\u540e\u53f0\u540e\u518d\u64cd\u4f5c") from exc
            status = int(getattr(response, "status_code", 0) or 0)
            final_url = str(getattr(response, "url", "") or "").casefold()
            if status in (401, 403) or "/account/signin" in final_url:
                raise TasteBatchError("\u767b\u5f55\u5df2\u5931\u6548\u6216\u6ca1\u6709\u53e3\u5473\u7ec4\u65b0\u589e\u6743\u9650\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55")
            if status >= 500:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u8fd4\u56de\u670d\u52a1\u5f02\u5e38\uff0c\u63d0\u4ea4\u7ed3\u679c\u65e0\u6cd5\u786e\u8ba4\uff1b\u8bf7\u67e5\u8be2\u540e\u53f0\u540e\u52ff\u91cd\u590d\u63d0\u4ea4")
            if status != 200:
                raise TasteBatchError("\u53e3\u5473\u7ec4\u4fdd\u5b58\u5931\u8d25\uff08HTTP %d\uff09" % status)
            try:
                result = json.loads(response.content.decode("utf-8-sig", "replace"))
            except (AttributeError, UnicodeError, ValueError) as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u54cd\u5e94\u65e0\u6cd5\u786e\u8ba4\uff1b\u8bf7\u67e5\u8be2\u540e\u53f0\u540e\u52ff\u91cd\u590d\u63d0\u4ea4") from exc
            if not isinstance(result, dict):
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u54cd\u5e94\u65e0\u6cd5\u786e\u8ba4\uff1b\u8bf7\u67e5\u8be2\u540e\u53f0\u540e\u52ff\u91cd\u590d\u63d0\u4ea4")
            if result.get("successed") is not True:
                message = re.sub(r"<[^>]+>", " ", str(result.get("msg") or "")).strip()
                raise TasteBatchError(message or "\u540e\u53f0\u62d2\u7edd\u65b0\u589e\u53e3\u5473\u7ec4")
            try:
                groups = TasteBatchService(self.client).load_taste_groups(str(store_id))
            except Exception as exc:
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u5df2\u63a5\u6536\u63d0\u4ea4\uff0c\u4f46\u8bfb\u56de\u6838\u5bf9\u5931\u8d25\uff1b\u8bf7\u67e5\u8be2\u53e3\u5473\u5217\u8868\u786e\u8ba4\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4") from exc
            if not any(group.name == draft.name.strip() for group in groups):
                self.write_uncertain = True
                raise TasteBatchUncertain("\u540e\u53f0\u8fd4\u56de\u4fdd\u5b58\u6210\u529f\u4f46\u672a\u8bfb\u56de\u65b0\u53e3\u5473\u7ec4\uff1b\u8bf7\u67e5\u8be2\u540e\u53f0\u786e\u8ba4\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4")
            self.created = True
            sync_stores = result.get("syncStores")
            if isinstance(sync_stores, list) and sync_stores:
                return "\u53e3\u5473\u7ec4\u5df2\u521b\u5efa\u5e76\u8bfb\u56de\u786e\u8ba4\uff1b\u540e\u53f0\u8fd8\u6709\u95e8\u5e97\u540c\u6b65\u63d0\u793a\uff0c\u8bf7\u5728\u540e\u53f0\u6838\u5bf9"
            return "\u53e3\u5473\u7ec4\u5df2\u65b0\u589e\u5e76\u8bfb\u56de\u786e\u8ba4"
        finally:
            self._lock.release()
