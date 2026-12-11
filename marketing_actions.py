"""Account-scoped marketing operations discovered from official list controls.

Descriptors are inert data. Only known CSS classes can open official editors;
no server supplied onclick, URL or JavaScript is ever evaluated by the desktop.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
import uuid
from typing import Any

from marketing import MarketingPageUnavailable, PAGES
from reports import HtmlNode, ReportRow, display_text

# This is a whitelist, not a list of buttons to manufacture on every record.
CONTROLS = {
    "pass": {"btnEditPassProduct", "btnEditPassProductCombo"},
    "coupon": {"btnEditPromotion", "btnProduceCode", "shareCouponQrCode"},
    "prepaid": {"btnCreateCard", "btnEditRule"},
    "shopping": {"btnEditRule"},
    "privilege": {"btnEditRule", "btnDeleteRule"},
    "gift": {"btnEdit", "produceGiftPackageCode", "shareCouponQrCode"},
    "custom_code": {"updateGroup", "deleteGroup", "is-edit2"},
}


# Exact read endpoints observed in official marketing scripts. Inspection blocks
# every other POST, including saves, deletes, uploads and card/code issuance.
INSPECT_READ_PATHS = frozenset({
    '/Account/LoadSubStoresByUserIdDDLJson',
    '/Account/LoadSubStoresWithGradeDDLJson',
    '/Account/LoadSyncStores',
    '/Account/LoadUserUIConfigCustomJson',
    '/Cashier/LoadCasheirDDLJson',
    '/Category/LoadCategoryDDLJson',
    '/CustomerPrivilegeCard/GetRuleDetail',
    '/CustomerPrivilegeCard/LoadPromotionComboGroupList',
    '/CustomerPrivilegeCard/LoadRules',
    '/GiftPackage/GetGiftPackageWxMiniAppQrCode',
    '/GiftPackage/LoadGiftPackage',
    '/GiftPackage/LoadGiftPackages',
    '/PassProduct/CheckDelete',
    '/PassProduct/ExistPassProductCategory',
    '/PassProduct/FindPassProduct',
    '/PassProduct/LoadPassProductCategorys',
    '/PassProduct/LoadPassProducts',
    '/PrepaidCard/FindRule',
    '/PrepaidCard/LoadCardsByPage',
    '/PrepaidCard/LoadCardsSummary',
    '/PrepaidCard/LoadPrepaidCardBalanceChangeLogsByPage',
    '/PrepaidCard/LoadPrepaidCardBalanceChangeLogsSummary',
    '/PrepaidCard/LoadRuleSummary',
    '/PrepaidCard/LoadRules',
    '/Product/LoadProductTagDDLJson',
    '/Product/LoadProductSelectorView',
    '/Product/LoadProductsForBind',
    '/Product/LoadProductsForPromotionBind',
    '/Product/LoadStoreProductTagGroups',
    '/ProductBrand/LoadStoreProductBrands',
    '/Promotion/CheckHasWechatShopVip',
    '/Promotion/FindPromotionCoupon',
    '/Promotion/GetWxMiniAppConfig',
    '/Promotion/GetWxMiniAppQrCode',
    '/Promotion/LoadAvailablePromotionRulesByUserIdDDLJson',
    '/Promotion/LoadCustomCodeCategoryDDL',
    '/Promotion/LoadCustomCodeCategoryList',
    '/Promotion/LoadCustomPaymethodDDL',
    '/Promotion/LoadDiscountProducts',
    '/Promotion/LoadEnableProductsForBind',
    '/Promotion/LoadMarketingActivityTags',
    '/Promotion/LoadProductsForBindByUids',
    '/Promotion/LoadPromotionCouponCodeStoresCount',
    '/Promotion/LoadPromotionCouponCodes',
    '/Promotion/LoadPromotionCouponStoreCount',
    '/Promotion/LoadPromotionCouponSummary',
    '/Promotion/LoadPromotionCouponsByPage',
    '/Promotion/LoadPromotionCouponsDDLJson',
    '/Promotion/LoadPromotionDDLPaymentMethods',
    '/Promotion/LoadPromotionProducts',
    '/Promotion/LoadSalePromotionCouponCodes',
    '/Setting/LoadCustomPayMethodsDDLJson',
    '/Setting/LoadMarketingActivityTagGroups',
    '/ShoppingCard/FindRule',
    '/ShoppingCard/LoadNewCategorysWithDiscount',
    '/ShoppingCard/LoadProductsForBind',
    '/ShoppingCard/LoadProductsForBindByUids',
    '/ShoppingCard/LoadRuleWithUserIdDDLJson',
    '/ShoppingCard/LoadRules',
    '/Ticketing/LoadCategorys',
    '/TicketingShoppingCard/LoadTicketingRulesForBindByPage',
    '/TicketingShoppingCard/SummaryTicketingRulesForBind',
})


@dataclass(frozen=True)
class MarketingAction:
    """Exact record identity and a known official control, never executable code."""

    control: str
    label: str
    identity: tuple[tuple[str, str], ...]


@dataclass
class MarketingRow(ReportRow):
    """Keep marketing action metadata out of unrelated read-only reports."""

    actions: tuple[MarketingAction, ...] = ()


def _visible(node: HtmlNode) -> bool:
    """Honor the website's hidden/disabled controls, including their ancestors."""
    current = node
    while current is not None:
        attrs = current.attrs
        if ("hidden" in attrs or "disabled" in attrs or attrs.get("aria-disabled") == "true"
                or set(attrs.get("class", "").split()) & {"nodis", "hidden", "hide", "disabled"}
                or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attrs.get("style", ""), re.I)):
            return False
        current = getattr(current, "parent", None)
    return True


