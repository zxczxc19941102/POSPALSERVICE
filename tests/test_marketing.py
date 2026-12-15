"""Offline tests for account-scoped marketing pages and native workspace wiring."""
from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import main
from marketing import MarketingPageUnavailable, PAGES, check_page_access


class MarketingAccessTests(unittest.TestCase):
    def _client(self, *, status: int = 200, path: str | None = None, body: str = "<html>ok</html>"):
        client = SimpleNamespace(account_origin="https://beta64.pospal.cn")
        endpoint = path or PAGES["custom_code"][1]
        client._request = Mock(return_value=SimpleNamespace(
            status_code=status,
            url=client.account_origin + endpoint,
            content=body.encode("utf-8"),
        ))
        return client

    def test_all_official_paths_are_account_relative(self) -> None:
        self.assertEqual(len(PAGES), 7)
        self.assertEqual(PAGES["pass"][1], "/PassProduct/Manage")
        self.assertEqual(PAGES["custom_code"][1], "/Promotion/CouponCustomCodeCategoryManage")

    def test_check_uses_dynamic_logged_in_origin_and_read_only_get(self) -> None:
        client = self._client()
        client.account_origin = "https://beta93.pospal.cn"
        client._request.return_value.url = client.account_origin + PAGES["custom_code"][1]
        client._request.side_effect = [
            SimpleNamespace(status_code=200, url=client.account_origin + PAGES["custom_code"][1], content=b"<html>ok</html>"),
            SimpleNamespace(status_code=200, url=client.account_origin + "/Promotion/LoadCustomCodeCategoryList", content=b"{\"successed\":true,\"categoryGroupList\":[]}"),
        ]
        self.assertEqual(check_page_access(client, "custom_code"), "通用券码管理")
        self.assertEqual(client._request.call_args_list[0].args, ("GET", "https://beta93.pospal.cn/Promotion/CouponCustomCodeCategoryManage"))
        self.assertEqual(client._request.call_args_list[1].args, ("POST", "https://beta93.pospal.cn/Promotion/LoadCustomCodeCategoryList"))
        self.assertEqual(client._request.call_args_list[1].kwargs, {"data": {}})

    def test_custom_code_unauthorized_is_reported_as_not_enabled(self) -> None:
        client = self._client(status=403)
        with self.assertRaisesRegex(MarketingPageUnavailable, "未开通"):
            check_page_access(client, "custom_code")

    def test_permission_denial_in_visible_page_text_is_detected(self) -> None:
        client = self._client(body="<script>var message='无权访问';</script><div>该账号未开通</div>")
        with self.assertRaisesRegex(MarketingPageUnavailable, "未开通"):
            check_page_access(client, "custom_code")

    def test_custom_code_api_false_marks_account_not_enabled(self) -> None:
        client = self._client()
        client._request.side_effect = [
            SimpleNamespace(status_code=200, url=client.account_origin + PAGES["custom_code"][1], content=b"<html>ok</html>"),
            SimpleNamespace(status_code=200, url=client.account_origin + "/Promotion/LoadCustomCodeCategoryList", content=b"{\"successed\":false}"),
        ]
        with self.assertRaisesRegex(MarketingPageUnavailable, "未开通"):
            check_page_access(client, "custom_code")

    def test_login_redirect_does_not_open_marketing_window(self) -> None:
        client = self._client(path="/account/signin")
        with self.assertRaisesRegex(MarketingPageUnavailable, "重新登录"):
            check_page_access(client, "custom_code")

    def test_reject_unknown_marketing_kind_and_untrusted_origin(self) -> None:
        client = self._client()
        with self.assertRaisesRegex(ValueError, "未知"):
            check_page_access(client, "unknown")
        client.account_origin = "https://beta64.pospal.cn.attacker.example"
        with self.assertRaisesRegex(ValueError, "后台地址"):
            check_page_access(client, "custom_code")


class MarketingWorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.addCleanup(self.app.reset_client)
        self.frame = self.app.main_frame
        self.pending = []
        self.app.async_runner.submit = lambda work, good=None, bad=None: self.pending.append((work, good, bad))
        self.app.username = "offline-user"
        self.frame._logged_in = True
        self.frame._global_stopped = False
        self.frame.info["username"] = "offline-user"
        self.client = main.PospalClient()
        self.client.account_origin = "https://beta64.pospal.cn"
        self.client.UA = "test-user-agent"
        self.client.session.cookies.set("session", "secret", domain="beta64.pospal.cn", path="/")
        self.app._client = self.client

    def test_seven_subtabs_and_current_module_caption(self) -> None:
        self.assertEqual(len(self.frame.marketing_pane.tabs()), 7)
        self.frame.catalog_pane.select(self.frame.marketing_pane.master)
        self.app.update()
        self.assertEqual(self.frame.current_module_var.get(), "当前模块：营销")

    def test_custom_code_queries_native_results_in_worker(self) -> None:
        self.app.async_runner.submit_progress = lambda work, good, bad, progress: self.pending.append(
            (lambda: work(progress), good, bad))
        self.client._request = Mock(side_effect=[
            SimpleNamespace(status_code=200, url="https://beta64.pospal.cn/Promotion/CouponCustomCodeCategoryManage", content=b"<html>allowed</html>"),
            SimpleNamespace(status_code=200, url="https://beta64.pospal.cn/Promotion/LoadCustomCodeCategoryList", content=b'{"successed":true,"categoryGroupList":[]}'),
        ])
        with patch("mobile_verification.MobileVerification.run") as browser:
            self.frame._open_marketing_page("custom_code")
            self.assertEqual(len(self.pending), 1)
            work, done, _error = self.pending.pop()
            result = work()
            done(result)
            browser.assert_not_called()
        self.assertEqual(result.total, 0)
        self.assertEqual(self.frame._marketing_workers, {})
        self.assertIn("\u672a\u67e5\u8be2\u5230\u7b26\u5408\u6761\u4ef6\u7684\u8bb0\u5f55",
                      self.frame._marketing_status["custom_code"].get())

    def test_opening_each_requested_marketing_tab_triggers_one_default_query(self) -> None:
        expected = {"pass", "coupon", "prepaid", "shopping", "privilege", "gift"}
        self.assertEqual(self.frame._marketing_auto_query_kinds, expected)
        calls = []
        self.frame._query_marketing = lambda kind: calls.append(kind)
        for kind in expected:
            page = next(path for path, mapped in self.frame._marketing_tab_kinds.items() if mapped == kind)
            self.frame.marketing_pane.select(page)
            self.frame._marketing_tab_changed()
        self.assertCountEqual(calls, expected)
        self.assertEqual(len(calls), len(expected))

    def test_marketing_tab_auto_query_respects_login_and_global_stop(self) -> None:
        calls = []
        self.frame._query_marketing = lambda kind: calls.append(kind)
        self.frame.marketing_pane.select(next(path for path, kind in self.frame._marketing_tab_kinds.items() if kind == "gift"))
        self.frame._global_stopped = True
        self.frame._marketing_tab_changed()
        self.assertFalse(calls)
        self.frame._global_stopped = False
        self.frame._logged_in = False
        self.frame._marketing_tab_changed()
        self.assertFalse(calls)

    def test_global_stop_cancels_open_marketing_worker(self) -> None:
        worker = Mock()
        self.frame._marketing_workers["gift"] = worker
        self.frame._marketing_tokens["gift"] = object()
        self.frame._stop_marketing_pages()
        worker.cancel.assert_called_once_with()
        self.assertEqual(self.frame._marketing_workers, {})
        self.assertEqual(self.frame._marketing_tokens, {})
        self.assertEqual(self.frame._marketing_status["gift"].get(), "后台操作已停止")


if __name__ == "__main__":
    unittest.main()
