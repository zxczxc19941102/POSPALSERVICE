"""Account-scoped contact address contracts observed in official Settings/Info JS."""
from __future__ import annotations

import ast
import json
import math
import re
import threading
from typing import Any

from binding_native import BindingError
from management import ControlValues
from profile_edit import ProfileWriter


class NativeAddress:
    """Never guess coordinates or retry an ambiguous write."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.origin = client.account_origin
        self.cancelled = threading.Event()
        self.uncertain = False
        self.uid = ""
        self.ready = False
        self.options: dict[str, list[str]] = {}

    def check(self) -> None:
        if self.cancelled.is_set() or self.client.account_origin != self.origin:
            raise BindingError("操作已取消或账号已切换")
        self.client._raise_if_cancelled()

    def cancel(self) -> None:
        self.cancelled.set()

    def page(self) -> dict[str, str]:
        self.check()
        response = self.client._request("GET", self.origin + "/Setting/Info")
        ProfileWriter._check_page(response)
        self.check()
        controls = ControlValues(response.content.decode("utf-8-sig", "replace")).values
        if not controls.get("hf_storeId"):
            raise BindingError("无法确认门店，请重新登录")
        return controls

    def request(self, path: str, data: dict | None = None, *, write: bool = False) -> dict:
        self.check()
        try:
            response = self.client._request("POST", self.origin + path, data=data or {},
                headers={"Referer": self.origin + "/Setting/Info", "X-Requested-With": "XMLHttpRequest"})
            self.check()
            result = json.loads(response.content.decode("utf-8-sig"))
            if response.status_code != 200 or not isinstance(result, dict):
                raise ValueError("response")
        except Exception as exc:
            if write:
                self.uncertain = True
            raise BindingError("请求结果未确认，请重新读取后台核对，不会自动重试", uncertain=write) from exc
        if result.get("successed") is not True:
            message = re.sub(r"<[^>]*>", "", str(result.get("msg") or "后台未接受操作"))
            if re.search(r"cookie|token|password|secret|验证码", message, re.I):
                message = "后台未接受操作，请检查登录状态及地址参数"
            raise BindingError(message[:180])
        return result

    def regions(self) -> dict[str, list[str]]:
        """Parse only literal official GP/GT data; never execute remote JavaScript."""
        self.check()
        response = self.client._request("GET", self.origin + "/scripts/provincesdata.js")
        self.check()
        if response.status_code != 200:
            raise BindingError("后台省市选项读取失败，暂不能保存")
        text = response.content.decode("utf-8-sig", "replace")
        try:
            gp = ast.literal_eval(re.search(r"var\s+GP\s*=\s*(\[.*?\])\s*;", text, re.S).group(1))
            gt = ast.literal_eval(re.search(r"var\s+GT\s*=\s*(\[.*?\])\s*;", text, re.S).group(1))
            if not isinstance(gp, list) or not isinstance(gt, list) or len(gp) != len(gt):
                raise ValueError()
            if any(not isinstance(p, str) or not isinstance(cities, list) or any(not isinstance(c, str) for c in cities)
                   for p, cities in zip(gp, gt)):
                raise ValueError()
        except (ValueError, SyntaxError, AttributeError) as exc:
            raise BindingError("后台省市选项格式无法确认，暂不能保存") from exc
        return dict(zip(gp, gt))

    def load(self) -> dict:
        values = self.page()
        self.uid = values["hf_storeId"]
        raw = values.get("hd_dbAddress", "")
        match = re.fullmatch(r"(.*?)省(.*?)市(.*)", raw, re.S)
        province, city, detail = match.groups() if match else ("", "", raw)
        location = self.request("/Setting/GetUserLocation").get("location") or {}
        self.options = self.regions()
        self.ready = True
        return {"province": province, "city": city, "detail": detail,
                "latitude": location.get("latitude"), "longitude": location.get("longitude"), "regions": self.options}

    def search(self, keyword: str, region: str) -> list[dict]:
        if len(keyword.strip()) < 2:
            raise BindingError("请输入至少两个字的精确地址")
        rows = self.request("/Setting/GetNewAroundSuggestion", {"keyword": keyword.strip(), "region": region}).get("aroundInfoItemList")
        if rows is None:
            return []
        if not isinstance(rows, list):
            raise BindingError("后台地址结果格式无法确认")
        return [row for row in rows if isinstance(row, dict)]

    def save(self, model: dict) -> dict:
        if not self.ready:
            raise BindingError("后台地址选项尚未读取完成，暂不能保存")
        if self.uncertain:
            raise BindingError("上次保存结果未确认，请取消后重新读取核对，禁止重复提交", uncertain=True)
        if not model.get("address") or (not model.get("isOverseas") and not model.get("city")):
            raise BindingError("请填写省市和详细地址")
        province = "海外" if model.get("isOverseas") else str(model.get("province") or "")
        city = model.get("district") if province in {"北京", "上海", "天津", "重庆"} else model.get("city")
        if province not in self.options or (not model.get("isOverseas") and city not in self.options[province]):
            raise BindingError("请选择当前后台提供的省市选项")
        if not model.get("isOverseas"):
            try:
                lat, lng = float(model["latitude"]), float(model["longitude"])
                if not math.isfinite(lat) or not math.isfinite(lng) or not -90 <= lat <= 90 or not -180 <= lng <= 180:
                    raise ValueError()
            except (KeyError, TypeError, ValueError) as exc:
                raise BindingError("请搜索并选择后台返回的地址定位，不会沿用旧坐标") from exc
        if self.page()["hf_storeId"] != self.uid:
            raise BindingError("门店已变化，请重新读取")
        self.request("/Setting/SaveUserAddress", {"userId": self.uid, "newAddress": model["newAddress"],
                     "userAddress": json.dumps(model, ensure_ascii=False)}, write=True)
        self.uncertain = True  # Prevent a second save even if the readback fails.
        self.check()
        try:
            info = self.client.get_basic_profile()
        except Exception as exc:
            raise BindingError("后台已接受保存，但基本资料读取失败；请取消后重新读取核对，不要重复提交", uncertain=True) from exc
        self.check()
        return {"info": info, "message": "保存门店地址成功，基本资料已重新读取"}