def table_actions(kind: str, row: HtmlNode, cell: HtmlNode) -> tuple[MarketingAction, ...]:
    """Use actual visible anchors in the actual operation cell, in server order."""
    output = []
    for node in cell.walk("a"):
        known = set(node.attrs.get("class", "").split()) & CONTROLS.get(kind, set())
        if len(known) != 1 or not _visible(node):
            continue
        control = next(iter(known))
        keys = ("data-userid", "data-uid") if kind == "privilege" else ("data",)
        source = row.attrs
        if control == "btnEditPassProductCombo":
            source, keys = node.attrs, ("data-rule-id", "data-rule-user-id")
        identity = tuple((key, str(source.get(key, ""))) for key in keys)
        if not all(re.fullmatch(r"[0-9]{1,24}", value) for _, value in identity):
            continue
        label = display_text(node, multiline=False)
        if label:
            output.append(MarketingAction(control, label, identity))
    return tuple(output)


def custom_actions(group: dict, coupon: dict, parent: bool) -> tuple[MarketingAction, ...]:
    """Default groups and child stores must not gain invented category rights."""
    if not parent:
        return ()
    uid = str(group.get("TxtUid", group.get("uid", "")))
    user = str(group.get("userId", ""))
    if not re.fullmatch(r"-?[0-9]{1,24}", uid) or not user.isdecimal():
        return ()
    identity = (("data-groupuid", uid), ("data-groupuserid", user))
    result = []
    if uid != "-1":
        result.extend((MarketingAction("updateGroup", "编辑分类", identity),
                       MarketingAction("deleteGroup", "删除分类", identity)))
    coupon_uid = str(coupon.get("txtUid", coupon.get("uid", "")))
    if coupon and re.fullmatch(r"[0-9]{1,24}", coupon_uid):
        result.append(MarketingAction("is-edit2", "编辑", (("data-couponuid", coupon_uid),)))
    return tuple(result)


def prepare_action(reader: Any, kind: str, query: Any, page: int, size: int,
                   action: MarketingAction) -> dict:
    """Re-read permissions before opening; this function runs only in a worker."""
    if kind not in CONTROLS or action.control not in CONTROLS[kind]:
        raise MarketingPageUnavailable("后台未提供该操作")
    # Refresh the page as well: parent/child-store access may have changed.
    reader.contexts.pop(kind, None)
    reader.snapshots.clear()
    result = reader.query(kind, query, page, size)
    if not any(action in getattr(row, "actions", ()) for row in result.rows):
        raise MarketingPageUnavailable("记录已变化或操作权限已失效，请重新查询")
    context = reader.contexts[kind]
    return {"kind": kind, "control": action.control, "identity": list(action.identity),
            "store": query.store or context.current_store,
            "nonce": uuid.uuid4().hex, "path": PAGES[kind][1],
            "snapshots": {path: json.dumps(payload, ensure_ascii=True)
                          for path, payload in reader.snapshots.items()}}


