"""Mini-app release status using the existing authenticated request path.

Configuration detail and status endpoints are read-only. The official list-page
"submit" action opens an information dialog and does not submit an audit request.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser
import re
from typing import Callable
from urllib.parse import quote, urljoin, urlsplit


class MiniAppReadError(Exception):
    """A safe, non-sensitive message suitable for the desktop status label."""


class PageMetadata(HTMLParser):
    """Collect only input metadata and script URLs, never arbitrary page text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inputs: dict[str, str] = {}
        self.scripts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "input" and values.get("id") in {"hf_userId", "hf_domain", "hf_oem"}:
            self.inputs[str(values["id"])] = values.get("value") or ""
        elif tag == "script" and values.get("src"):
            self.scripts.append(str(values["src"]))


def display(value: object) -> str:
    """Preserve strings and zero; missing values become a dash."""
    return "-" if value is None or value == "" else str(value)


def record(value: object) -> dict:
    """Treat missing/null/malformed optional nested records as empty."""
    return value if isinstance(value, dict) else {}


def stamp(value: object) -> datetime | None:
    """Dates are used only for ordering the server's release records."""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


def after(left: object, right: object) -> bool:
    """Match the frontend's valid-date comparison without inventing timestamps."""
    a, b = stamp(left), stamp(right)
    return a is not None and b is not None and a > b


def release_row(source: dict) -> dict[str, str]:
    """Match the real release page's formatStatus/actionTxt/column mapping."""
    audit = record(source.get("latestAuditStatus"))
    uploaded = record(source.get("lastUpLoadRecord"))
    submitted = record(source.get("lastSubmitRecord"))
    published = record(source.get("lastPublishRecord"))
    state = audit.get("status")
    if state == 1 and audit.get("reason") == "未授权":
        status = "未授权"
    elif uploaded.get("createdDatetime") and (
            not submitted.get("createdDatetime") or after(uploaded.get("createdDatetime"), submitted.get("createdDatetime"))):
        status = "待提交"
    elif state == 0 and after(published.get("createdDatetime"), submitted.get("createdDatetime")):
        status = "发布成功"
    elif audit.get("auditid") == 0:
        status = "-"
    else:
        names = {0: "审核通过", 1: "审核失败", 2: "审核中", 3: "已撤回", 4: "审核延后"}
        status = names.get(state, display(state))
    secondary = ""
    if status == "待提交" and submitted.get("createdDatetime") and (
            not published.get("createdDatetime") or after(submitted.get("createdDatetime"), published.get("createdDatetime"))):
        secondary = {0: "审核通过", 2: "审核中"}.get(state, "")
    # The actual action belongs to the primary status, not to the secondary hint.
    action = {"待提交": "提交审核", "审核通过": "发布版本"}.get(status, "")
    submit_version = display(submitted.get("miniAppTemplateVersion")) if status in {
        "\u5ba1\u6838\u901a\u8fc7", "\u5ba1\u6838\u5931\u8d25", "\u5ba1\u6838\u4e2d", "\u5df2\u64a4\u56de"} else "-"
    audit_tooltip = ""
    # Expose details for both actionable audit states; the in-progress withdrawal
    # guidance was copied from the supplied backend screenshot, not inferred as a failure reason.
    if ((state == 1 and status == "\u5ba1\u6838\u5931\u8d25")
            or (state == 2 and (status == "\u5ba1\u6838\u4e2d" or secondary == "\u5ba1\u6838\u4e2d"))):
        audit_names = {0: "\u5ba1\u6838\u901a\u8fc7", 1: "\u5ba1\u6838\u5931\u8d25", 2: "\u5ba1\u6838\u4e2d",
                       3: "\u5df2\u64a4\u56de", 4: "\u5ba1\u6838\u5ef6\u540e"}
        audit_status = audit_names.get(state, display(state))
        audit_tooltip = (
            f"\u63d0\u4ea4\u7248\u672c\uff1a{display(submitted.get('miniAppTemplateVersion'))}\n"
            f"\u63d0\u5ba1\u65f6\u95f4\uff1a{display(submitted.get('createdDatetime'))}\n"
            f"\u5ba1\u6838ID\uff1a{display(audit.get('auditid'))}\n"
            f"\u5ba1\u6838\u72b6\u6001\uff1a{audit_status}\n"
            + (f"\u62d2\u7edd\u539f\u56e0\uff1a{display(audit.get('reason'))}"
               if state == 1 else
               "\u64a4\u56de\u5ba1\u6838\u8bf4\u660e\uff1a\u7a0b\u5e8f\u5ba1\u6838\u64a4\u56de\uff0c\u5355\u4e2a\u8d26\u53f7\u6bcf\u5929\u5ba1\u6838\u64a4\u56de\u6b21\u6570\u6700\u591a\u4e0d\u8d85\u8fc75\u6b21\uff0c\u4e00\u4e2a\u6708\u4e0d\u8d85\u8fc710\u6b21")
        )
    return {
        "config_id": display(source.get("id")),
        "operations": " / ".join(x for x in ("配置", "预览版本", action) if x),
        "action": action,
        "status": status + (" / " + secondary if secondary else ""),
        "audit_tooltip": audit_tooltip,
        "submit_version": submit_version,
        "name": display(record(source.get("openAuth")).get("wxNickName")),
        "online_version": display(published.get("miniAppTemplateVersion")),
        "published_at": display(published.get("createdDatetime")),
        "app_id": display(source.get("miniAppId")),
        "app_type": display(source.get("appType")),
        # The detail route is account-scoped; retain only non-sensitive route values.
        # The official list routes detail with query.storeToken = row.userId.
        "store_token": display(source.get("userId") or source.get("storeToken")
                                or source.get("StoreToken") or source.get("store_token")),
    }


