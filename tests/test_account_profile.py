"""Offline profile fixtures use only synthetic contact information."""
from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import main


def profile_html() -> str:
    """Match the observed li/h1/span structure without saving real account data."""
    return '''<ul>
<li id="liMobileNO"><h1>绑定手机</h1><span>未绑定<i>找回密码需要手机验证</i></span><div>编辑</div></li>
<li id="liEmail"><h1>绑定邮箱</h1><span>已绑定：<b>offline&amp;test@example.invalid</b><i>通知说明</i></span><div>编辑</div></li>
<li><input type="hidden" value="not-the-visible-name"><h1>店铺名称</h1><span><b>离线&lt;测试&gt;门店</b><i>显示在小票</i></span><div>编辑</div></li>
<li><input type="hidden" value="not-the-visible-phone"><h1>联系电话</h1><span><b>00123456789</b><i>客人联系门店</i></span><div>编辑</div></li>
<li><input name="industry" type="hidden" value="餐饮行业"><input name="secondIndustry" type="hidden" value="中餐"><h1>所属行业</h1><span><b>餐饮行业—中餐</b><i>选择行业</i></span><div>编辑</div></li>
<li><input id="hd_dbAddress" type="hidden" value="hidden-address"><h1>联系地址</h1><span><b>离线省&nbsp;测试路1号 &amp; 2楼</b><i>填写准确地址</i></span><div>编辑</div></li>
</ul>'''


def account_info(username: str = "offline-profile") -> dict:
    info = {"username": username, "register_date": "2026-01-01", "current_industry": "餐饮行业",
            "second_industry": "中餐", "account_address": "https://beta82.pospal.cn/Dashboard/Catering",
            "services": [("专业版", "未开通")], "trial_available": False, "trial_account": username}
    info.update(main.parse_account_profile(profile_html()))
    return info


class AccountProfileParserTests(unittest.TestCase):
    def test_all_fields_use_visible_values_without_hints_or_actions(self) -> None:
        values = main.parse_account_profile(profile_html())
        self.assertEqual(values, {
            "bound_mobile": "未绑定", "bound_email": "已绑定：offline&test@example.invalid",
            "store_name": "离线<测试>门店", "contact_phone": "00123456789",
            "profile_industry": "餐饮行业—中餐", "contact_address": "离线省 测试路1号 & 2楼"})
        for hint in ("编辑", "找回密码", "显示在小票", "hidden-address"):
            self.assertNotIn(hint, str(values))

    def test_missing_values_do_not_fabricate_unbound_status(self) -> None:
        values = main.parse_account_profile('<li><h1>绑定手机</h1><span></span></li><li><h1>未知</h1><span>ignore</span></li>')
        self.assertEqual(set(values), {key for key, _ in main.ACCOUNT_PROFILE_FIELDS})
        self.assertTrue(all(value == "" for value in values.values()))

    def test_masking_entities_and_nested_formatting_are_preserved(self) -> None:
        html = '<li><h1>绑定手机：</h1><span><b>已绑定：001****0000</b><script>private()</script><style>bad</style><i>hint</i></span></li>'
        self.assertEqual(main.parse_account_profile(html)["bound_mobile"], "已绑定：001****0000")
        self.assertEqual(main.parse_account_profile('<ul><li><div><h1>店铺名称</h1></div><span><b>A</b> &amp; B</span></li></ul>')["store_name"], "A & B")

    def test_basic_readback_uses_dynamic_shard_once_without_trial_lookup(self) -> None:
        client = main.PospalClient()
        self.addCleanup(client.session.close)
        client.INFO_URL = 'https://beta82.pospal.cn/Setting/Info'
        response = SimpleNamespace(content=profile_html().encode('utf-8'),
                                   url=client.INFO_URL, status_code=200)
        with patch.object(client, '_request', return_value=response) as request, \
                patch.object(client, 'get_trial_availability') as trial:
            info = client.get_basic_profile()
        request.assert_called_once_with('GET', client.INFO_URL)
        trial.assert_not_called()
        self.assertEqual(set(info), {key for key, _ in main.ACCOUNT_PROFILE_FIELDS})
        self.assertEqual(info['contact_phone'], '00123456789')

    def test_basic_readback_rejects_expired_login_and_unexpected_page(self) -> None:
        client = main.PospalClient()
        self.addCleanup(client.session.close)
        for url, status, html in (
            ('https://beta.pospal.cn/account/signin', 200, profile_html()),
            (client.INFO_URL, 403, profile_html()),
            (client.INFO_URL, 200, '<html>unrecognized</html>'),
        ):
            with self.subTest(url=url, status=status), patch.object(
                    client, '_request', return_value=SimpleNamespace(
                        content=html.encode('utf-8'), url=url, status_code=status)):
                with self.assertRaises(main.PospalError):
                    client.get_basic_profile()

    def test_get_info_reuses_current_shard_get_and_existing_trial_flow(self) -> None:
        client = main.PospalClient()
        self.addCleanup(client.session.close)
        client.account_origin = "https://beta82.pospal.cn"
        client.account_address = client.account_origin + "/Dashboard/Catering"
        client.INFO_URL = client.account_origin + "/Setting/Info"
        response = SimpleNamespace(content=('用户名：<b>offline-profile</b>注册时间：<b>2026-01-01</b>' + profile_html()).encode('utf-8'))
        with patch.object(client, "_request", return_value=response) as request, patch.object(client, "get_trial_availability", return_value={}) as trial:
            info = client.get_info()
        request.assert_called_once_with("GET", "https://beta82.pospal.cn/Setting/Info")
        trial.assert_called_once_with("offline-profile")
        self.assertEqual(info["store_name"], "离线<测试>门店")
        self.assertEqual(info["contact_phone"], "00123456789")
        self.assertEqual(info["account_address"], client.account_address)
        self.assertEqual(info["current_industry"], "餐饮行业")


class AccountProfileHiddenTkTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.reset_client)
        self.addCleanup(self.app.destroy)
        self.frame = self.app.main_frame

    def login(self, info: dict | None = None) -> None:
        with patch.object(self.frame, "_on_refresh_product_total"):
            self.frame._on_logged_in(info or account_info())

    def test_login_populates_six_fields_and_logout_clears_all(self) -> None:
        self.assertTrue(all(var.get() == "-" for var in self.frame.profile_vars.values()))
        self.login()
        for key, value in main.parse_account_profile(profile_html()).items():
            self.assertEqual(self.frame.profile_vars[key].get(), value)
        self.frame._on_logged_out()
        self.assertTrue(all(var.get() == "-" for var in self.frame.profile_vars.values()))
        self.assertEqual(self.frame._profile_copy_key, "")

    def test_account_switch_and_missing_fields_cannot_show_old_contacts(self) -> None:
        self.login()
        self.frame._on_logged_out()
        self.login({"username": "another-offline-account"})
        self.assertTrue(all(var.get() == "未读取" for var in self.frame.profile_vars.values()))

    def test_refresh_updates_values_and_failure_preserves_last_values(self) -> None:
        self.login()
        client = self.app.get_client()
        fresh = account_info()
        fresh.update(store_name="新的离线店名", contact_address="新的离线地址")
        with patch.object(client, "get_info", return_value=fresh), patch.object(self.app.async_runner, "submit") as submit, patch.object(self.frame, "_on_refresh_product_total"):
            self.frame._on_refresh()
            work, success, _ = submit.call_args.args
            success(work())
        self.assertEqual(self.frame.profile_vars["store_name"].get(), fresh["store_name"])
        with patch.object(self.app.async_runner, "submit") as submit:
            self.frame._on_refresh()
            submit.call_args.args[2](main.PospalError("offline timeout"))
        self.assertEqual(self.frame.profile_vars["store_name"].get(), fresh["store_name"])
        self.assertIn("上次数据", self.frame.status_var.get())

    def test_old_account_refresh_callback_does_not_restore_private_fields(self) -> None:
        self.login()
        with patch.object(self.app.async_runner, "submit") as submit:
            self.frame._on_refresh()
        old_success = submit.call_args.args[1]
        self.frame._on_logged_out()
        self.login({"username": "another-offline-account"})
        old_success(account_info())
        self.assertTrue(all(var.get() == "未读取" for var in self.frame.profile_vars.values()))

    def test_copy_menu_guards_logout_and_clipboard_failure_without_real_clipboard(self) -> None:
        self.login()
        event = SimpleNamespace(x_root=12, y_root=34)
        with patch.object(self.frame.profile_menu, "tk_popup") as popup, patch.object(self.frame.profile_menu, "grab_release"):
            self.frame._show_profile_menu(event, "contact_phone")
        popup.assert_called_once_with(12, 34)
        self.assertEqual(str(self.frame.profile_menu.entrycget(0, "state")), "normal")
        with patch.object(self.frame, "clipboard_clear") as clear, patch.object(self.frame, "clipboard_append") as append:
            self.frame.profile_menu.invoke(0)
            clear.assert_called_once_with()
            append.assert_called_once_with("00123456789")
            clear.reset_mock(); append.reset_mock()
            self.frame._on_logged_out()
            self.frame._copy_profile_value()
            clear.assert_not_called(); append.assert_not_called()
        self.login()
        self.frame._profile_copy_key = "bound_email"
        with patch.object(self.frame, "clipboard_clear", side_effect=main.tk.TclError("offline clipboard busy")):
            self.frame._copy_profile_value()
        self.assertEqual(self.frame.status_var.get(), "复制失败，请稍后重试")

    def test_missing_field_menu_is_disabled(self) -> None:
        self.login({"username": "offline-no-profile"})
        with patch.object(self.frame.profile_menu, "tk_popup"), patch.object(self.frame.profile_menu, "grab_release"):
            self.frame._show_profile_menu(SimpleNamespace(x_root=1, y_root=1), "store_name")
        self.assertEqual(str(self.frame.profile_menu.entrycget(0, "state")), "disabled")

    def test_profile_layout_is_beside_services_and_address_wraps(self) -> None:
        self.login()
        self.app.update_idletasks()
        self.assertEqual(self.frame.profile_frame.grid_info()["column"], 1)
        self.assertEqual(self.frame.tree.master.grid_info()["column"], 0)
        self.assertIs(self.frame.tree.master.master, self.frame.profile_frame.master)
        self.assertEqual(len(self.frame.profile_labels), 6)
        label = self.frame.profile_labels["contact_address"]
        label.event_generate("<Configure>", width=280, height=24)
        self.assertEqual(int(label.cget("wraplength")), 280)
        self.assertTrue(self.frame.cfg_frame.winfo_manager())
        self.assertFalse(self.app.winfo_ismapped())


if __name__ == "__main__":
    unittest.main()
