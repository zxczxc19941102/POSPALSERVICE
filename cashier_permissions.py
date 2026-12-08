"""Observed cashier permission contracts; private employee data stays in worker memory."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import json
import re
import threading
from typing import Any, Callable, Iterable
from reports import Fragment, HtmlNode

REVERSED = frozenset("1356752338915953766 1369635735297559806 1473430314500210927 1546936201905271241 1721804323489124745 1604401832022021415 1401955886445701772 1599639415973965160 1369619075620716938 1356752201808131018 1382652989415116854 122443288239504860 1224432882395000001 1473430314500210940 1565232655475777109".split())
# Read-back materializes these absent mobile/shop grants as enable=0 (also denied).
DEFAULT_DENIED_UIDS = frozenset({"1743150784765100023", "1743150784765100024", "1657598202209171207"})
DEPENDENCIES = {
    "auth_showStock": "auth_stockTaking", "auth_changeToZero": "auth_stockTaking",
    "auth_stockTakingShowPurchasePrice": "auth_stockTaking", "auth_submitStockTaking": "auth_stockTaking",
    "auth_confirmStockTaking": "auth_stockTaking", "auth_forbidStockTakingSubmit": "auth_stockTaking",
    "auth_directReverse": "cb_cancelTicket", "auth_reverseAndReuse": "cb_cancelTicket",
    "auth_deleteProductAuth": "auth_editProductAuth", "auth_enableProductAuth": "auth_editProductAuth",
    "cb_stockFlowAllocatePrice": "cb_stockFlowAllocate", "cb_updateAppointmentOnlySelf": "cb_updateAppointment",
    "cb_deleteAppointmentOnlySelf": "cb_deleteAppointment", "cb_forbidEditCustomerCategory": "cb_editCustomer",
    "cb_editRequestPrice": "cb_scanRequestPrice", "requestDiscardAuth": "discardNotAllowAuth",
    "comfirmDiscardAuth": "discardNotAllowAuth", "debtDiscountRepayAuth": "debtRepayAuth",
}
EXCLUSIVE = (("auth_inputAmount", "auth_showHandoverDetail"), ("auth_viewProductAuth", "auth_editProductAuth"))
CATEGORY_NAMES = {"client": "收银端", "mobileWork": "移动作业", "cloud": "云端权限", "cdp": "CDP权限", "supply": "供应链权限", "myShop": "我的店铺", "productData": "商品数据", "allocation": "分拣端", "xianKaoJianPOS": "现烤间", "ziZhuShouYin": "自助收银"}
PARAM_LABELS = {"lowestDiscount": "最低折扣（%）", "lowestDiscountPrice": "折让限额（元）", "limitRoundingMaxAmount": "单笔抹零金额上限（元）", "cancelTicketDaysLimit": "可撤销天数", "enterpriseProductRequestItemDiscountLimit": "单品最低折扣（%）", "enterpriseProductRequestItemDiscountAmountLimit": "单品折让限额（元）", "enterpriseProductRequestOrderDiscountLimit": "整单最低折扣（%）", "enterpriseProductRequestOrderDiscountAmountLimit": "整单优惠限额（元）"}
RANGE_LABELS = {"CashierProductAuths": "允许访问的商品分类", "AssignPaymentCodes": "指定支付方式", "AssignPromotionRules": "指定优惠券", "OrderHiddenCategoryUids": "点单隐藏的商品分类", "GiftProducts": "可赠送商品范围"}

class PermissionError(ValueError):
    """Privacy-safe error that may be displayed verbatim."""

def chain(node: HtmlNode) -> Iterable[HtmlNode]:
    while node:
        yield node
        node = node.parent

def has_class(node: HtmlNode, name: str) -> bool:
    return name in node.attrs.get("class", "").split()

def closest(node: HtmlNode, predicate: Callable[[HtmlNode], bool]) -> HtmlNode | None:
    return next((n for n in chain(node) if predicate(n)), None)

def uid(item: dict, key: str = "authUid") -> str:
    """Keep 64-bit permission identifiers out of floating point conversions."""
    return str(item.get({"authUid": "txtAuthUid", "uid": "txtUid", "categoryUid": "txtCategoryUid"}.get(key, "")) or item.get(key, ""))

def active(value: Any) -> bool:
    return value not in (False, 0, "0", None, "", "false")

@dataclass(frozen=True)
class PermissionOption:
    key: str
    label: str
    category: str
    sub: str
    group: str
    ids: tuple[str, ...]
    kind: str = "client"
    dom_id: str = ""
    data_type: int = 0
    explicit_enable: bool = False
    disabled: bool = False
    hint: str = ""
    web_link: str = ""

@dataclass(frozen=True)
class Parameter:
    key: str
    label: str
    category: str
    sub: str
    parent: str = ""

@dataclass
class PermissionDocument:
    """Safe UI view model: never includes password, telephone, cookie or raw DTO."""
    number: str
    name: str
    role: str
    options: list[PermissionOption]
    categories: dict[str, str]
    subtabs: dict[str, dict[str, str]]
    selected: dict[str, bool]
    parameters: list[Parameter] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)
    settings: dict[str, str] = field(default_factory=dict)
    ranges: dict[str, list[str]] = field(default_factory=dict)
    choices: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    locked: bool = False
    notices: list[str] = field(default_factory=list)
    unavailable_ranges: set[str] = field(default_factory=set)
    independent_stock: bool = False
    _initial: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for key in RANGE_LABELS:
            self.ranges.setdefault(key, [])
            self.choices.setdefault(key, [])
        if not self._initial:
            self._initial = self.snapshot()

    def snapshot(self) -> dict:
        return deepcopy({"selected": self.selected, "values": self.values, "settings": self.settings, "ranges": self.ranges})

    def reset(self) -> None:
        for name, values in self._initial.items():
            setattr(self, name, deepcopy(values))

    def by_id(self, dom_id: str) -> PermissionOption | None:
        return next((o for o in self.options if o.dom_id == dom_id), None)

    def checked(self, dom_id: str) -> bool:
        option = self.by_id(dom_id)
        return bool(option and self.selected.get(option.key))

    def _parent(self, option: PermissionOption) -> PermissionOption | None:
        parent = DEPENDENCIES.get(option.dom_id)
        if option.dom_id == "auth_showStock" and self.independent_stock:
            parent = None
        return self.by_id(parent) if parent else None

    def category_editable(self, category: str) -> bool:
        """The shop login gate freezes descendants without clearing stored grants."""
        return not self.locked and (category != "myShop" or active(self.settings.get("allowMyShopLoginAuth", "0")))

    def editable(self, option: PermissionOption) -> bool:
        return self.category_editable(option.category) and not option.disabled

    def set_option(self, key: str, checked: bool) -> list[str]:
        """Apply prerequisites, shared menu links and exclusive modes atomically."""
        options = [o for o in self.options if o.key == key]
        if not options or not all(self.editable(o) for o in options):
            return []
        original, notes, visited = self.selected.copy(), [], set()
        def change(option: PermissionOption, state: bool) -> bool:
            if (option.key, state) in visited:
                return True
            visited.add((option.key, state))
            if not self.editable(option):
                return self.selected.get(option.key, False) == state
            if state:
                parent = self._parent(option)
                if parent and not change(parent, True):
                    return False
                for pair in EXCLUSIVE:
                    if option.dom_id in pair:
                        other = self.by_id(pair[1 - pair.index(option.dom_id)])
                        if other and self.selected.get(other.key):
                            if not self.editable(other):
                                notes.append(f"{option.label}与后台锁定的{other.label}互斥，未勾选")
                                return False
                            change(other, False)
                            notes.append(f"{option.label}与{other.label}互斥，已取消后者")
            self.selected[option.key] = state
            if not state:
                for child in self.options:
                    parent = self._parent(child)
                    if parent and parent.key == option.key and not change(child, False):
                        return False
            if option.dom_id == "saleTicketRefundAuth":
                other = self.by_id("noneTicketRefundAuth")
                if other and not change(other, state):
                    return False
            for linked in self.options:
                if ((option.web_link and linked.kind == "web" and option.web_link in linked.ids)
                        or (option.kind == "web" and linked.web_link and linked.web_link in option.ids)):
                    if not change(linked, state):
                        return False
            return True
        if not change(options[0], bool(checked)):
            self.selected = original
        return list(dict.fromkeys(notes))

    def select_all(self, options: Iterable[PermissionOption], checked: bool) -> list[str]:
        """Include official unselect_for_all leaves, except genuine locks/conflicts."""
        leaves, before, notes, skip = list(options), self.selected.copy(), [], set()
        if checked:
            keys = {o.key for o in leaves}
            for first, second in EXCLUSIVE:
                a, b = self.by_id(first), self.by_id(second)
                if a and b and a.key in keys and b.key in keys:
                    keep = a if first == "auth_inputAmount" and before.get(a.key) and not before.get(b.key) else b
                    skip.add(b.key if keep is a else a.key)
                    notes.append(f"互斥项保留：{keep.label}")
        for option in leaves:
            if option.key not in skip:
                notes.extend(self.set_option(option.key, checked))
        disabled = len({o.key for o in leaves if not self.editable(o)})
        if disabled:
            notes.append(f"跳过 {disabled} 项禁止编辑的权限（后台锁定或登录开关关闭）")
        return list(dict.fromkeys(notes))

    def changes(self) -> list[str]:
        lines, seen = [], set()
        for o in self.options:
            if o.key not in seen and self.selected.get(o.key) != self._initial["selected"].get(o.key):
                lines.append(f"{'勾选' if self.selected.get(o.key) else '取消'} · {self.categories[o.category]} / {o.label}")
            seen.add(o.key)
        for p in self.parameters:
            if self.values.get(p.key, "") != self._initial["values"].get(p.key, ""):
                lines.append(f"参数 · {p.label}：{self._initial['values'].get(p.key) or '空'} → {self.values.get(p.key) or '空'}")
        labels = {"limitProductAuth": "限制商品数据", "allowMyShopLoginAuth": "允许登录我的店铺", "clientLoginType": "收银端登录方式"}
        for key, value in self.settings.items():
            if value != self._initial["settings"].get(key):
                lines.append(f"{labels.get(key, key)}：{self._initial['settings'].get(key)} → {value}")
        for key, value in self.ranges.items():
            old = set(self._initial["ranges"].get(key, []))
            if set(value) != old:
                mapping = dict(self.choices.get(key, []))
                added = '、'.join(mapping.get(v, '保留项目') for v in sorted(set(value) - old))
                removed = '、'.join(mapping.get(v, '保留项目') for v in sorted(old - set(value)))
                lines.append(f"{RANGE_LABELS[key]}：新增 {added or '无'}；取消 {removed or '无'}")
        return lines

    def validate(self) -> None:
        if self.locked:
            raise PermissionError("后台限制为角色权限，当前工号不允许手动修改权限")
        for first, second in EXCLUSIVE:
            if self.checked(first) and self.checked(second):
                raise PermissionError(f"{self.by_id(first).label}与{self.by_id(second).label}不能同时勾选")
        changed = self.selected != self._initial["selected"]
        for option in self.options:
            if self.selected.get(option.key) != self._initial["selected"].get(option.key) and (self.locked or option.disabled):
                # Pending edits made before closing the login gate remain saveable.
                raise PermissionError("后台禁止编辑的权限不能修改")
            parent = self._parent(option)
            if changed and self.selected.get(option.key) and parent and not self.selected.get(parent.key):
                raise PermissionError(f"{option.label}需要先勾选{parent.label}")
        for key, selected in self.ranges.items():
            if key in self.unavailable_ranges and set(selected) != set(self._initial["ranges"].get(key, [])):
                raise PermissionError(f"{RANGE_LABELS[key]}当前后台未返回可核对字段，暂不支持修改")
            known = {str(value) for value, _label in self.choices.get(key, [])}
            unknown = set(map(str, selected)) - known
            if unknown:
                raise PermissionError(f"{RANGE_LABELS.get(key, '权限范围')}包含后台未返回的项目，请重新读取")
            if key == "CashierProductAuths" and "0" in selected and len(selected) > 1:
                raise PermissionError("商品分类“无”不能与其他分类同时选择")
        for p in self.parameters:
            text = self.values.get(p.key, "").strip()
            required = p.parent and self.checked(p.parent) and p.key == "limitRoundingMaxAmount"
            if required and not text:
                raise PermissionError(f"请填写{p.label}")
            if not text:
                continue
            try:
                number = Decimal(text)
            except InvalidOperation as exc:
                raise PermissionError(f"{p.label}必须是数字") from exc
            if not number.is_finite() or number < 0:
                raise PermissionError(f"{p.label}必须为有限非负数")
            if p.key in {"limitRoundingMaxAmount", "cancelTicketDaysLimit"} and number <= 0:
                raise PermissionError(f"{p.label}必须大于0")
            if (p.key == "lowestDiscount" or p.key.endswith("DiscountLimit")) and number > 100:
                raise PermissionError(f"{p.label}必须在0至100之间")
            if p.key == "lowestDiscount" and number != number.to_integral_value():
                raise PermissionError("最低折扣必须为0至100的整数")
            if p.key == "cancelTicketDaysLimit" and number != number.to_integral_value():
                raise PermissionError("可撤销天数必须为正整数")
        if self.settings.get("limitProductAuth") == "1" and not self.ranges.get("CashierProductAuths"):
            raise PermissionError("已限制商品数据，请选择商品分类（或明确选择“无”）")

def _permission_maps(raw: dict) -> tuple[dict, set, dict]:
    client = {uid(it): it for it in raw.get("cashierAuths", []) if isinstance(it, dict)}
    web = {str(it["webMenuId"]) for it in raw.get("cashierWebAuths", []) if isinstance(it, dict) and active(it.get("enable", 1))}
    common = {(int(it["dataType"]), uid(it)): active(it.get("enable", 1)) for it in raw.get("myShopCommonAuths", []) if isinstance(it, dict) and "dataType" in it}
    if not common:
        common.update({(0, uid(it)): active(it.get("isEnable", it.get("enable", 1))) for it in raw.get("myShopAuths", [])})
        common.update({(1, key): active(it.get("enable", 0)) for key, it in client.items()})
        common.update({(2, str(it.get("menuUid"))): True for it in raw.get("MyShopCashierCustomMenus", [])})
    return client, web, common


def permission_states(options: Iterable[PermissionOption], raw: dict) -> dict[str, bool]:
    """Decode every visible checkbox from server data, including reversed grants."""
    client, web, common = _permission_maps(raw)
    result: dict[str, bool] = {}
    for option in options:
        if option.kind == "field":
            checked = active(raw.get("authFrontend" if option.ids[0] == "cashAuth" else "authBackend"))
        elif option.kind == "web":
            checked = all(value in web for value in option.ids)
        elif option.kind == "myshop":
            checked = all(common.get((option.data_type, value), False) for value in option.ids)
        else:
            checked = all((value not in client) if value in REVERSED else
                          (value in client and active(client[value].get("enable", 1))) for value in option.ids)
        result[option.key] = checked
    return result


def parse_permissions(html: str, raw: dict, trees: dict[str, str], cfg: dict, locked: bool = False, ai: bool = False) -> PermissionDocument:
    """Read real public form metadata without executing any server-provided scripts."""
    fragment = Fragment(html)
    root = next((n for n in fragment.root.walk("div") if n.attrs.get("id") == "authSettingDiv"), None)
    if root is None:
        raise PermissionError("无法读取权限表单，请确认登录有效且有员工编辑权限")
    flags = {k: v == "true" for k, v in re.findall(r"\b(?:var\s+)?(has\w+|onlyAllowUseRoleAuth)\s*=\s*(true|false)\s*;", html)}
    flags["onlyAllowUseRoleAuth"] = locked or flags.get("onlyAllowUseRoleAuth", False)
    categories: dict[str, str] = {}
    subtabs: dict[str, dict[str, str]] = {}
    for n in root.walk("div"):
        a = n.attrs
        if has_class(n, "navItem") and "data-type" in a and not has_class(n, "nodis"):
            categories[a["data-type"]] = n.text()
        if has_class(n, "navItem") and a.get("data-subtype"):
            parent = closest(n.parent, lambda p: bool(p.attrs.get("data-type")))
            if parent:
                subtabs.setdefault(parent.attrs["data-type"], {})[a["data-subtype"]] = n.text()
    options: list[PermissionOption] = []
    show, hide = set(map(str, cfg.get("showList", []))), set(map(str, cfg.get("hideList", [])))
    production = {"202609101430000001", "202609101430000002", "202609101430000003", "1784614381549562375", "1784614381549531014", "1784614381549508986", "1795700724658386453"}
    production_visible = bool(show & production)
    rendered_categories = set(categories)

    def collect(container: HtmlNode, category: str, kind: str) -> None:
        tabnames = subtabs.setdefault(category, {"all": "全部"})
        for n in container.walk("li"):
            if has_class(n, "parentMenu"):
                tabnames[n.attrs.get("data", "")] = n.text()
        for n in container.walk("div"):
            if closest(n, lambda p: has_class(p, "myshop-tab-nav")) and has_class(n, "navItem"):
                tabnames[n.attrs.get("data", "")] = n.text()
        for n in container.walk("input"):
            a = n.attrs
            if a.get("type") != "checkbox" or not a.get("value"):
                continue
            if kind == "web" and not has_class(n, "webAuth"):
                continue
            if kind != "web" and not has_class(n, "option"):
                continue
            ids = tuple(s.strip() for s in a["value"].split(",") if s.strip())
            if not ids:
                continue
            leaf = closest(n, lambda p: p.tag == "li") or n.parent
            if kind == "client":
                if any(has_class(p, "partnerAuth") for p in chain(n)) and not cfg.get("_partner", True):
                    continue
                if any(has_class(p, "checkChainstoreSupply") for p in chain(n)) and not cfg.get("_chain", True):
                    continue
                hidden = any(has_class(p, "html_del") for p in chain(n))
                if set(ids) & show:
                    hidden = False
                if set(ids) & hide:
                    hidden = True
                if has_class(n, "productionManufacturingAuth"):
                    hidden = not production_visible
                if hidden:
                    continue
                if any(has_class(p, "AIQualityControl") for p in chain(n)) and not ai:
                    continue
                if leaf.attrs.get("id") == "li_exportCustomer" and not flags.get("hasStoreExportCustomerAuth", True):
                    continue
                if leaf.attrs.get("id") == "li_editShoppingCardBalance" and not flags.get("hasShoppingCardBalanceEditAuth", True):
                    continue
            group_node = closest(n, lambda p: has_class(p, "subMenuArea"))
            sub_node = closest(n, lambda p: bool(p.attrs.get("data-subtype") or (kind == "web" and p.tag == "ul" and p.attrs.get("data")) or (kind == "myshop" and p.attrs.get("data-parent-auth"))))
            sub = (sub_node.attrs.get("data-subtype") or sub_node.attrs.get("data-parent-auth") or sub_node.attrs.get("data")) if sub_node else "general"
            title_node = next((x for x in group_node.walk("li") if has_class(x, "groupAuth")), None) if group_node else None
            group = title_node.text() if title_node else tabnames.get(sub, "常规权限")
            label = a.get("data-text") or leaf.text()
            dt = int(a.get("data-data-type", "0"))
            actual_kind = "field" if ids[0] in {"cashAuth", "backAuth"} else kind
            key = actual_kind + ":" + (str(dt) + ":" if actual_kind == "myshop" else "") + ",".join(ids)
            disabled = "disabled" in a or has_class(n, "storeAuthDisabled")
            if a.get("id") in {"auth_showStock", "auth_deleteProductAuth"} and not has_class(n, "storeAuthDisabled"):
                disabled = False  # The official page enables these after their parent is selected.
            if a.get("id") == "auth_profit" and not flags.get("hasEditProfitAuth", True):
                disabled = True
            hint = leaf.text()
            if hint.startswith(label):
                hint = hint[len(label):].strip()
            opt = PermissionOption(key, label, category, sub or "general", group or "常规权限", ids, actual_kind, a.get("id", ""), dt, has_class(n, "memberDepositAuth") or has_class(n, "productionManufacturingAuth"), disabled, hint, a.get("data-webvalue", ""))
            options.append(opt)
            categories.setdefault(category, CATEGORY_NAMES.get(category, category))
            tabnames.setdefault(sub or "general", group or "常规权限")

    for n in root.walk("div"):
        if n.attrs.get("id") in {"clientAuth", "mobileWorkAuthDiv", "allocationAuth", "xianKaoJianAuth", "ziZhuShouYinAuth"}:
            category = n.attrs.get("data-type", "client")
            if rendered_categories and category not in rendered_categories:
                continue
            if category in cfg.get("_hidden_categories", []):
                categories.pop(category, None)
                continue
            if category == "mobileWork" and not flags.get("hasMobileWorkVip", True):
                categories.pop(category, None)
                continue
            collect(n, category, "client")
    for category, tree in trees.items():
        if tree:
            collect(Fragment(tree).root, category, "myshop" if category == "myShop" else "web")
        elif category in {"cloud", "cdp", "supply"}:
            categories.pop(category, None)
    selected = permission_states(options, raw)
    parameters, values = [], {}
    ext = raw.get("cashierExt") or {}
    enterprise = next((n.attrs.get("value") == "1" for n in root.walk("input") if n.attrs.get("id") == "hd_hasEnterpriseProductRequestDiscountAmountLimitAuth"), False)
    for n in root.walk("input"):
        key = n.attrs.get("id", "").removeprefix("edit_")
        if key not in PARAM_LABELS or (key.startswith("enterprise") and not enterprise):
            continue
        if key == "cancelTicketDaysLimit" and any(has_class(n, "nodis") for n in chain(n)):
            continue
        if any(has_class(n, "html_del") for n in chain(n)):
            continue
        sub_node = closest(n, lambda p: bool(p.attrs.get("data-subtype")))
        parent = {"cancelTicketDaysLimit": "cb_cancelTicket", "limitRoundingMaxAmount": "cb_limitRoundingMaxAmount"}.get(key, "")
        parameters.append(Parameter(key, PARAM_LABELS[key], "client", sub_node.attrs["data-subtype"] if sub_node else "general", parent))
        values[key] = "" if ext.get(key) is None else str(ext[key])
    doc = PermissionDocument(str(raw.get("jobNumber", "")), str(raw.get("name", "")), "无", options, categories, subtabs, selected, parameters, values,
        {key: str(raw.get(key, 0)) for key in ("limitProductAuth", "allowMyShopLoginAuth", "clientLoginType")}, locked=flags["onlyAllowUseRoleAuth"], independent_stock=flags.get("hasSeparateMingPanCashierAuth", False))
    return doc


def _range_values(raw: dict, key: str) -> list[str]:
    result = []
    for item in raw.get(key, []) or []:
        if key == "OrderHiddenCategoryUids":
            result.append(str(item))
        elif key == "CashierProductAuths":
            result.append(uid(item, "categoryUid"))
        elif key == "AssignPaymentCodes":
            result.append(str(item["code"]))
        elif key == "AssignPromotionRules":
            result.append(str(item["promotionRuleUserId"]) + "_" + str(item["promotionRuleUid"]))
        elif key == "GiftProducts":
            result.append(str(item.get("productUid") or uid(item.get("Product", {}), "uid")))
    return list(dict.fromkeys(result))


def _semantic(raw: dict) -> dict:
    """Compare meanings, not generated relation row IDs and timestamps."""
    client, web, common = _permission_maps(raw)
    ignored = {"cashierAuths", "cashierWebAuths", "myShopCommonAuths", "myShopAuths", "MyShopCashierCustomMenus", "createdDatetime", "updatedDatetime", "CashierAuthUidTextMapping", "EmployeeRoleUids", "EmployeeRoleUserIds", "employeeRoleName"} | set(RANGE_LABELS)
    result = {k: deepcopy(v) for k, v in raw.items() if k not in ignored}
    result["cashierAuths"] = sorted((key, str(it.get("enable", 1))) for key, it in client.items()
                                  if key not in DEFAULT_DENIED_UIDS or active(it.get("enable", 1)))
    result["cashierWebAuths"] = sorted(web)
    result["myShopCommonAuths"] = sorted((str(dt), key, enabled) for (dt, key), enabled in common.items() if enabled)
    for key in RANGE_LABELS:
        result[key] = sorted(_range_values(raw, key))
    roles = raw.get("CashierEmployeeRoles") or []
    result["CashierEmployeeRoles"] = sorted(
        (str(item.get("EmployeeRoleTxtUid") or item.get("employeeRoleUid") or item.get("roleUid") or ""),
         str(item.get("userId") or ""))
        for item in roles if isinstance(item, dict)
    )
    ext = result.get("cashierExt")
    # Saving/clearing the first parameter may create an empty extension relation.
    result["cashierExt"] = {}
    for key, value in (ext or {}).items():
        if value is None or key in {"id", "userId", "cashierUid"}:
            continue
        text = str(value)
        if key in PARAM_LABELS:
            try:
                number = Decimal(text)
                if number.is_finite():
                    text = format(number.normalize(), "f")
            except InvalidOperation:
                pass
        result["cashierExt"][key] = text
    return result

class CashierPermissionService:
    """Session-bound editor. No credentials leave its private worker memory."""
    def __init__(self, client: Any) -> None:
        self.client = client
        self.origin = client.account_origin
        self._raw: dict | None = None
        self.document: PermissionDocument | None = None
        self._closed = threading.Event()
        self._writing = threading.Lock()
        self.uncertain = False
        self.cashier_id = ""
        self.user_id = ""
        self._role_user_ids: dict[str, Any] = {}
        self._mapping: dict[str, str] = {}
        self._ui_cfg: dict = {}

    def close(self) -> None:
        self._closed.set()
        self._raw = None
        self.document = None
        self._mapping.clear()
        self._role_user_ids.clear()

    def _check(self) -> None:
        self.client._raise_if_cancelled()
        if self._closed.is_set() or self.origin != self.client.account_origin:
            raise PermissionError("权限窗口已失效，请重新打开")

    def _post(self, path: str, data: dict, *, feature_check: bool = False) -> dict:
        self._check()
        try:
            response = self.client._request("POST", self.origin + path, data=data, headers={"Referer": self.origin + "/Cashier/EditCashier", "X-Requested-With": "XMLHttpRequest"})
            # Backend msg may echo a password or the entire cashierJson; never display it.
            if response.status_code != 200:
                raise PermissionError("权限请求失败，请检查网络或重新登录")
            result = json.loads(response.content.decode("utf-8-sig", "replace"))
            if not isinstance(result, dict) or (result.get("successed") is not True and not (feature_check and result.get("successed") is False)):
                raise PermissionError("后台未接受权限请求，请检查员工编辑权限或重新登录")
            self._check()
            return result
        except PermissionError:
            raise
        except Exception as exc:
            raise PermissionError("权限请求未完成，请检查网络或重新登录；不会自动重试写入") from exc

    def _read(self) -> dict:
        raw = self._post("/Cashier/FindCashierWithAuths", {"id": self.cashier_id}).get("cashier")
        if not isinstance(raw, dict) or str(raw.get("id")) != self.cashier_id or str(raw.get("userId")) != self.user_id:
            raise PermissionError("后台返回的收银员身份不匹配，已停止操作")
        if not isinstance(raw.get("password"), str) or not raw.get("password") or re.fullmatch(r"[＊*•●]+", raw["password"]):
            raise PermissionError("无法安全保留原工号密码，本软件不会提交可能覆盖密码的请求")
        return raw

    def load(self, row: dict, progress: Callable[[str], None] | None = None) -> PermissionDocument:
        self.cashier_id, self.user_id = str(row.get("_cashier_id") or ""), str(row.get("_user_id") or "")
        if not self.cashier_id.isdigit() or not self.user_id.isdigit():
            raise PermissionError("该行缺少真实工号标识，请重新获取收银员资料")
        def notify(text: str) -> None:
            if progress:
                progress(text)
        notify("正在读取工号权限表单…")
        self._check()
        response = self.client._request("POST", self.origin + "/Cashier/EditCashier", data={"userId": self.user_id, "cashierId": self.cashier_id})
        if response.status_code != 200:
            raise PermissionError("无法打开权限设置，请重新登录")
        html = response.content.decode("utf-8-sig", "replace")
        raw = self._read()
        if row.get("number") and str(raw.get("jobNumber")) != row["number"]:
            raise PermissionError("所选工号与后台返回不一致，请刷新列表")
        cfg = self._post("/Cashier/FindUICfg", {"userId": self.user_id})
        role_cfg = self._post("/Setting/FindUserConfig", {"userId": self.user_id, "typeNumber": 100002})
        locked = str((role_cfg.get("userConfig") or {}).get("configValue", "0")) == "1"
        cfg["_partner"] = self._post("/Partner/CheckHasPartnerAuth", {"userId": self.user_id}).get("hasPartnerAuth", False)
        industry = re.search(r'''(?:var\s+)?isWholesaleV3\s*=\s*(true|false)''', html)
        wholesale_v3 = bool(industry and industry.group(1) == "true")
        cfg["_chain"] = self._post(
            "/Cashier/CheckIsChainStoreSupply",
            {"userId": self.user_id, "checkReginalUser": "false" if wholesale_v3 else "true"}, feature_check=True,
        ).get("successed") is True
        vip = self._post("/Cashier/CheckHasVipServiceAuthSetting", {"userId": self.user_id})
        cfg["_hidden_categories"] = [name for name, flag in (("xianKaoJianPOS", "hasXianKaoJianAuth"), ("allocation", "hasAllocationAuth")) if not vip.get(flag)]
        ai = self._post("/Account/HasCustomProductAIQualityControl", {"userId": self.user_id}).get("hasCustomProductAIQualityControl") is True
        trees = {}
        for category, kind in (("cloud", 0), ("cdp", 1), ("supply", 2)):
            notify("正在读取" + CATEGORY_NAMES[category] + "…")
            result = self._post("/Cashier/ListCashierMenuRange", {"userId": self.user_id, "forNew": "true", "websiteType": kind})
            if not isinstance(result.get("contentView"), str) or "hasMenus" not in result:
                raise PermissionError("权限分类格式已变化，未将缺失数据当作空权限")
            trees[category] = result["contentView"] if result["hasMenus"] else ""
        trees["myShop"] = self._post("/Cashier/ListCashierMyShopCommonAuthTree", {"userId": self.user_id}).get("contentView")
        if not isinstance(trees["myShop"], str):
            raise PermissionError("我的店铺权限格式已变化")
        doc = parse_permissions(html, raw, trees, cfg, locked, ai)
        notify("正在读取功能参数及范围…")
        category_data = self._post("/Category/LoadCategoryDDLJson", {"userId": self.user_id})
        categories = category_data.get("categorys")
        if not isinstance(categories, list):
            raise PermissionError("商品分类格式已变化")
        names = {uid(it, "uid"): str(it.get("name", "未命名分类")) for it in categories}
        parents = {uid(it, "uid"): str(it.get("txtParentUid") or it.get("parentUid") or "0") for it in categories}
        def path(key: str) -> str:
            parts, seen = [], set()
            while key in names and key not in seen:
                seen.add(key); parts.insert(0, names[key]); key = parents[key]
            return " / ".join(parts)
        choices = [(key, path(key)) for key in names]
        doc.choices["CashierProductAuths"] = [("0", "无")] + choices
        doc.choices["OrderHiddenCategoryUids"] = choices.copy()
        payments = self._post("/Setting/LoadCustomPayMethodsDDLJson", {"userId": self.user_id})
        coupons = self._post("/Promotion/LoadPromotionCouponsDDLJson", {"userId": self.user_id, "filterEnabled": "true", "isPromotionRuleDrop": "true", "assignCashier": 1})
        doc.choices["AssignPaymentCodes"] = [(str(it["value"]), str(it["text"])) for it in payments.get("options", [])]
        doc.choices["AssignPromotionRules"] = [(str(it["value"]), str(it["text"])) for it in coupons.get("promotionCoupons", [])]
        roles = self._post("/Employee/LoadEmployeeRolesWithAuths", {"userId": self.user_id, "withGiftProducts": "true", "withOrderHiddenProduc": "true"}).get("employeeRoles", [])
        role_names = {uid(it, "uid"): str(it.get("name", "")) for it in roles}
        self._role_user_ids = {uid(it, "uid"): it.get("userId") for it in roles}
        linked = [str(it.get("EmployeeRoleTxtUid") or it.get("EmployeeRoleUid") or "") for it in raw.get("CashierEmployeeRoles", [])]
        doc.role = "、".join(role_names.get(key, "已关联角色") for key in linked) or "无"
        doc.choices["GiftProducts"] = []
        for item in raw.get("GiftProducts", []) or []:
            product = item.get("Product") or {}
            key = str(item.get("productUid") or uid(product, "uid"))
            doc.choices["GiftProducts"].append((key, str(product.get("name") or "已设商品") + " / " + str(product.get("barcode") or "-")))
        doc.unavailable_ranges = {key for key in ("AssignPaymentCodes", "AssignPromotionRules") if key not in raw}
        if not any("点单隐藏部分商品分类" in option.label for option in doc.options):
            doc.unavailable_ranges.add("OrderHiddenCategoryUids")
        for key in RANGE_LABELS:
            doc.ranges[key] = _range_values(raw, key)
            known = {v for v, _ in doc.choices[key]}
            for value in doc.ranges[key]:
                if value not in known:
                    doc.choices[key].append((value, "后台原有范围（当前目录未返回，保留）"))
        doc.notices = ["互斥：盲交 / 交接班显示明细；仅查看商品 / 编辑商品。全选保留已有模式，未选时默认后者。", "全选包含官网遗漏项；后台锁定项不变。父权限取消后同步取消子权限。", "只修改此工号权限和功能参数，不修改商品、会员、工号密码、基础资料或关联角色。"]
        if locked:
            doc.notices.insert(0, "后台配置仅允许使用角色权限，当前工号禁止手动编辑。")
        doc._initial = doc.snapshot()
        self._check()
        self._ui_cfg = {k: sorted(map(str, cfg.get(k, []))) for k in ("showList", "hideList")}
        self._mapping = {value: n.attrs["data-text"] for n in Fragment(html).root.walk("input") if n.attrs.get("data-text") and n.attrs.get("value") for value in n.attrs["value"].split(",")}
        self._raw, self.document = deepcopy(raw), doc
        return doc

    def build_payload(self, draft: dict) -> tuple[dict, PermissionDocument]:
        """Patch original DTO; preserve unknown/hidden grants and unchanged scopes."""
        self._check()
        if not self._raw or not self.document:
            raise PermissionError("请重新读取权限后保存")
        doc = deepcopy(self.document)
        if set(draft) != {"selected", "values", "settings", "ranges"}:
            raise PermissionError("权限草稿格式无效")
        for key, value in draft.items():
            if not isinstance(value, dict):
                raise PermissionError("权限草稿字段不匹配")
            target = getattr(doc, key)
            if key != "ranges" and set(value) != set(target):
                raise PermissionError("权限草稿字段不匹配")
            if key == "ranges":
                unknown = set(value) - set(RANGE_LABELS)
                if unknown:
                    raise PermissionError("权限范围字段不匹配")
                target.update({name: deepcopy(items) for name, items in value.items()})
            else:
                setattr(doc, key, deepcopy(value))
        doc.validate()
        payload = deepcopy(self._raw)
        client, web, common = _permission_maps(payload)
        changed_client, changed_web, changed_common = False, False, False
        for o in doc.options:
            state = bool(doc.selected[o.key])
            if state == doc._initial["selected"][o.key]:
                continue
            if o.kind == "field":
                payload["authFrontend" if o.ids[0] == "cashAuth" else "authBackend"] = state
            elif o.kind == "web":
                changed_web = True
                for value in o.ids:
                    web.add(value) if state else web.discard(value)
            elif o.kind == "myshop":
                changed_common = True
                for value in o.ids:
                    common[(o.data_type, value)] = state
                    # The server projects dataType=1 shop grants onto legacy cashierAuths.
                    if o.data_type == 1:
                        changed_client = True
                        if state:
                            client[value] = {**client.get(value, {}), "authUid": value, "enable": 1}
                        else:
                            client.pop(value, None)
            else:
                changed_client = True
                for value in o.ids:
                    present = not state if value in REVERSED else state
                    if o.explicit_enable:
                        client[value] = {**client.get(value, {}), "authUid": value, "enable": int(state)}
                    elif present:
                        client[value] = {**client.get(value, {}), "authUid": value, **({"enable": 1} if value in client and "enable" in client[value] else {})}
                    else:
                        client.pop(value, None)
        if changed_client:
            payload["cashierAuths"] = [{**it, "authUid": key} for key, it in client.items()]
        if changed_web:
            payload["cashierWebAuths"] = [{"webMenuId": value} for value in sorted(web)]
        if changed_common:
            payload["myShopCommonAuths"] = [{"authUid": value, "enable": int(state), "dataType": dt} for (dt, value), state in common.items() if dt != 2 or state]
        for p in doc.parameters:
            value = doc.values[p.key].strip()
            if value != doc._initial["values"][p.key]:
                if not isinstance(payload.get("cashierExt"), dict):
                    payload["cashierExt"] = {}
                payload["cashierExt"][p.key] = value or None
        for key, value in doc.settings.items():
            if value != doc._initial["settings"][key]:
                if value not in {"0", "1", "2"} or key != "clientLoginType" and value == "2":
                    raise PermissionError("功能开关参数无效")
                payload[key] = int(value)
        for key, values in doc.ranges.items():
            if set(values) == set(doc._initial["ranges"][key]):
                continue
            known = {k for k, _ in doc.choices[key]}
            if not set(values) <= known:
                raise PermissionError("范围中存在未从后台读取的项目")
            if key == "CashierProductAuths":
                if "0" in values and len(values) > 1:
                    raise PermissionError("商品分类“无”不能和其他分类同时选择")
                payload[key] = [{"categoryUid": value} for value in values]
            elif key == "AssignPaymentCodes":
                payload[key] = [{"code": value} for value in values]
            elif key == "AssignPromotionRules":
                payload[key] = [{"promotionRuleUserId": value.split("_", 1)[0], "promotionRuleUid": value.split("_", 1)[1]} for value in values]
            elif key == "OrderHiddenCategoryUids":
                payload[key] = values.copy()
            elif key == "GiftProducts":
                old = {str(it.get("productUid") or uid(it.get("Product", {}), "uid")): it for it in self._raw.get(key, [])}
                payload[key] = [deepcopy(old[v]) if v in old else {"productUid": v, "isGift": 1} for v in values]
        # Read API returns navigation entities; SaveCashier expects the flat form DTO.
        payload["GiftProducts"] = [{"productUid": str(it.get("productUid") or uid(it.get("Product", {}), "uid")), "isGift": it.get("isGift", (it.get("Product") or {}).get("isGift", 1))} for it in payload.get("GiftProducts", [])]
        role_items = self._raw.get("CashierEmployeeRoles", [])
        if role_items:
            payload["EmployeeRoleUids"] = [str(it.get("EmployeeRoleTxtUid") or it.get("EmployeeRoleUid")) for it in role_items]
            payload["EmployeeRoleUserIds"] = [self._role_user_ids.get(key, it.get("EmployeeRoleUserId", it.get("userId", self.user_id))) for key, it in zip(payload["EmployeeRoleUids"], role_items)]
        return payload, doc

    def wire_payload(self, payload: dict, document: PermissionDocument) -> dict:
        """Match the observed SaveCashier DTO, including required empty arrays/map."""
        result = deepcopy(payload)
        for key in ("createdDatetime", "updatedDatetime", "uid", "CashierEmployeeRoles", "MyShopCashierCustomMenus", "myShopAuths"):
            result.pop(key, None)
        result["cashierAuths"] = [{"authUid": uid(it), **({"enable": it["enable"]} if it.get("enable") is not None else {})} for it in payload.get("cashierAuths", [])]
        result["cashierWebAuths"] = [{"webMenuId": it["webMenuId"]} for it in payload.get("cashierWebAuths", [])]
        result["CashierProductAuths"] = [{"categoryUid": uid(it, "categoryUid")} for it in payload.get("CashierProductAuths", [])]
        common = _permission_maps(payload)[2]
        result["myShopCommonAuths"] = [{"authUid": value, "enable": int(state), "dataType": dt} for (dt, value), state in common.items() if dt != 2 or state]
        result.setdefault("AssignPaymentCodes", [])
        result.setdefault("AssignPromotionRules", [])
        result.setdefault("OrderHiddenCategoryUids", [])
        result["employeeRoleName"] = document.role if document.role != "无" else ""
        result["CashierAuthUidTextMapping"] = self._mapping.copy() or {value: o.label for o in document.options if o.kind in {"client", "field"} for value in o.ids}
        return result

    def save(self, draft: dict, progress: Callable[[tuple[int, str]], None] | None = None) -> str:
        """One guarded write, never retried; success requires authenticated read-back."""
        if not self._writing.acquire(blocking=False):
            raise PermissionError("此工号正在保存，请勿重复提交")
        submitted = False
        def notify(percent: int, text: str) -> None:
            self._check()
            if progress:
                progress((percent, text))
        try:
            notify(0, "正在校验修改")
            if self.uncertain:
                raise PermissionError("上次保存结果尚未核实，请关闭并重新读取权限")
            payload, edited = self.build_payload(draft)
            notify(15, "读取最新工号，检查并发修改")
            fresh = self._read()
            if _semantic(fresh) != _semantic(self._raw):
                raise PermissionError("后台工号资料已被其他操作修改，请重新读取后再保存，避免覆盖")
            notify(30, "检查角色限制与可编辑权限")
            cfg = self._post("/Setting/FindUserConfig", {"userId": self.user_id, "typeNumber": 100002})
            if str((cfg.get("userConfig") or {}).get("configValue", "0")) == "1":
                raise PermissionError("后台已改为仅角色权限，不允许手动写入")
            ui_cfg = self._post("/Cashier/FindUICfg", {"userId": self.user_id})
            if self._ui_cfg and self._ui_cfg != {k: sorted(map(str, ui_cfg.get(k, []))) for k in ("showList", "hideList")}:
                raise PermissionError("后台可编辑权限范围已变化，请重新读取后保存")
            self._check()
            wire = self.wire_payload(payload, edited)
            notify(50, "正在提交权限更新")
            submitted = True
            self._post("/Cashier/SaveCashier", {"cashierJson": json.dumps(wire, ensure_ascii=False, separators=(",", ":"))})
            notify(75, "后台已返回，正在重新读取权限")
            readback = self._read()
            notify(90, "核对权限及受保护资料")
            if permission_states(edited.options, readback) != edited.selected:
                raise PermissionError("后台权限勾选状态与提交不一致，请重新读取核对")
            if _semantic(payload) != _semantic(readback):
                raise PermissionError("后台已接受保存，但回读存在差异，请重新读取核对，不要重复提交")
            self._raw = deepcopy(readback)
            edited._initial = edited.snapshot()
            self.document = edited
            notify(100, "写入成功，回读核对一致")
            return "后台返回成功，权限写入成功，已重新读取并核对；工号基础资料保持不变"
        except Exception as exc:
            if submitted:
                self.uncertain = True
                raise PermissionError("保存可能已到达后台，当前结果未能完成核对；请重新读取，不要重复提交") from exc
            if isinstance(exc, PermissionError):
                raise
            raise PermissionError("权限保存未执行，请重新读取后重试") from exc
        finally:
            self._writing.release()