@dataclass(repr=False)
class PaymentConfig:
    """Keep secrets memory-only and out of object representations."""

    config_id: str
    app_id: str
    app_type: str
    editable: bool
    app_secret: str = field(default="", repr=False)

    def __repr__(self) -> str:
        return f"PaymentConfig(config_id={self.config_id!r}, editable={self.editable!r}, app_secret=<redacted>)"


@dataclass
class FrontendContract:
    """Public frontend metadata only; safe to cache within one client generation."""

    version: str
    editable: bool
    release_endpoint: str = ""
    detail_endpoint: str = ""


@dataclass(repr=False)
class MiniAppSnapshot:
    """Account-bound ephemeral data, intentionally not serializable by the app."""

    origin: str
    payments: list[PaymentConfig] = field(default_factory=list, repr=False)
    releases: list[dict[str, str]] = field(default_factory=list)
    release_endpoint: str = ""
    editable: bool = False

    def __repr__(self) -> str:
        return f"MiniAppSnapshot(payments={len(self.payments)}, releases={len(self.releases)})"


class MiniAppReader:
    """Reuse the caller's Session, request timeouts and cooperative cancellation."""

    def __init__(self, request: Callable, check_cancelled: Callable[[], None]) -> None:
        self.request = request
        self.check_cancelled = check_cancelled
        self.contracts: dict[str, FrontendContract] = {}
        self.release_context: tuple[str, str] | None = None
        self.store_token: str = ""
        self.detail_endpoint: str = ""
        self.release_detail_keys: set[tuple[str, str]] = set()

    def _text(self, url: str, **kwargs: object) -> str:
        response = self.request("GET", url, **kwargs)
        self.check_cancelled()
        if response.status_code != 200:
            raise MiniAppReadError("小程序页面读取失败，请确认登录状态和权限")
        return response.content.decode("utf-8-sig")

    @staticmethod
    def _json(response: object) -> dict:
        if response.status_code != 200:
            raise MiniAppReadError("小程序配置接口请求失败，请检查登录和权限")
        try:
            data = response.json()
        except (ValueError, TypeError):
            raise MiniAppReadError("小程序登录已失效或返回非配置数据，请重新登录") from None
        if not isinstance(data, dict) or not any(data.get(k) is True for k in ("successed", "success", "Success")):
            # Do not echo arbitrary server text; it can include credentials or URLs.
            raise MiniAppReadError("小程序配置读取未成功，请确认账号权限或重新登录")
        return data

    @staticmethod
    def _origin(domain: object) -> str:
        value = str(domain or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise MiniAppReadError("未能识别该账号的装修域名，请检查小程序开通状态")
        return "https://" + value + ".pospal.cn"

    def _asset(self, url: str) -> str:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "staticcdn.pospal.cn" or not parsed.path.startswith("/customize/"):
            raise MiniAppReadError("装修页面的前端资源地址无法验证，未读取敏感配置")
        return self._text(url)

    def _contract(self, origin: str, html: str) -> FrontendContract:
        """Detect the actual Pay edit renderer before extracting miniSecret.

        Webpack chunk numbers and version are discovered from the served entry
        and route definitions; no account-specific host or chunk ID is hardcoded.
        """
        page = PageMetadata()
        page.feed(html)
        candidates = [urljoin(origin + "/wkbv2", src) for src in page.scripts if re.search(r"/customize/[^/]+/static/js/app\.js(?:\?|$)", src)]
        if not candidates:
            raise MiniAppReadError("装修页面版本无法识别，未读取敏感配置")
        asset_url = candidates[0]
        if asset_url in self.contracts:
            return self.contracts[asset_url]
        entry = self._asset(asset_url)
        base = asset_url.rsplit("/", 1)[0] + "/"
        match = re.search(r"Promise\.all\(\[([^\]]+)\]\)\.then\(\w+\.bind\(\w+,\d+\)\)", entry)
        if not match:
            raise MiniAppReadError("装修前端结构已变化，无法确认支付编辑入口")
        chunks = re.findall(r"\.e\((\d+)\)", match[1])
        # The entry module is normally last; cap fallback inspection to three
        # public non-library chunks instead of crawling the whole application.
        routes = ""
        for chunk in list(reversed(chunks))[:3]:
            candidate = self._asset(base + chunk + ".js")
            if re.search(r'path:"pay",component:', candidate):
                routes = candidate
                break
        pay_match = re.search(r'path:"pay",component:function\(\)\{(.{0,600}?)name:"Pay"', routes)
        if not pay_match:
            raise MiniAppReadError("页面未找到支付配置入口，请确认账号权限")
        pay_chunks = re.findall(r"\.e\((\d+)\)", pay_match[1])
        if not pay_chunks:
            raise MiniAppReadError("无法验证支付配置编辑入口")
        pay_script = self._asset(base + pay_chunks[-1] + ".js")
        editable = all(part in pay_script for part in ('_v("编辑")', "handleOpenDialog", "dialogForm.miniSecret"))
        if "/wkb/MiniAppConfigV2/GetConfigs" not in pay_script:
            raise MiniAppReadError("支付配置接口已变化，请先更新接口适配")
        endpoint = ""
        detail_endpoint = ""
        release_match = re.search(r'name:"MiniAppReleaseIndex",component:function\(\)\{.{0,180}?\.e\((\d+)\)', routes)
        if release_match:
            release_script = self._asset(base + release_match[1] + ".js")
            observed = "/wkb/Publish/ReleaseMiniApp"
            if observed in release_script and "autoAddWxTemplate" in release_script and 'appid:e.miniAppId' in release_script:
                endpoint = observed
            if ("/wkb/Publish/Detail" in release_script
                    and "storeToken:t.userId" in release_script):
                detail_endpoint = "/wkb/Publish/Detail"
        version = re.search(r"/customize/([^/]+)/", asset_url)[1]
        result = FrontendContract(version=version, editable=editable, release_endpoint=endpoint,
                                  detail_endpoint=detail_endpoint)
        self.contracts[asset_url] = result
        return result

    def load(self, account_origin: str, progress: Callable[[str], None] | None = None) -> MiniAppSnapshot:
        """Read all configs; GetConfigs is an unpaginated array in the real SPA."""
        def report(message: str) -> None:
            self.check_cancelled()
            if progress:
                progress(message)

        report("正在识别账号的小程序装修地址…")
        page_url = account_origin + "/Eshop/Wxminiapp"
        page = PageMetadata()
        page.feed(self._text(page_url))
        if not page.inputs.get("hf_userId"):
            raise MiniAppReadError("未找到小程序装修入口，请确认登录状态及小程序权限")
        data = self._json(self.request("POST", account_origin + "/EShop/LoadDecorationToken",
                                      data={"userId": page.inputs["hf_userId"]},
                                      headers={"Referer": page_url}))
        origin = self._origin(data.get("domain") or page.inputs.get("hf_domain"))
        token = data.get("token")
        self.store_token = str(data.get("storeToken") or data.get("store_token") or "").strip()
        if not isinstance(token, str) or not token:
            raise MiniAppReadError("小程序装修授权未成功，请重新登录")
        report("正在复用登录状态并检测支付配置编辑入口…")
        # Follow SSO redirects only within the discovered storefront origin.
        response = self.request("GET", origin + "/wkb/account/sso/" + quote(token, safe=""),
                                params={"oem": page.inputs.get("hf_oem", ""), "v": "v2"},
                                headers={"Referer": page_url}, allow_redirects=False)
        for _ in range(5):
            self.check_cancelled()
            if response.status_code not in (301, 302, 303, 307, 308):
                break
            target = urljoin(origin + "/", response.headers.get("Location", ""))
            if urlsplit(target).scheme != "https" or urlsplit(target).netloc != urlsplit(origin).netloc:
                raise MiniAppReadError("装修登录跳转地址不匹配，已停止读取")
            response = self.request("GET", target, allow_redirects=False)
        if response.status_code != 200:
            raise MiniAppReadError("装修登录未完成，请重新登录")
        landing = self._text(origin + "/wkbv2")
        contract = self._contract(origin, landing)
        self.release_context = (origin, contract.version)
        self.detail_endpoint = contract.detail_endpoint
        report("正在获取支付配置和发布配置…")
        configs = self._json(self.request("POST", origin + "/wkb/MiniAppConfigV2/GetConfigs",
                                         headers={"Referer": origin + "/wkbv2", "WKBVERSION": contract.version}))
        rows = configs.get("result")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise MiniAppReadError("小程序配置返回格式已变化，未展示不完整数据")
        self.check_cancelled()
        self.release_detail_keys = {(str(row.get("miniAppId") or ""),
                                     str(row.get("userId") or row.get("storeToken") or ""))
                                    for row in rows}
        payments = [PaymentConfig(config_id=display(row.get("id")), app_id=display(row.get("miniAppId")),
                                  app_type=display(row.get("appType")), editable=contract.editable,
                                  app_secret=str(row.get("miniSecret") or "") if contract.editable else "") for row in rows]
        return MiniAppSnapshot(origin=origin, payments=payments,
                               releases=[release_row(row) for row in rows],
                               release_endpoint=contract.release_endpoint, editable=contract.editable)


    def release_detail(self, app_id: str, store_token: str) -> dict[str, str]:
        """Read the official release detail fields for one listed app.

        The official frontend passes row.userId as its storeToken route query;
        both values must match the account-bound list response before requesting.
        """
        self.check_cancelled()
        if self.release_context is None:
            raise MiniAppReadError("\u8bf7\u5148\u8bfb\u53d6\u5c0f\u7a0b\u5e8f\u53d1\u5e03\u914d\u7f6e")
        origin, version = self.release_context
        if not app_id or not store_token or self.detail_endpoint != "/wkb/Publish/Detail":
            raise MiniAppReadError("\u8be5\u8d26\u53f7\u7684\u53d1\u5e03\u914d\u7f6e\u660e\u7ec6\u63a5\u53e3\u5c1a\u672a\u6838\u9a8c")
        if (app_id, store_token) not in self.release_detail_keys:
            raise MiniAppReadError("\u53d1\u5e03\u914d\u7f6e\u5df2\u53d8\u5316\uff0c\u8bf7\u5148\u5237\u65b0\u5217\u8868\u540e\u91cd\u8bd5")
        payload = self._json(self.request(
            "POST", origin + self.detail_endpoint,
            data={"appid": app_id, "storeToken": store_token},
            headers={"Referer": origin + "/wkbv2", "WKBVERSION": version}))
        result = payload.get("result")
        if not isinstance(result, dict):
            raise MiniAppReadError("\u53d1\u5e03\u914d\u7f6e\u660e\u7ec6\u8fd4\u56de\u683c\u5f0f\u5df2\u53d8\u5316")
        auth = result.get("openAuth")
        interfaces = record(result.get("authorizerInterfaces"))
        interface_list = interfaces.get("interface_list")
        status_names = {1: "\u5f85\u5f00\u901a", 2: "\u65e0\u6743\u9650", 3: "\u7533\u8bf7\u4e2d",
                        4: "\u7533\u8bf7\u5931\u8d25", 5: "\u5df2\u5f00\u901a"}
        interface_lines: list[str] = []
        if isinstance(interface_list, list):
            for item in interface_list:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("api_desc") or item.get("name") or item.get("title") or "").strip()
                if not name:
                    continue
                status_value = item.get("status")
                status_text = status_names.get(status_value, display(status_value))
                reason = str(item.get("fail_reason") or "").strip()
                line = f"{name}\uff1a{status_text}"
                if reason:
                    line += f"\uff08{reason}\uff09"
                interface_lines.append(line)
        return {
            "authorization": "\u5df2\u6388\u6743" if auth else "\u672a\u6388\u6743" if auth is False else display(auth),
            "privacy": display(result.get("privacySettingState")),
            "interfaces": "\n".join(interface_lines) if interface_lines else "-",
        }

    def refresh_releases(self) -> list[dict[str, str]]:
        """Refresh only verified release rows through the observed read-only API."""
        self.check_cancelled()
        if self.release_context is None:
            raise MiniAppReadError("\u8bf7\u5148\u8bfb\u53d6\u5c0f\u7a0b\u5e8f\u914d\u7f6e")
        origin, version = self.release_context
        data = self._json(self.request(
            "POST", origin + "/wkb/MiniAppConfigV2/GetConfigs",
            headers={"Referer": origin + "/wkbv2", "WKBVERSION": version}))
        rows = data.get("result")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise MiniAppReadError("\u5c0f\u7a0b\u5e8f\u914d\u7f6e\u8fd4\u56de\u683c\u5f0f\u5df2\u53d8\u5316\uff0c\u672a\u5c55\u793a\u4e0d\u5b8c\u6574\u6570\u636e")
        self.check_cancelled()
        self.release_detail_keys = {(str(row.get("miniAppId") or ""),
                                     str(row.get("userId") or row.get("storeToken") or ""))
                                    for row in rows}
        return [release_row(row) for row in rows]