def action_script(action: dict) -> str:
    """Install an observer before website scripts; trigger only the chosen entry.

    Never click save/confirm/issue buttons. Destructive list entries open the
    website's own confirmation; the user must explicitly confirm there.
    """
    kind, control = action.get("kind"), action.get("control")
    if kind not in CONTROLS or control not in CONTROLS[kind]:
        raise ValueError("Unknown marketing control")
    identity = action.get("identity", [])
    allowed_keys = {"data", "data-uid", "data-userid", "data-rule-id", "data-rule-user-id",
                    "data-groupuid", "data-groupuserid", "data-couponuid"}
    if not identity or any(k not in allowed_keys or not re.fullmatch(r"-?[0-9]{1,24}", str(v)) for k, v in identity):
        raise ValueError("Invalid marketing identity")
    config = json.dumps({"kind": kind, "control": control, "identity": identity,
                         "store": str(action.get("store", "")), "nonce": str(action.get("nonce", "")),
                         "path": PAGES[kind][1]}, ensure_ascii=True)
    return r'''(() => {
    if (window.__pospalMarketingAction) return;
    const cfg = CONFIG;
    if (location.pathname.toLowerCase() !== cfg.path.toLowerCase()) return;
    const key = '__pospalMarketingOnce_' + cfg.nonce;
    if (sessionStorage.getItem(key)) return;
    const state = window.__pospalMarketingAction = {status:'waiting'};
    let observer, timer, queued = false, storeSet = false;
    function finish(status) {
        state.status = status;
        if (status === 'opened') {
            sessionStorage.setItem(key, '1');
            if (window.chrome && chrome.webview) chrome.webview.postMessage({pospalMarketingAction:'opened'});
        }
        if (observer) observer.disconnect();
        clearTimeout(timer);
        const notice = document.getElementById('pospal-action-notice');
        if (notice) notice.textContent = status === 'opened'
            ? '已打开所选记录的后台操作；保存或删除需手动确认，关闭后自动重新查询。'
            : '无法定位所选记录或权限已变化，请关闭窗口后重新查询。';
    }
    // Official formPost uses target=_blank. Keep same-account editor/navigation
    // inside this owned WebView; never launch an external browser.
    const submit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function() {
        const url = new URL(this.action, location.href);
        if (url.origin !== location.origin) throw new Error('Blocked external form');
        this.target = '_self';
        return submit.call(this);
    };
    document.addEventListener('click', e => {
        const link = e.target.closest && e.target.closest('a[target="_blank"]');
        if (link && new URL(link.href, location.href).origin === location.origin) link.target = '_self';
    }, true);
    document.addEventListener('submit', e => {
        const url = new URL(e.target.action, location.href);
        if (url.origin !== location.origin) e.preventDefault();
        else e.target.target = '_self';
    }, true);
    function attempt() {
        queued = false;
        if (!document.body || !window.jQuery) return;
        if (!document.getElementById('pospal-action-notice')) {
            const notice = document.createElement('div');
            notice.id = 'pospal-action-notice';
            notice.style.cssText = 'position:sticky;top:0;z-index:99999;padding:10px;background:#fdf8ef;color:#606266;border-bottom:1px solid #dcdfe6';
            notice.textContent = '正在定位所选记录的后台操作…';
            document.body.prepend(notice);
        }
        if (['pass','prepaid','shopping','gift'].includes(cfg.kind) && cfg.store) {
            const selector = window.userSelector;
            if (!selector || typeof selector.getSelectedValue !== 'function') return;
            if (String(selector.getSelectedValue()) !== cfg.store) {
                if (storeSet || typeof selector.setSelectedValue !== 'function') return;
                storeSet = true;
                selector.setSelectedValue(cfg.store);
                if (String(selector.getSelectedValue()) !== cfg.store) return;
            }
        }
        const candidates = document.querySelectorAll('.' + cfg.control);
        for (const node of candidates) {
            const match = cfg.identity.every(([key,value]) => {
                let current = node;
                while (current && !current.hasAttribute(key)) current = current.parentElement;
                return current && current.getAttribute(key) === value;
            });
            if (!match) continue;
            // Hidden dropdown items in custom-code menus are legitimate only
            // for parent stores. The native preflight checks isParent as well.
            if (cfg.kind === 'custom_code') {
                if (typeof isParent === 'undefined' || !isParent) return finish('unavailable');
            } else if (!node.getClientRects().length || node.closest('.nodis,.hidden,.disabled,[disabled]')) {
                return finish('unavailable');
            }
            // Microtask observes the completed AJAX render AND its bound handlers.
            finish('opened');
            node.click();
            return;
        }
    }
    observer = new MutationObserver(() => {
        if (!queued) { queued = true; queueMicrotask(attempt); }
    });
    observer.observe(document, {childList:true, subtree:true});
    document.addEventListener('DOMContentLoaded', attempt, {once:true});
    timer = setTimeout(() => finish('unavailable'), 20000);
})();'''.replace('CONFIG', config)
