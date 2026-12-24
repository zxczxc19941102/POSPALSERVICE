"""Account-scoped native binding workflow using the observed Settings/Info contract."""
from __future__ import annotations

import html
import re
import threading
import time
from typing import Any

from management import ControlValues
from profile_edit import ProfileWriter


class BindingError(ValueError):
    """A rejected request is retryable; an uncertain write must not be replayed."""

    def __init__(self, message: str, *, uncertain: bool = False) -> None:
        super().__init__(message)
        self.uncertain = uncertain


class NativeBinding:
    """Secrets live only in this cancellable workflow, never configuration or logs."""

    def __init__(self, client: Any, field: str) -> None:
        if field not in {"bound_email", "bound_mobile"}:
            raise ValueError("不支持的绑定类型")
        self.client, self.field = client, field
        self.method = "email" if field == "bound_email" else "mobileNO"
        self.origin = client.account_origin
        self.cancelled = threading.Event()
        self.ready = self.authorized = self.saved = self.uncertain = False
        self.password = self.old_code = self.original = ""
        self.requires_old = False
        self.expires = 0.0
        self.writer = ProfileWriter(client)

    def cancel(self) -> None:
        """Invalidate late callbacks and erase credentials without waiting for IO."""
        self.cancelled.set()
        self.password = self.old_code = ""
        self.authorized = False

    def check(self) -> None:
        if self.cancelled.is_set() or self.client.account_origin != self.origin:
            raise BindingError("操作已取消或账号已切换")
        self.client._raise_if_cancelled()

    def _post(self, path: str, data: dict[str, str]) -> dict:
        self.check()
        try:
            response = self.client._request("POST", self.origin + path, data=data,
                headers={"Referer": self.client.INFO_URL, "X-Requested-With": "XMLHttpRequest"})
            if response.status_code != 200:
                raise RuntimeError("http")
            result = response.json()
            if not isinstance(result, dict) or type(result.get("successed")) is not bool:
                raise RuntimeError("response")
        except Exception:
            raise BindingError("请求结果不确定，请核对后台状态，不要重复提交或发送验证码", uncertain=True) from None
        self.check()
        if not result["successed"]:
            message = html.unescape(re.sub(r"<[^>]*>", "", str(result.get("msg") or "后台未接受操作")))
            # Responses may echo submitted secrets. Only display redacted plain text.
            for value in (self.password, self.old_code, *data.values()):
                if value:
                    message = message.replace(value, "[已隐藏]")
            if re.search(r"cookie|token|secret|signature", message, re.I):
                message = "后台拒绝操作，请核对身份、权限及验证码"
            raise BindingError(message[:400])
        return result

    def load(self) -> dict:
        """Read current binding and respect the official WeChat prerequisite."""
        self.check()
        page = self.client._request("GET", self.client.INFO_URL)
        self.writer._check_page(page)
        source = page.content.decode("utf-8-sig", "replace")
        controls = ControlValues(source).values
        key = "storeEmail" if self.method == "email" else "bindTel"
        if key not in controls or not all(x in source for x in ("validateAuthDiv", "updateWithValidateDiv")):
            raise BindingError("后台绑定表单已变化，无法安全确认流程")
        self.original = controls[key]
        self.requires_old = bool(self.original) and not (
            self.method == "email" and self.original.endswith("@pospal.cn"))
        if self.method == "email" and not self.original:
            raise BindingError("后台未提供原邮箱身份验证信息，请在官网确认验证方式")
        result = self._post("/Setting/CanVerifyByWX", {"returnPath": "/Setting/Info?editType=" + self.method})
        if result.get("canVerify") is not False:
            raise BindingError("此账号需要官方微信身份验证，当前原生表单不支持，请到官网完成；软件不会跳过验证")
        self.check()
        self.ready = True
        return {"requires_old": self.requires_old, "original": self.original}

    def authorize(self, password: str, old_code: str) -> str:
        self.check()
        if not self.ready:
            raise BindingError("请先等待后台验证流程读取完成")
        password, old_code = password.strip(), old_code.strip()
        if not password or (self.requires_old and not old_code):
            raise BindingError("请填写账户密码及原绑定验证码")
        self.authorized = False
        data = {"password": password}
        if self.requires_old:
            data["emailCode" if self.method == "email" else "mobileNOCode"] = old_code
        self._post("/Setting/ValidateStorePassword", data)
        self.check()
        self.password, self.old_code = password, old_code
        self.authorized, self.expires = True, time.monotonic() + 300
        return "身份验证通过"

    def _require_auth(self) -> None:
        self.check()
        if not self.authorized or time.monotonic() >= self.expires:
            raise BindingError("身份验证已失效，请取消并重新验证")
        if self.saved or self.uncertain:
            raise BindingError("请先刷新核对后台结果，不要重复提交")

    def validate_target(self, value: str) -> str:
        value = value.strip()
        expression = r"[^\s@]+@[^\s@]+\.[^\s@]+" if self.method == "email" else r"1[3-9]\d{9}"
        if not re.fullmatch(expression, value):
            raise BindingError("请输入正确的新邮箱" if self.method == "email" else "请输入正确的11位新手机号码")
        return value

    def send_email(self, value: str = "", *, old: bool = False) -> str:
        self.check()
        if self.method != "email" or not self.ready:
            raise BindingError("当前验证方式不支持此操作")
        if old:
            if not self.requires_old:
                raise BindingError("当前账号无需原邮箱验证码")
            path, data = "/Setting/GetOldVerifyCodeForUpdateEmail", {}
        else:
            self._require_auth()
            path, data = "/Setting/GetVerifyCodeForUpdateEmail", {"email": self.validate_target(value)}
        self._post(path, data)
        return "验证码已发送至邮箱"

    def sms_context(self, value: str = "", *, old: bool = False) -> dict:
        """Prepare only the official human-operated challenge; never solve it."""
        self.check()
        if self.method != "mobileNO" or not self.ready:
            raise BindingError("当前验证方式不支持短信")
        if old:
            if not self.requires_old:
                raise BindingError("当前账号无需原手机验证码")
        else:
            self._require_auth()
            value = self.validate_target(value)
            self.client._profile_verified = (self.writer._auth_marker(self.method, self.password, self.old_code), self.expires)
        context = self.writer.mobile_verification_context(value, old=old)
        self.check()
        return context

    def save(self, value: str, code: str) -> dict:
        self._require_auth()
        value = self.validate_target(value)
        if not code.strip():
            raise BindingError("请输入邮箱验证码" if self.method == "email" else "请输入短信验证码")
        data = {"password": self.password, "verifyCode": code.strip(), "wxCode": "", "oldVerifyCode": self.old_code}
        if self.method == "email":
            data.update(email=value, oldEditType="email")
            path = "/Setting/UpdateEmailWithVerifyCode"
        else:
            data["tel"] = value
            path = "/Setting/UpdateMobileNOWithVerifyCode"
        try:
            self._post(path, data)
        except BindingError as exc:
            self.uncertain = exc.uncertain
            raise
        self.saved = True
        self.password = self.old_code = ""
        self.authorized = False
        try:
            self.check()
            info = self.client.get_basic_profile()
            self.check()
        except Exception:
            return {"info": None, "message": "后台已确认修改成功，基本资料读取失败，请刷新核对，勿重复提交"}
        return {"info": info, "message": "修改成功，基本资料已刷新"}
