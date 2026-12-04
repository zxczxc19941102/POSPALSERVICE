"""隔离网络、用户配置的试用功能回归；真实 Tk 窗口始终隐藏。"""
import json
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import requests
import main


def response(payload: object, status: int = 200) -> requests.Response:
    """构造 requests 响应，不发起网络。"""
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return result


def account_info(status: str = "未开通", username: str = "test-account") -> dict:
    """构造不含个人资料的账号信息。"""
    return {"username": username, "register_date": "2026-01-01",
            "current_industry": "零售行业", "second_industry": "商超便利",
            "industry_number": "102", "services": [("专业版", status)],
            "trial_available": True, "trial_account": username,
            "trial_reason": "后台允许领取免费试用30天"}


def professional_page(button: str = '<div id="btnUpgrade">免费试用30天</div>',
                      username: str = "test-account") -> requests.Response:
    """构造含官方页面标识及当前账号标识的合成试用页面。"""
    result = response(None)
    html = ('<script src="/Scripts/website.system.professional.js?v=1"></script>'
            f'<input type="hidden" id="hf_storeAccount" value="{username}">'
            + button)
    result._content = html.encode("utf-8")
    return result


class ClientTests(unittest.TestCase):
    """网络契约与真实服务器结果处理。"""

    def setUp(self) -> None:
        """隔离网络连接。"""
        self.client = main.PospalClient()
        self.addCleanup(self.client.session.close)
        self.client._request = Mock()

    def login(self, origin: str = "https://beta74.pospal.cn") -> None:
        """以合成的官方登录返回值配置分区。"""
        self.client._request.return_value = response(
            {"successed": True, "msg": origin + "/Home"})
        self.client.login("test-account", "fake-secret")
        self.client._request.reset_mock()

    def test_login_uses_actual_official_partition(self) -> None:
        """所有接口使用该账号的分区，而不是固定 beta64 或 beta74。"""
        for host in ("beta74.pospal.cn", "beta64.pospal.cn", "beta.pospal.cn"):
            with self.subTest(host=host):
                self.login("https://" + host)
                self.assertEqual(self.client.INFO_URL, "https://" + host + "/Setting/Info")
                self.assertEqual(self.client.UPDATE_URL,
                                 "https://" + host + "/Setting/UpdateStoreInfo")

    def test_login_rejects_untrusted_or_non_https_redirect(self) -> None:
        """不能向伪装域名、带用户信息或端口的地址发送会话请求。"""
        for origin in ("http://beta74.pospal.cn", "https://evil.example",
                       "https://beta74.pospal.cn.evil.example",
                       "https://evil@beta74.pospal.cn", "https://beta74.pospal.cn:443"):
            with self.subTest(origin=origin), self.assertRaises(main.PospalError):
                self.login(origin)

    def test_original_login_error_and_captcha(self) -> None:
        """保留原登录错误和风控异常。"""
        for data, error in [({"successed": False, "msg": "密码错误"}, main.PospalError),
                            ({"showVerification": True}, main.RiskCaptchaError)]:
            self.client._request.return_value = response(data)
            with self.subTest(data=data), self.assertRaises(error):
                self.client.login("fake", "fake")

    def test_trial_requires_login(self) -> None:
        """未登录不能发起试用写请求。"""
        with self.assertRaisesRegex(main.PospalError, "请先登录"):
            self.client.upgrade_trial()
        self.client._request.assert_not_called()

    def test_exact_trial_post_contract(self) -> None:
        """POST 空表单和页面来源与官网脚本相同。"""
        self.login()
        data = {"successed": True, "msg": "已升级成功"}
        self.client._request.return_value = response(data)
        self.assertEqual(self.client.upgrade_trial(), data)
        self.client._request.assert_called_once_with(
            "POST", "https://beta74.pospal.cn/System/Reward30DaysVipUser",
            headers={"Referer": "https://beta74.pospal.cn/System/Professional",
                     "Origin": "https://beta74.pospal.cn"},
            data={}, allow_redirects=False)

    def test_server_refusal_is_not_success(self) -> None:
        """保留服务器的真实拒绝原因。"""
        self.login()
        self.client._request.return_value = response(
            {"successed": False, "msg": "本账号已领取过试用"})
        with self.assertRaisesRegex(main.PospalError, "本账号已领取过试用"):
            self.client.upgrade_trial()

    def test_malformed_responses_are_not_success(self) -> None:
        """仅接受 JSON 对象内布尔类型的 successed。"""
        self.login()
        for data in ({"successed": "true"}, {"successed": 1}, {}, [], None):
            self.client._request.return_value = response(data)
            with self.subTest(data=data), self.assertRaises(main.PospalError):
                self.client.upgrade_trial()
        result = response(None)
        result._content = b'<html>{"successed":true}</html>'
        self.client._request.return_value = result
        with self.assertRaisesRegex(main.PospalError, "JSON"):
            self.client.upgrade_trial()

    def test_http_errors_and_redirects_are_rejected(self) -> None:
        """不跟随重定向，不接受 HTTP 错误中的成功片段。"""
        self.login()
        for status in (302, 401, 403, 500):
            self.client._request.return_value = response({"successed": True}, status)
            with self.subTest(status=status), self.assertRaisesRegex(
                    main.PospalError, f"HTTP {status}"):
                self.client.upgrade_trial()

    def test_timeout_does_not_retry(self) -> None:
        """写请求超时不自动重放，提示人工核对后台。"""
        self.login()
        self.client._request.side_effect = main.PospalError("网络超时")
        with self.assertRaisesRegex(main.PospalError, "结果未确认"):
            self.client.upgrade_trial()
        self.client._request.assert_called_once()

    def test_original_industry_form_unchanged(self) -> None:
        """不改变原行业切换表单字段或行业值。"""
        self.login()
        self.client._request.return_value = response({"successed": True})
        self.client.update_industry("零售行业", "商超便利")
        self.client._request.assert_called_once_with(
            "POST", self.client.UPDATE_URL, headers={"Referer": self.client.INFO_URL},
            data={"attribute": "industry", "value": "零售行业",
                  "secondValue": "商超便利", "industryPassword": ""})

    def test_expiry_comes_from_backend_even_if_not_thirty_days(self) -> None:
        """后台日期即使不是今天加 30 天也必须原样读取。"""
        self.login()
        html = ('用户名：<b>test-account</b>注册时间：<b>2026-01-01</b>'
                '<input id="storeIndustry" value="零售行业">账户服务<ul>'
                '<li><h1>专业版</h1><span>2031-02-03 到期</span></li></ul>')
        result = response(None)
        result._content = html.encode("utf-8")
        with patch.object(self.client, "get_trial_availability", return_value={
                "trial_available": False, "trial_account": "test-account", "trial_reason": "已领取"}):
            self.client._request.return_value = result
            self.assertEqual(dict(self.client.get_info()["services"])["专业版"],
                             "2031-02-03 到期")
        self.client._request.assert_called_once_with("GET", self.client.INFO_URL)


    def test_trial_eligibility_reads_official_page_for_current_account(self) -> None:
        """资格只从当前分区读取，且必须与账号匹配。"""
        self.login()
        self.client._request.return_value = professional_page()
        state = self.client.get_trial_availability("test-account")
        self.assertIs(state["trial_available"], True)
        self.assertEqual(state["trial_account"], "test-account")
        self.client._request.assert_called_once_with(
            "GET", "https://beta74.pospal.cn/System/Professional",
            headers={"Referer": self.client.INFO_URL, "Cache-Control": "no-cache"},
            allow_redirects=False)

    def test_claimed_or_disabled_trial_is_unavailable(self) -> None:
        """无按钮、已禁用、隐藏祖先、注释、模板和脚本引用均不能启用入口。"""
        self.login()
        for html in ("", '<button id="btnUpgrade" disabled>试用</button>',
                     '<div id="btnUpgrade" aria-disabled="true">试用</div>',
                     '<div id="btnUpgrade" class="disabled">试用</div>',
                     '<div id="btnUpgrade" style="display: none !important">试用</div>',
                     '<div hidden><div id="btnUpgrade">试用</div></div>',
                     '<fieldset disabled><button id="btnUpgrade">试用</button></fieldset>',
                     '<div style="pointer-events: none"><div id="btnUpgrade"></div></div>',
                     '<!-- <div id="btnUpgrade">试用</div> -->',
                     '<script>var text = `<div id="btnUpgrade">试用</div>`;</script>',
                     '<template><div id="btnUpgrade">试用</div></template>',
                     '<div id="btnUpgrade" style="opacity:0">试用</div>'):
            with self.subTest(html=html):
                self.client._request.return_value = professional_page(html)
                self.assertIs(self.client.get_trial_availability("test-account")["trial_available"], False)

    def test_other_account_trial_eligibility_is_rejected(self) -> None:
        """其他账号的可用按钮不能用于当前账号。"""
        self.login()
        self.client._request.return_value = professional_page(username="other-account")
        state = self.client.get_trial_availability("test-account")
        self.assertIsNone(state["trial_available"])
        self.assertIn("账号无法核对", state["trial_reason"])

    def test_case_insensitive_account_matching(self) -> None:
        """后台大小写规范化不应把同一个账号误判为串号。"""
        self.login()
        self.client._request.return_value = professional_page(username="Test-Account")
        self.assertIs(self.client.get_trial_availability("test-account")["trial_available"], True)

    def test_login_pages_http_errors_and_network_failures_are_unknown(self) -> None:
        """无法确认资格时安全置灰，而不是假装可以领取。"""
        self.login()
        for status in (302, 401, 403, 500):
            with self.subTest(status=status):
                self.client._request.return_value = response({}, status)
                self.assertIsNone(self.client.get_trial_availability("test-account")["trial_available"])
        result = response(None)
        result._content = b'<html><div id="btnUpgrade"></div></html>'
        self.client._request.return_value = result
        self.assertIsNone(self.client.get_trial_availability("test-account")["trial_available"])
        self.client._request.side_effect = main.PospalError("网络超时")
        state = self.client.get_trial_availability("test-account")
        self.assertIsNone(state["trial_available"])
        self.assertIn("读取失败", state["trial_reason"])

    def test_get_info_includes_live_trial_eligibility_with_read_only_requests(self) -> None:
        """登录、行业保存或手动刷新获取的完整状态均关联同一个账号。"""
        self.login()
        result = response(None)
        result._content = ("用户名：<b>test-account</b>注册时间：<b>2026-01-01</b>"
                           "账户服务<ul><li><h1>专业版</h1><span>未开通</span></li></ul>").encode("utf-8")
        self.client._request.side_effect = [result, professional_page()]
        info = self.client.get_info()
        self.assertIs(info["trial_available"], True)
        self.assertEqual(info["trial_account"], info["username"])
        self.assertEqual(self.client._request.call_count, 2)
        self.assertTrue(all(call.args[0] == "GET" for call in self.client._request.call_args_list))

    def test_trial_page_failure_does_not_break_account_info(self) -> None:
        """资格读取失败仍可展示真实账号信息，但试用资格必须未知。"""
        self.login()
        result = response(None)
        result._content = "用户名：<b>test-account</b>注册时间：<b>2026-01-01</b>".encode("utf-8")
        self.client._request.side_effect = [result, main.PospalError("网络超时")]
        info = self.client.get_info()
        self.assertEqual(info["username"], "test-account")
        self.assertIsNone(info["trial_available"])


