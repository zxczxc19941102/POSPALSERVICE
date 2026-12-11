"""Explicit, user-confirmed writes using the observed Settings/Info contracts."""
from __future__ import annotations

import json
import math
import hashlib
import time
import re
from typing import Any
from management import ControlValues


class ProfileWriter:
    """No automatic retries: a timed-out write may already have reached the server."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def _post(self, path: str, data: dict) -> dict:
        response = self.client._request("POST", self.client.account_origin + path, data=data,
                                        headers={"Referer": self.client.INFO_URL, "X-Requested-With": "XMLHttpRequest"})
        try:
            return self.client._catalog_json(response, "基本资料")
        except Exception as exc:
            # A server error may echo passwords, OTPs or contact data. Never forward it.
            raise ValueError("后台未接受操作或响应不完整，请核对权限、密码和验证码；若已保存请刷新确认，避免重复提交") from exc

    @staticmethod
    def _check_page(response: Any) -> None:
        text = response.content.decode("utf-8", "replace").lower()
        if response.status_code != 200 or "website.account.login.js" in text or "account/signin" in str(response.url).lower():
            raise ValueError("登录已失效，请重新登录")

    def save(self, field: str, value: str, **verification: str) -> dict:
        value = value.strip()
        if field in {"store_name", "contact_phone"}:
            if not value or len(value) > (100 if field == "store_name" else 40):
                raise ValueError("请输入有效内容，店名不超过100字，联系电话不超过40字")
            result = self._post("/Setting/UpdateStoreInfo", {"attribute": {"store_name": "company", "contact_phone": "tel"}[field], "value": value})
        elif field in {"bound_mobile", "bound_email"}:
            if field == "bound_mobile" and not re.fullmatch(r"1[3-9]\d{9}", value):
                raise ValueError("请输入正确的11位手机号码")
            if field == "bound_email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
                raise ValueError("请输入正确的邮箱")
            password = verification.get("password", "")
            old_code = verification.get("old_code", "").strip()
            new_code = verification.get("new_code", "").strip()
            method = verification.get("method", "email")
            if field == "bound_mobile" and method != "mobileNO":
                raise ValueError("修改手机必须通过原手机验证流程")
            if method not in {"email", "mobileNO"}:
                raise ValueError("请选择原绑定验证方式")
            if not password or not new_code:
                raise ValueError("请填写账号密码及新手机/邮箱验证码")
            marker = self._auth_marker(method, password, old_code)
            verified = getattr(self.client, "_profile_verified", None)
            if not verified or verified[0] != marker or time.monotonic() >= verified[1]:
                self.authorize(method, password, old_code)
            self.client._profile_verified = None
            payload = {"password": password, "verifyCode": new_code, "wxCode": "", "oldVerifyCode": old_code}
            if field == "bound_email":
                payload.update(email=value, oldEditType=method)
                result = self._post("/Setting/UpdateEmailWithVerifyCode", payload)
            else:
                payload["tel"] = value
                result = self._post("/Setting/UpdateMobileNOWithVerifyCode", payload)
        elif field == "contact_address":
            province = verification.get("province", "").strip()
            city = verification.get("city", "").strip()
            if not province or not city or not value:
                raise ValueError("请填写省份、城市（直辖市填写区）和详细地址")
            try:
                lat, lng = float(verification.get("latitude", "")), float(verification.get("longitude", ""))
            except ValueError as exc:
                raise ValueError("请填写在官网地图确认的经纬度，不能沿用旧地址坐标") from exc
            if not math.isfinite(lat) or not math.isfinite(lng) or not -90 <= lat <= 90 or not -180 <= lng <= 180:
                raise ValueError("经纬度范围不正确")
            page = self.client._request("GET", self.client.INFO_URL)
            self._check_page(page)
            uid = ControlValues(page.content.decode("utf-8", "replace")).values.get("hf_storeId")
            if not uid:
                raise ValueError("无法确认当前门店，请重新登录")
            model = {"isOverseas": province == "海外", "country": "海外" if province == "海外" else "中国",
                     "address": value, "newAddress": province + "省" + city + "市" + value, "latitude": lat, "longitude": lng}
            if province != "海外":
                model.update(province=province, city=province if province in {"北京", "上海", "天津", "重庆"} else city)
                if province in {"北京", "上海", "天津", "重庆"}:
                    model["district"] = city
            result = self._post("/Setting/SaveUserAddress", {"userId": uid, "newAddress": model["newAddress"], "userAddress": json.dumps(model, ensure_ascii=False)})
        else:
            raise ValueError("不支持的资料字段；行业请使用原行业编辑面板")
        self.client._raise_if_cancelled()
        try:
            info = self.client.get_info()
        except Exception as exc:
            raise ValueError("后台已接受保存，但重新读取失败；请点击刷新核对实际状态，不要重复提交") from exc
        return {"info": info, "message": "后台已接受保存，资料已重新读取"}

    def _auth_marker(self, method: str, password: str, old_code: str) -> str:
        payload = json.dumps([self.client.account_origin, method, password, old_code])
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def authorize(self, method: str, password: str, old_code: str) -> str:
        """Keep authorization session-bound so a single-use old OTP is not replayed."""
        self.client._profile_verified = None
        if method not in {"email", "mobileNO"} or not password.strip():
            raise ValueError("请选择原验证方式并填写登录密码")
        page = self.client._request("GET", self.client.INFO_URL)
        self._check_page(page)
        controls = ControlValues(page.content.decode("utf-8", "replace")).values
        control_key = "storeEmail" if method == "email" else "bindTel"
        if control_key not in controls:
            raise ValueError("无法确认原绑定状态，请到官网验证")
        original = controls[control_key]
        auth = {"password": password}
        if original and not (method == "email" and original.endswith("@pospal.cn")):
            if not old_code.strip():
                raise ValueError("请填写原绑定验证码")
            auth["emailCode" if method == "email" else "mobileNOCode"] = old_code.strip()
        self._post("/Setting/ValidateStorePassword", auth)
        self.client._profile_verified = (self._auth_marker(method, password, old_code.strip()), time.monotonic() + 300)
        return "后台身份验证通过，可获取新验证码后保存"

    def binding_context(self, field: str) -> dict:
        """Read the account page; the original website owns every binding step/write."""
        from mobile_verification import checked_origin, session_cookies
        from profile_binding import FIELDS

        if field not in FIELDS:
            raise ValueError("不支持的绑定资料类型")
        self.client._raise_if_cancelled()
        origin = checked_origin(self.client.account_origin)
        page = self.client._request("GET", origin + "/Setting/Info")
        self._check_page(page)
        text = page.content.decode("utf-8", "replace")
        if not all(f'id="{key}"' in text for key in ("validateAuthDiv", "updateWithValidateDiv")):
            raise ValueError("后台绑定页面结构已变化，请在官网核对，软件不会猜测验证步骤")
        return {"origin": origin, "mode": "binding", "edit_type": FIELDS[field],
                "cookies": session_cookies(self.client), "user_agent": self.client.UA}

    def mobile_verification_context(self, value: str = "", *, old: bool = False) -> dict:
        """Validate the observed official contract without sending SMS or saving data."""
        from urllib.parse import urljoin, urlsplit
        from mobile_verification import NEW_SMS, OLD_SMS, checked_origin, session_cookies

        origin = checked_origin(self.client.account_origin)
        if not old:
            if not re.fullmatch(r"1[3-9]\d{9}", value.strip()):
                raise ValueError("请输入正确的新手机号码")
            verified = getattr(self.client, "_profile_verified", None)
            if not verified or time.monotonic() >= verified[1]:
                raise ValueError("请先验证原绑定身份，再获取新手机验证码")
        page = self.client._request("GET", self.client.INFO_URL)
        self._check_page(page)
        html = page.content.decode("utf-8", "replace")
        controls = ControlValues(html).values
        if "bindTel" not in controls:
            raise ValueError("无法确认手机绑定状态，请重新读取账号资料")
        if old and not controls["bindTel"]:
            raise ValueError("当前账号未绑定原手机，无需原手机验证码，请先验证身份")
        scripts = re.findall(r"<script[^>]+src=[\"']([^\"']+)", html, re.I)
        script_url = next((urljoin(self.client.INFO_URL, src) for src in scripts
                           if urlsplit(urljoin(self.client.INFO_URL, src)).path.lower()
                           == "/scripts/website.setting.info.js"), "")
        if not script_url or urlsplit(script_url).netloc != urlsplit(origin).netloc:
            raise ValueError("官方验证页面已变更，请到官网核对")
        response = self.client._request("GET", script_url)
        content = response.content.decode("utf-8-sig", "replace")
        endpoint = OLD_SMS if old else NEW_SMS
        if response.status_code != 200 or not all(term in content for term in
                ("function buildCaptcha()", "pospal.captchaV2", "captchaVerifyParam", endpoint)):
            raise ValueError("官方滑块接口无法确认，请到官网核对")
        cookies = session_cookies(self.client)
        if not cookies:
            raise ValueError("登录会话不可用，请重新登录")
        return {"origin": origin, "old": old, "tel": "" if old else value.strip(),
                "cookies": cookies, "user_agent": self.client.UA}

    def send_code(self, target: str, value: str = "", *, old: bool = False) -> str:
        if target not in {"email", "mobileNO"}:
            raise ValueError("未知验证方式")
        # Official SMS sending requires an Aliyun interactive captcha. Never fabricate it.
        if target == "mobileNO":
            raise ValueError("短信发送需要官网人机验证，请在账号管理网页获取后填写验证码")
        if old:
            path, data = "/Setting/GetOldVerifyCodeForUpdateEmail", {}
        else:
            if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value.strip()):
                raise ValueError("请输入正确的新邮箱")
            path, data = "/Setting/GetVerifyCodeForUpdateEmail", {"email": value.strip()}
        self._post(path, data)
        return "后台已发送邮件，请查收验证码"
