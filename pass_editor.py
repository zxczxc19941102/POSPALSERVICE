"""Native pass-card editing using the official FindPassProduct/SavePassProduct contract."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import re
import threading
from urllib.parse import urlsplit
from typing import Any, Callable

from marketing import MarketingPageUnavailable
from marketing_actions import MarketingAction, prepare_action
from marketing_query import MarketingQuery, MarketingReader
from mobile_verification import checked_origin
from marketing import MarketingControls

DETAIL_PATH = "/PassProduct/FindPassProduct"
SAVE_PATH = "/PassProduct/SavePassProduct"
STORES_PATH = "/Account/LoadSubStoresByUserIdDDLJson"
EDITABLE = frozenset({"timeLimitType", "durationInDays", "durationActivateMode", "limitBeginDateTime",
    "limitEndDateTime", "durationInMinutes", "usageLimitType", "usageLimitTimes", "showInEshop",
    "showInRShop", "selfrefundable", "usageLimitInCreated", "passProductPromotion", "instructions",
    "commissionType", "commissionValue", "assignUserIds"})


class PassEditError(MarketingPageUnavailable):
    """Safe user-facing message with no server response or credential contents."""


class PassSaveUncertain(PassEditError):
    """A write may have occurred; explicit re-read is required before another save."""


def _flag(html: str, name: str) -> bool:
    return bool(re.search(r"\bvar\s+" + re.escape(name) + r"\s*=\s*['\"]True['\"]", html, re.I))


def _integer(value: Any, low: int, high: int, label: str) -> int:
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value)):
        raise PassEditError("请填写有效的" + label)
    number = int(value)
    if not low <= number <= high:
        raise PassEditError(label + "超出允许范围")
    return number


def _store_options(stores: list) -> list[tuple[str, str]]:
    result = []
    for store in stores:
        if not isinstance(store, dict):
            raise PassEditError("后台门店数据格式发生变化")
        value = str(store.get("value", ""))
        if value.isdecimal():
            result.append((str(store.get("text") or value), value))
        result.extend(_store_options(store.get("subUsers", [])))
    return result


@dataclass
class PassDraft:
    """Account-bound snapshot; never mutate it while collecting UI edits."""

    origin: str
    store: str
    action: MarketingAction
    query: MarketingQuery
    detail: dict
    stores: list[tuple[str, str]]
    legacy_commission: bool
    promotion_enabled: bool
    duration_minutes: bool
    beauty: bool

    def payload(self) -> dict:
        d = self.detail
        kind = int(d.get("timeLimitType", 0))
        commission = int(d.get("commissionType") or 0)
        pp = {key: deepcopy(d[key]) for key in ("id", "createUserId", "description", "price")}
        pp.update(passProductType=d.get("passProductType", 0),
                  assignUserIds=deepcopy(d["assignUserIds"] or [int(value) for _, value in self.stores]),
                  timeLimitable=0 if d.get("timeLimitable") == 0 else 1,
                  times="" if d.get("timeLimitable") == 0 else d["times"],
                  timeLimitType=kind, commissionType=commission,
                  showInEshop=0 if d.get("showInEshop") == 0 else 1,
                  showInRShop=0 if d.get("showInRShop") == 0 else 1,
                  usageLimitType=d.get("usageLimitType", 0), usageLimitTimes=d.get("usageLimitTimes", ""),
                  selfrefundable=d.get("selfrefundable") or 0,
                  passProductPromotion={"enable": 1} if (d.get("passProductPromotion") or {}).get("enable") == 1 else None,
                  usageLimitInCreated=d.get("usageLimitInCreated") or 0,
                  instructions=d.get("instructions") or "", imgUrl=d.get("imgUrl") or "")
        if pp["passProductType"] == 1:
            pp.update({key: d[key] for key in ("promotionRuleUserId", "promotionRuleUid")})
        elif d.get("productTxtUid") is not None:
            pp["productUid"] = str(d["productTxtUid"])
        # Official existing-card editor omits productUid when productTxtUid is undefined.
        if kind == 1:
            pp.update(durationInDays=d.get("durationInDays", ""), durationActivateMode=d.get("durationActivateMode", 0))
        elif kind == 2:
            pp.update(limitBeginDateTime=str(d.get("limitBeginDateTime", ""))[:10],
                      limitEndDateTime=str(d.get("limitEndDateTime", ""))[:10] + " 23:59:59")
        elif kind == 3:
            pp["durationInMinutes"] = d.get("durationInMinutes", "")
        if commission not in (0, 3):
            pp["commissionValue"] = d.get("commissionValue", "")
        if self.beauty:
            if "passproductCategoryName" not in d and d.get("categoryUid", 0):
                raise PassEditError("后台未返回美业次卡分类名称，暂不能安全保存此记录")
            pp["passproductCategoryName"] = d.get("passproductCategoryName") or ""
        return pp


def build_payload(draft: PassDraft, changes: dict) -> dict:
    """Whitelist writable controls and keep identity/locked business fields immutable."""
    if set(changes) - EDITABLE:
        raise PassEditError("包含后台不允许修改的字段")
    pp = draft.payload()
    pp.update(deepcopy(changes))
    for key, limit in (("timeLimitType", 3 if draft.duration_minutes else 2), ("usageLimitType", 3),
                       ("durationActivateMode", 1), ("commissionType", 4)):
        if key in pp:
            pp[key] = _integer(pp[key], 0, limit, key)
    if not draft.legacy_commission and any(pp.get(k) != draft.payload().get(k) for k in ("commissionType", "commissionValue")):
        raise PassEditError("当前账号使用新版提成规则，不能在次卡内修改提成")
    if not draft.promotion_enabled and pp["passProductPromotion"] != draft.payload()["passProductPromotion"]:
        raise PassEditError("当前账号未开通次卡促销设置")
    if pp["passProductPromotion"] not in (None, {"enable": 1}):
        raise PassEditError("无效的促销设置")
    for key in ("showInEshop", "showInRShop", "selfrefundable", "usageLimitInCreated"):
        pp[key] = _integer(pp[key], 0, 1, key)
    kind = pp["timeLimitType"]
    if kind == 1:
        pp["durationInDays"] = _integer(pp.get("durationInDays", ""), 1, 3600, "使用天数（1–3600）")
    elif kind == 2:
        try:
            begin = datetime.strptime(str(pp.get("limitBeginDateTime", ""))[:10], "%Y-%m-%d")
            end = datetime.strptime(str(pp.get("limitEndDateTime", ""))[:10], "%Y-%m-%d")
            if begin > end:
                raise ValueError
        except ValueError:
            raise PassEditError("请填写有效的起止日期 YYYY-MM-DD，开始日期不能晚于结束日期") from None
        pp.update(limitBeginDateTime=begin.strftime("%Y-%m-%d"), limitEndDateTime=end.strftime("%Y-%m-%d") + " 23:59:59")
    elif kind == 3:
        pp["durationInMinutes"] = _integer(pp.get("durationInMinutes", ""), 1, 2147483647, "使用时长（分钟）")
    if pp["usageLimitType"]:
        pp["usageLimitTimes"] = _integer(pp.get("usageLimitTimes", ""), 1, 2147483647, "限制次数")
    else:
        pp["usageLimitTimes"] = ""
    allowed = {value for _, value in draft.stores} | {str(v) for v in draft.detail["assignUserIds"]}
    if not isinstance(pp["assignUserIds"], list) or any(str(v) not in allowed for v in pp["assignUserIds"]):
        raise PassEditError("适用门店超出当前账号授权范围")
    if draft.stores and not pp["assignUserIds"]:
        raise PassEditError("请至少选择一个适用门店")
    if not isinstance(pp["instructions"], str) or len(pp["instructions"]) > 200:
        raise PassEditError("使用说明长度超出限制")
    pp["instructions"] = pp["instructions"].strip()
    if pp["commissionType"] not in (0, 3):
        try:
            amount = Decimal(str(pp.get("commissionValue", "")))
            if not amount.is_finite() or amount <= 0 or (pp["commissionType"] == 2 and amount > 100):
                raise InvalidOperation
        except InvalidOperation:
            raise PassEditError("请填写有效的提成参数") from None
    else:
        pp.pop("commissionValue", None)
    for key, needed in (("durationInDays", kind == 1), ("durationActivateMode", kind == 1),
                        ("limitBeginDateTime", kind == 2), ("limitEndDateTime", kind == 2),
                        ("durationInMinutes", kind == 3)):
        if not needed:
            pp.pop(key, None)
    if not kind or not (pp["showInEshop"] or pp["showInRShop"]):
        pp["selfrefundable"] = 0
    return pp


class PassEditorService:
    """All methods with HTTP calls must execute on the existing async worker."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.origin = checked_origin(client.account_origin)
        self.cancelled = threading.Event()
        self.uncertain = False
        self.accepted = False

    def cancel(self) -> None:
        self.cancelled.set()

    def check(self) -> None:
        if self.cancelled.is_set() or checked_origin(self.client.account_origin) != self.origin:
            raise PassEditError("编辑任务已停止或登录账号已变化")
        self.client._raise_if_cancelled()

    def _post(self, path: str, data: dict) -> dict:
        self.check()
        if path not in {DETAIL_PATH, SAVE_PATH, STORES_PATH, "/PassProduct/CheckDelete", "/PassProduct/Delete"}:
            raise PassEditError("不允许的次卡接口")
        response = self.client._request("POST", self.origin + path,
            headers={"Referer": self.origin + "/PassProduct/Manage", "X-Requested-With": "XMLHttpRequest"}, data=data)
        self.check()
        target = urlsplit(str(response.url))
        if (response.status_code != 200 or target.scheme + "://" + target.netloc != self.origin
                or "/account/signin" in target.path.casefold()):
            raise PassEditError("登录失效或后台请求失败，请重新登录")
        try:
            result = json.loads(response.content.decode("utf-8-sig"))
        except (ValueError, UnicodeError):
            raise PassEditError("后台返回内容无法识别，请重新读取") from None
        if not isinstance(result, dict) or result.get("successed") is not True:
            message = result.get('msg') or result.get('MSG') if isinstance(result, dict) else None
            raise PassEditError(str(message or "后台未接受请求，请检查门店权限及字段要求后重新读取"))
        return result

    def _detail(self, action: MarketingAction, store: str) -> dict:
        data = self._post(DETAIL_PATH, {"passProductId": dict(action.identity)["data"], "userId": store}).get("passProduct")
        if not isinstance(data, dict) or str(data.get("id")) != dict(action.identity)["data"]:
            raise PassEditError("后台返回了不匹配的次卡记录，请重新查询")
        required = {"id", "description", "price", "times", "createUserId", "assignUserIds"}
        if not required <= data.keys() or not isinstance(data["assignUserIds"], list):
            raise PassEditError("次卡详情字段不完整，未开放保存")
        return data

    def load(self, query: MarketingQuery, action: MarketingAction) -> PassDraft:
        self.check()
        if action.control != "btnEditPassProduct" or not dict(action.identity).get("data", "").isdecimal():
            raise PassEditError("此入口不是普通次卡编辑")
        reader = MarketingReader(self.client)
        operation = prepare_action(reader, "pass", query, 1, 50, action)
        store = operation["store"]
        detail = self._detail(action, store)
        stores = self._post(STORES_PATH, {"userId": store}).get("stores")
        if not isinstance(stores, list):
            raise PassEditError("后台未返回适用门店，不能安全编辑")
        html = reader.context_html["pass"]
        controls = MarketingControls(html).values
        try:
            users = json.loads(controls.get("userList", "[]"))
            beauty = any(str(u.get("id")) == store and str(u.get("industryNum")) == "108" for u in users)
        except (ValueError, AttributeError, TypeError):
            raise PassEditError("后台行业资料无法确认") from None
        return PassDraft(self.origin, store, action, query, detail, _store_options(stores),
            not _flag(html, "isOpenNewCommissionRule"), _flag(html, "isOpenPassProductPromotion"),
            _flag(html, "hasDurationInMinutes"), beauty)

    def check_delete(self, draft: PassDraft, progress: Callable[[str], None]) -> str:
        if self.uncertain or self.accepted or draft.origin != self.origin:
            raise PassEditError('当前次卡编辑状态已失效，请重新读取')
        progress('20% · 正在核对后台次卡及删除限制')
        current = self.load(draft.query, draft.action)
        if current.detail != draft.detail or current.store != draft.store:
            raise PassEditError('后台次卡已变化，请重新读取后再删除')
        result = self._post('/PassProduct/CheckDelete',
            {'passProductId': dict(draft.action.identity)['data']})
        return str(result.get('msg') or result.get('MSG') or '确认删除该次卡吗？此操作不可撤销。')

    def delete(self, draft: PassDraft, progress: Callable[[str], None]) -> str:
        if self.uncertain or self.accepted:
            raise PassSaveUncertain('上次写入已提交或结果不确定，请重新查询核对')
        warning = self.check_delete(draft, progress)
        progress('65% · 正在提交删除')
        self.uncertain = True
        result = self._post('/PassProduct/Delete',
            {'passProductId': dict(draft.action.identity)['data']})
        self.accepted = True
        progress('100% · 后台已确认删除')
        return str(result.get('msg') or warning)

    def save(self, draft: PassDraft, changes: dict, progress: Callable[[str], None]) -> str:
        self.check()
        if self.uncertain or self.accepted:
            raise PassSaveUncertain("上次写入已提交或结果不确定，请关闭窗口重新查询核对，不要重复提交")
        if draft.origin != self.origin:
            raise PassEditError("账号已变化，请重新打开编辑窗口")
        wanted = build_payload(draft, changes)
        baseline = build_payload(draft, {})
        if wanted == baseline:
            return "no_change"
        progress("20% · 正在重新核对记录及权限")
        current = self.load(draft.query, draft.action)
        if (current.detail != draft.detail or current.stores != draft.stores
                or (current.legacy_commission, current.promotion_enabled, current.duration_minutes, current.beauty)
                != (draft.legacy_commission, draft.promotion_enabled, draft.duration_minutes, draft.beauty)
                or build_payload(current, changes) != wanted):
            raise PassEditError("后台记录或编辑权限已变化，请关闭窗口重新读取后修改")
        self.check()
        progress("50% · 正在写入后台，请勿重复提交")
        # Once dispatched, transport errors cannot prove whether the server committed.
        self.uncertain = True
        try:
            self._post(SAVE_PATH, {"passProductJson": json.dumps(wanted, ensure_ascii=False, allow_nan=False)})
            self.accepted = True
            progress("80% · 后台已接受，正在重新读取核对")
            actual = self._detail(draft.action, draft.store)
            verified = build_payload(PassDraft(draft.origin, draft.store, draft.action, draft.query,
                actual, current.stores, current.legacy_commission, current.promotion_enabled,
                current.duration_minutes, current.beauty), {})
            if any(verified.get(key) != wanted.get(key) for key in changes):
                raise PassSaveUncertain("后台已接受保存，但重新读取与修改值不一致，请重新查询核对，不要重复提交")
        except PassSaveUncertain:
            raise
        except Exception:
            raise PassSaveUncertain("写入结果未能完整核实，请关闭窗口重新查询核对，不要重复提交") from None
        self.uncertain = False
        progress("100% · 保存成功，后台数据已核对")
        return "saved"