class HiddenTkTests(unittest.TestCase):
    """在隐藏的真实 Tk 控件上验证状态和按钮回调。"""

    def setUp(self) -> None:
        """事件处理前 withdraw 根窗口，不读写用户配置，不请求网络。"""
        original_init = tk.Tk.__init__

        def hidden_init(root: tk.Tk, *args: object, **kwargs: object) -> None:
            """根窗口在首次映射前隐藏。"""
            original_init(root, *args, **kwargs)
            root.withdraw()

        for patcher in (patch.object(tk.Tk, "__init__", hidden_init),
                        patch.object(main, "load_config", return_value={}),
                        patch.object(main.App, "_preheat"),
                        # Summary behavior has separate hidden-Tk coverage.
                        patch.object(main.MainFrame, "_on_refresh_product_total")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = main.App()
        self.addCleanup(self.app.destroy)
        self.frame = self.app.main_frame
        self.client = Mock(spec=main.PospalClient)
        self.client.get_trial_availability.return_value = {
            "trial_available": True, "trial_account": "test-account",
            "trial_reason": "后台允许领取免费试用30天"}
        self.app._client = self.client
        self.pending: list[tuple] = []
        self.app.async_runner.submit = lambda *args: self.pending.append(args)
        self.app.update_idletasks()
        self.assertFalse(self.app.winfo_ismapped())

    def login(self) -> None:
        """只设置主界面登录状态，不触发保存凭据。"""
        self.app.username = "test-account"
        self.frame._on_logged_in(account_info())

    def complete(self) -> None:
        """按原调度器契约分发返回值或异常。"""
        work, success, failure = self.pending[-1]
        try:
            result = work()
        except Exception as exc:
            failure(exc)
        else:
            success(result)

    def test_login_gate(self) -> None:
        """未登录按钮禁用，登录后可用。"""
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.frame._on_trial_upgrade()
        self.assertFalse(self.pending)
        self.login()
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")

    def test_success_refreshes_real_widgets_and_label(self) -> None:
        """点击真实按钮后刷新树表格和服务器结果标签。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True, "msg": "服务端确认"}
        self.client.get_info.return_value = account_info("2031-02-03 到期")
        self.frame.trial_btn.invoke()
        self.assertTrue(self.frame._busy)
        self.assertEqual(str(self.frame.edit_btn.cget("state")), "disabled")
        self.complete()
        self.client.upgrade_trial.assert_called_once()
        self.client.get_info.assert_called_once()
        self.assertIn("服务端确认", self.frame.trial_result_var.get())
        self.assertIn("2031-02-03 到期", self.frame.trial_result_var.get())
        item = self.frame.tree.get_children()[0]
        self.assertEqual(self.frame.tree.item(item, "values")[1], "2031-02-03 到期")
        self.assertFalse(self.frame._busy)
        self.assertFalse(self.app.winfo_ismapped())

    def test_success_without_msg_does_not_invent_response(self) -> None:
        """服务器没有 msg 时显示其实际 successed 字段。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True}
        self.client.get_info.return_value = account_info("2026-12-30 到期")
        self.frame.trial_btn.invoke()
        self.complete()
        self.assertIn("服务器结果：successed=true", self.frame.trial_result_var.get())

    def test_failure_keeps_existing_data(self) -> None:
        """申请失败保留原到期信息，标签回显服务器原因。"""
        self.login()
        before = self.frame.info.copy()
        self.client.upgrade_trial.side_effect = main.PospalError("服务器：已领过")
        self.frame.trial_btn.invoke()
        self.complete()
        self.assertEqual(self.frame.info, before)
        self.client.get_info.assert_not_called()
        self.assertIn("已领过", self.frame.trial_result_var.get())
        # 已点击提交的当前账号保持禁用，不能因申请失败而重复请求。
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")

    def test_refresh_failure_preserves_success_and_marks_stale(self) -> None:
        """申请成功、刷新失败分别呈现，不在本地增加到期时间。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True}
        self.client.get_info.side_effect = main.PospalError("网络超时")
        self.frame.trial_btn.invoke()
        self.complete()
        label = self.frame.trial_result_var.get()
        self.assertIn("successed=true", label)
        self.assertIn("仍为申请前数据", label)
        self.assertEqual(dict(self.frame.info["services"])["专业版"], "未开通")
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")

    def test_repeat_click_is_not_submitted(self) -> None:
        """在途和已成功的申请均不会重复提交。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True}
        self.client.get_info.return_value = account_info("2026-12-30 到期")
        self.frame.trial_btn.invoke()
        self.frame._on_trial_upgrade()
        self.assertEqual(len(self.pending), 1)
        self.complete()
        self.frame._on_trial_upgrade()
        self.assertEqual(len(self.pending), 1)

    def test_logout_ignores_old_success(self) -> None:
        """退出后不能被旧账号的成功回调写回数据。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True}
        self.client.get_info.return_value = account_info("2026-12-30 到期")
        self.frame.trial_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.complete()
        self.assertEqual(self.frame.info, {})
        self.assertEqual(self.frame.trial_result_var.get(), "")
        self.assertEqual(self.frame.trial_btn.cget("text"), "升级试用30天")
        self.assertFalse(self.frame._busy)

    def test_new_account_ignores_old_error(self) -> None:
        """旧账号的延迟错误不能覆盖新账号界面。"""
        self.login()
        self.client.upgrade_trial.side_effect = main.PospalError("旧账号错误")
        self.frame.trial_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.app._client = Mock(spec=main.PospalClient)
        self.frame._on_logged_in(account_info(username="second-account"))
        current_label = self.frame.trial_result_var.get()
        self.complete()
        self.assertEqual(self.frame.info["username"], "second-account")
        self.assertEqual(self.frame.trial_result_var.get(), current_label)
        self.assertNotIn("旧账号错误", self.frame.trial_result_var.get())
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")

    def test_edit_mode_disables_trial_until_cancel(self) -> None:
        """原行业编辑模式期间不能申请试用。"""
        self.login()
        self.frame._enter_edit()
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.frame._on_trial_upgrade()
        self.assertFalse(self.pending)
        self.frame._exit_edit()
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")

    def test_trial_blocks_industry_write(self) -> None:
        """同一个会话上试用与行业提交不会并发。"""
        self.login()
        self.frame.trial_btn.invoke()
        self.frame._enter_edit()
        self.frame._on_save()
        self.assertFalse(self.frame._editing)
        self.assertEqual(len(self.pending), 1)
        self.client.update_industry.assert_not_called()


    def test_refresh_button_is_between_greeting_and_switch(self) -> None:
        """截图指定位置新增刷新按钮，不替换原有切换账号。"""
        children = self.frame.login_bar.hello_frame.pack_slaves()
        self.assertIs(children[1], self.frame.login_bar.refresh_btn)
        self.assertEqual(children[2].cget("text"), "切换账号")

    def test_backend_unavailable_or_unknown_trial_is_gray_on_login(self) -> None:
        """已领取、不可领取、读取失败、身份不匹配均禁止试用。"""
        for availability, account in ((False, "test-account"), (None, "test-account"),
                                      (True, "other-account"), ("true", "test-account")):
            info = account_info()
            info.update(trial_available=availability, trial_account=account,
                        trial_reason="后台试用不可用或尚未确认")
            self.frame._on_logged_in(info)
            with self.subTest(availability=availability, account=account):
                self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
                self.frame._on_trial_upgrade()
                self.assertFalse(self.pending)
                self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "normal")

    def test_missing_trial_state_defaults_to_gray(self) -> None:
        """旧数据或部分解析结果缺少资格字段时不能启用试用。"""
        info = account_info()
        for key in ("trial_available", "trial_account", "trial_reason"):
            info.pop(key)
        self.frame._on_logged_in(info)
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")

    def test_clicked_account_stays_gray_after_logout_and_relogin(self) -> None:
        """按账号记住已点击状态，退出再登录同一账号不能重新启用。"""
        self.login()
        self.frame.trial_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.app._client = Mock(spec=main.PospalClient)
        self.frame._on_logged_in(account_info())
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.assertIn("已点击", self.frame.trial_result_var.get())
        self.frame._on_trial_upgrade()
        self.assertEqual(len(self.pending), 1)

    def test_clicked_account_does_not_disable_another_eligible_account(self) -> None:
        """一个账号的提交记录不能误禁用另一个可领取账号。"""
        self.login()
        self.frame.trial_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.app._client = Mock(spec=main.PospalClient)
        self.frame._on_logged_in(account_info(username="other-account"))
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")

    def test_click_rechecks_eligibility_before_trial_post(self) -> None:
        """其他设备已领取时，本地旧状态也不能触发试用写请求。"""
        self.login()
        self.client.get_trial_availability.return_value = {
            "trial_available": False, "trial_account": "test-account", "trial_reason": "后台已领取"}
        self.frame.trial_btn.invoke()
        self.complete()
        self.client.upgrade_trial.assert_not_called()
        self.assertIn("后台已领取", self.frame.trial_result_var.get())
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")

    def test_click_rechecks_account_identity_before_trial_post(self) -> None:
        """提交前再次核对账号，不使用另一账号的领取资格。"""
        self.login()
        self.client.get_trial_availability.return_value = {
            "trial_available": True, "trial_account": "other-account"}
        self.frame.trial_btn.invoke()
        self.complete()
        self.client.upgrade_trial.assert_not_called()
        self.assertIn("账号无法核对", self.frame.trial_result_var.get())

    def test_refresh_reads_current_account_and_updates_all_widgets(self) -> None:
        """顶部真实刷新按钮更新行业、服务及试用状态，且不提交任何业务修改。"""
        self.login()
        fresh = account_info("2031-01-02 到期")
        fresh.update(current_industry="餐饮行业", trial_available=False, trial_reason="后台已领取")
        self.client.get_info.return_value = fresh
        self.frame.login_bar.refresh_btn.invoke()
        self.assertTrue(self.frame._busy)
        self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "disabled")
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.assertEqual(str(self.frame.edit_btn.cget("state")), "disabled")
        self.complete()
        self.assertEqual(self.frame.info, fresh)
        self.assertEqual(self.frame.industry_var.get(), "餐饮行业--商超便利")
        self.assertIn("已刷新", self.frame.status_var.get())
        self.assertIn("后台已领取", self.frame.trial_result_var.get())
        self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "normal")
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.client.get_info.assert_called_once()
        self.client.upgrade_trial.assert_not_called()
        self.client.update_industry.assert_not_called()
        self.assertFalse(self.app.winfo_ismapped())

    def test_refresh_is_locked_before_login_during_edit_and_other_requests(self) -> None:
        """未登录、编辑及试用请求期间不能触发冲突的刷新。"""
        self.frame._on_refresh()
        self.assertFalse(self.pending)
        self.login()
        self.frame._enter_edit()
        self.frame._on_refresh()
        self.assertFalse(self.pending)
        self.frame._exit_edit()
        self.frame.trial_btn.invoke()
        self.frame._on_refresh()
        self.assertEqual(len(self.pending), 1)

    def test_refresh_deduplicates_clicks_and_blocks_trial_and_save(self) -> None:
        """读取期间不能再刷新或执行试用及行业写操作。"""
        self.login()
        self.frame.login_bar.refresh_btn.invoke()
        self.frame._on_refresh()
        self.frame._on_trial_upgrade()
        self.frame._enter_edit()
        self.frame._on_save()
        self.assertEqual(len(self.pending), 1)
        self.client.upgrade_trial.assert_not_called()
        self.client.update_industry.assert_not_called()

    def test_refresh_failure_keeps_data_but_invalidates_stale_eligibility(self) -> None:
        """刷新失败保留上次行业和服务，撤销陈旧的可领取标志。"""
        self.login()
        self.client.get_info.side_effect = main.PospalError("网络超时")
        before_services = self.frame.info["services"]
        self.frame.login_bar.refresh_btn.invoke()
        self.complete()
        self.assertEqual(self.frame.info["services"], before_services)
        self.assertIsNone(self.frame.info["trial_available"])
        self.assertIn("上次数据", self.frame.status_var.get())
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.assertEqual(str(self.frame.login_bar.refresh_btn.cget("state")), "normal")
        self.assertFalse(self.frame._busy)

    def test_refresh_can_recover_unknown_eligibility_without_claiming(self) -> None:
        """资格未知时刷新可恢复后台已确认的可领取状态，不主动领取。"""
        info = account_info()
        info["trial_available"] = None
        self.frame._on_logged_in(info)
        self.client.get_info.return_value = account_info()
        self.frame.login_bar.refresh_btn.invoke()
        self.complete()
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")
        self.client.upgrade_trial.assert_not_called()

    def test_refresh_does_not_unlock_a_clicked_account(self) -> None:
        """即使后台页面短暂仍显示可领取，刷新也不能重放刚刚点击的请求。"""
        self.login()
        self.client.upgrade_trial.return_value = {"successed": True}
        self.client.get_info.return_value = account_info("2026-12-29 到期")
        self.frame.trial_btn.invoke()
        self.complete()
        self.frame.login_bar.refresh_btn.invoke()
        self.complete()
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")
        self.client.upgrade_trial.assert_called_once()

    def test_logout_discards_inflight_refresh_success(self) -> None:
        """退出后旧刷新成功回调不允许恢复账号数据。"""
        self.login()
        self.client.get_info.return_value = account_info()
        self.frame.login_bar.refresh_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.complete()
        self.assertEqual(self.frame.info, {})
        self.assertEqual(self.frame.trial_result_var.get(), "")
        self.assertEqual(self.frame.login_bar.refresh_btn.cget("text"), "刷新")
        self.assertFalse(self.frame._busy)

    def test_old_refresh_error_does_not_override_new_account(self) -> None:
        """切换账号后旧刷新错误不能修改新账号的按钮或标签。"""
        self.login()
        self.client.get_info.side_effect = main.PospalError("旧账号错误")
        self.frame.login_bar.refresh_btn.invoke()
        self.app.reset_client()
        self.frame._on_logged_out()
        self.app._client = Mock(spec=main.PospalClient)
        self.frame._on_logged_in(account_info(username="other-account"))
        label = self.frame.trial_result_var.get()
        self.complete()
        self.assertEqual(self.frame.info["username"], "other-account")
        self.assertEqual(self.frame.trial_result_var.get(), label)
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "normal")

    def test_refresh_rejects_response_from_another_account(self) -> None:
        """即使服务器响应了数据，账号不一致也不能覆盖当前页面。"""
        self.login()
        self.client.get_info.return_value = account_info(username="other-account")
        self.frame.login_bar.refresh_btn.invoke()
        self.complete()
        self.assertEqual(self.frame.info["username"], "test-account")
        self.assertIn("账号不一致", self.frame.status_var.get())
        self.assertEqual(str(self.frame.trial_btn.cget("state")), "disabled")

    def test_successful_refresh_hides_old_parse_error_snippet(self) -> None:
        """刷新成功后清除旧解析错误展示，不让原始错误片段继续误导用户。"""
        self.login()
        self.frame.refresh(account_info(), snippet="old parse error")
        self.assertTrue(self.frame.raw_text.winfo_manager())
        self.client.get_info.return_value = account_info()
        self.frame.login_bar.refresh_btn.invoke()
        self.complete()
        self.assertFalse(self.frame.raw_text.winfo_manager())


if __name__ == "__main__":
    unittest.main(verbosity=2)
