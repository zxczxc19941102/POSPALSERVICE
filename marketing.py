"""Verified official marketing pages and account-local access checks."""
from __future__ import annotations

from html.parser import HTMLParser
import json
from typing import Any
from urllib.parse import urlsplit

from mobile_verification import checked_origin
from management import ControlValues


class MarketingControls(ControlValues):
    """Exact non-secret marketing metadata, not all hidden controls on a page."""
    ALLOWED = ControlValues.ALLOWED | {"userList", "hd_codeNumLimit", "hd_couponNumLimit", "hd_isExpireOnActivation",
        "eshopUrlDomain", "hasProductSelectionRule", "showDiffStoreUseDiv"}


PAGES: dict[str, tuple[str, str]] = {
    "pass": ("次卡", "/PassProduct/Manage"),
    "coupon": ("优惠券", "/Promotion/Coupon"),
    "prepaid": ("预付卡", "/PrepaidCard/Rule"),
    "shopping": ("购物卡", "/ShoppingCard/Rule"),
    "privilege": ("权益卡", "/CustomerPrivilegeCard/Rule"),
    "gift": ("礼品包", "/GiftPackage/Manage"),
    "custom_code": ("通用券码管理", "/Promotion/CouponCustomCodeCategoryManage"),
}


class _VisibleText(HTMLParser):
    """Collect page text while excluding scripts, styles, and hidden source code."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored = max(0, self._ignored - 1)

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            text = " ".join(data.split())
            if text:
                self.parts.append(text)


class MarketingPageUnavailable(ValueError):
    """The current account cannot access a requested official marketing page."""


def load_marketing_html(client: Any, kind: str) -> str:
    """Read an account-local page without opening a browser or executing scripts."""
    if kind not in PAGES:
        raise ValueError("未知营销功能")
    title, path = PAGES[kind]
    origin = checked_origin(client.account_origin)
    denied_message = ("该账号未开通或无访问权限" if kind == "custom_code" else "该账号无权访问此营销功能")
    response = client._request("GET", origin + path)
    final = urlsplit(str(response.url))
    expected = urlsplit(origin)
    if (final.scheme != expected.scheme or final.netloc != expected.netloc
            or final.path.rstrip("/").casefold() != path.casefold()):
        if "signin" in final.path.casefold() or "login" in final.path.casefold():
            raise MarketingPageUnavailable("登录已失效，请重新登录")
        raise MarketingPageUnavailable(denied_message)
    if response.status_code in {401, 403, 404}:
        raise MarketingPageUnavailable(denied_message)
    if response.status_code < 200 or response.status_code >= 300:
        raise MarketingPageUnavailable("后台暂时无法读取该营销页面")
    parser = _VisibleText()
    parser.feed(response.content.decode("utf-8", "replace"))
    body = " ".join(parser.parts).casefold()
    denied = ("无权访问", "没有权限", "暂无权限", "权限不足", "未开通该", "该账号未开通", "尚未开通", "未购买该")
    if any(marker in body for marker in denied):
        raise MarketingPageUnavailable(denied_message)
    return response.content.decode("utf-8-sig", "replace")


def check_page_access(client: Any, kind: str) -> str:
    """Retain the existing read-only entitlement check for callers."""
    load_marketing_html(client, kind)
    title, _path = PAGES[kind]
    origin = checked_origin(client.account_origin)
    denied_message = "\u8be5\u8d26\u53f7\u672a\u5f00\u901a\u6216\u65e0\u8bbf\u95ee\u6743\u9650"
    if kind == "custom_code":
        # Verified from the official page script: this is the read-only initial
        # list request and carries an empty form body. Empty categories are still
        # a successful entitlement check; only the server success flag decides.
        access = client._request("POST", origin + "/Promotion/LoadCustomCodeCategoryList", data={})
        if access.status_code in {401, 403, 404}:
            raise MarketingPageUnavailable(denied_message)
        try:
            payload = json.loads(access.content.decode("utf-8", "replace"))
        except (TypeError, ValueError) as exc:
            raise MarketingPageUnavailable("无法确认通用券码开通状态，请检查后台访问权限") from exc
        if not isinstance(payload, dict) or payload.get("successed") is not True:
            raise MarketingPageUnavailable(denied_message)
    return title
