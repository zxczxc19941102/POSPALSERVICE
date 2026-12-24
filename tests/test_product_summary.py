# -*- coding: utf-8 -*-
"""Fast summary, pagination, account isolation and nonblocking catalogue rendering."""
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

import requests
import main


def response(payload: object, *, html: bool = False) -> requests.Response:
    """Build an in-memory response; no live credentials or requests are used."""
    result = requests.Response()
    result.status_code = 200
    result.headers["Content-Type"] = "text/html" if html else "application/json"
    result._content = (str(payload) if html else json.dumps(payload)).encode("utf-8")
    return result


def info(username: str = "offline-demo") -> dict:
    """A marked offline account state for hidden controls only."""
    return {"username": username, "account_address": "https://beta59.pospal.cn", "services": [],
            "trial_available": False, "trial_reason": "离线测试"}


class ProductSummaryClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = main.PospalClient()
        self.client.account_origin = "https://beta59.pospal.cn"
        self.client.INFO_URL = self.client.account_origin + "/Setting/Info"
        self.addCleanup(self.client.session.close)

    def mock_count(self, value: object = 10565) -> Mock:
        request = Mock(side_effect=[response('<input id="hf_storeId" value="42">', html=True),
                                   response({"successed": True, "totalRecord": value})])
        self.client._request = request
        return request

    def test_large_count_only_requests_manage_and_summary_on_dynamic_host(self) -> None:
        request = self.mock_count()
        self.assertEqual(self.client.get_product_count(), 10565)
        self.assertEqual(request.call_count, 2)
        self.assertEqual([call.args[:2] for call in request.call_args_list], [
            ("GET", "https://beta59.pospal.cn/Product/Manage"),
            ("POST", "https://beta59.pospal.cn/Product/LoadProductSummary")])
        payload = request.call_args.kwargs["data"]
        self.assertEqual(payload["userId"], "42")
        self.assertEqual(payload["keyword"], "")
        self.assertEqual(payload["enable"], "1")
        self.assertEqual(payload["groupBySpu"], "false")
        self.assertNotIn("pageIndex", payload)
        self.assertEqual(request.call_args.kwargs["headers"]["Referer"],
                         "https://beta59.pospal.cn/Product/Manage")

    def test_zero_is_valid_and_does_not_fetch_pages(self) -> None:
        request = self.mock_count(0)
        self.assertEqual(self.client.get_product_count(), 0)
        self.assertEqual(request.call_count, 2)

    def test_bad_total_is_not_reported_as_zero(self) -> None:
        for value in (None, True, -1, 1.5, "many", "", "1e4", [], {}):
            with self.subTest(value=value):
                self.mock_count(value)
                with self.assertRaises(main.ParseError):
                    self.client.get_product_count()
        self.mock_count("10565")
        self.assertEqual(self.client.get_product_count(), 10565)

    def test_login_expiry_does_not_retry_or_fetch_products(self) -> None:
        self.client._request = Mock(return_value=response('<form action="/account/signin"></form>', html=True))
        with self.assertRaises(main.PospalError):
            self.client.get_product_count()
        self.assertEqual(self.client._request.call_count, 1)

    def test_summary_failure_and_timeout_propagate_once(self) -> None:
        for failure in (response({"successed": False, "msg": "请重新登录"}), main.PospalError("网络超时")):
            self.client._request = Mock(side_effect=[
                response('<input id="hf_storeId" value="42">', html=True), failure])
            with self.assertRaises(main.PospalError):
                self.client.get_product_count()
            self.assertEqual(self.client._request.call_count, 2)

    def test_full_load_still_requests_every_page_and_reports_count_before_page_one(self) -> None:
        row = ('<table><tr><th data="name">名称</th><th data="barcode">条码</th></tr>'
               '<tr><td>离线商品</td><td>0001</td></tr></table>')
        self.client._request = Mock(side_effect=[
            response('<input id="hf_storeId" value="42">', html=True),
            response({"successed": True, "totalRecord": 201}),
            *[response({"successed": True, "contentView": row}) for _ in range(3)]])
        progress = []
        with patch.object(main.time, "sleep"):
            rows = self.client.get_products(progress.append)
        calls = self.client._request.call_args_list
        self.assertEqual([call.kwargs["data"]["pageIndex"] for call in calls[2:]], ["1", "2", "3"])
        self.assertEqual([event["page"] for event in progress], [0, 1, 2, 3])
        self.assertEqual(progress[0]["total"], 201)
        self.assertEqual(progress[-1]["loaded"], 3)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["barcode"], "0001")
        self.assertEqual(calls[1].kwargs["data"]["enable"], "1")


class ProductSummaryHiddenTkTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.frame = self.app.main_frame
        self.client = Mock(spec=main.PospalClient)
        self.client.get_product_summary.return_value = {"total": 10565, "stock_total": "725", "buy_total": "183.66", "sell_total": "7177.50"}
        self.app._client = self.client
        self.app.username = "offline-demo"
        self.pending = []
        self.app.async_runner.submit = lambda *args: self.pending.append(args)

    def login(self, username: str = "offline-demo") -> None:
        self.frame._on_logged_in(info(username))

    def complete(self, task=None) -> None:
        work, success, failure = task or self.pending[-1]
        try:
            result = work()
        except Exception as exc:
            failure(exc)
        else:
            success(result)

    def pump(self, predicate, timeout: float = 5) -> None:
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.update()
            threading.Event().wait(0.005)
        self.assertTrue(predicate(), "hidden event loop timed out")
        self.assertFalse(self.app.winfo_ismapped())

    def test_login_automatically_counts_without_loading_products(self) -> None:
        self.login()
        self.assertEqual(len(self.pending), 1)
        self.assertIn("读取中", self.frame.product_total_var.get())
        self.complete()
        self.assertIn("10565", self.frame.product_total_var.get())
        self.assertEqual("商品资料", self.frame.catalog_pane.tab(self.frame.product_panel, "text"))
        self.assertEqual(self.frame._products, [])
        self.assertEqual(self.frame.product_tree.get_children(), ())
        self.client.get_products.assert_not_called()
        self.client.get_customers.assert_not_called()

    def test_count_click_deduplicates_and_retry_recovers_failure(self) -> None:
        self.login()
        self.frame._on_refresh_product_total()
        self.assertEqual(len(self.pending), 1)
        self.assertEqual(str(self.frame.product_count_btn.cget("state")), "disabled")
        self.client.get_product_summary.side_effect = main.PospalError("网络超时")
        self.complete()
        self.assertIn("网络超时", self.frame.product_total_var.get())
        self.assertIsNone(self.frame._product_total)
        self.assertEqual(str(self.frame.product_fetch_btn.cget("state")), "normal")
        self.assertEqual(str(self.frame.customer_fetch_btn.cget("state")), "normal")
        self.assertEqual(str(self.frame.promotion_fetch_btn.cget("state")), "normal")
        self.client.get_product_summary.side_effect = None
        self.frame.product_count_btn.invoke()
        self.complete()
        self.assertEqual(self.frame._product_total, 10565)

    def test_refresh_failure_marks_previous_total_as_stale(self) -> None:
        self.login()
        self.complete()
        self.frame.product_count_btn.invoke()
        self.client.get_product_summary.side_effect = main.PospalError("请重新登录")
        self.complete()
        self.assertIn("上次共 10565", self.frame.product_total_var.get())
        self.assertIn("请重新登录", self.frame.product_total_var.get())

    def test_old_success_and_error_cannot_cross_logout_or_relogin(self) -> None:
        self.login()
        old = self.pending[-1]
        self.frame._on_logged_out()
        old[1]({"total": 99999, "stock_total": "99999", "buy_total": "99999", "sell_total": "99999"})
        old[2](main.PospalError("old failure"))
        self.assertIsNone(self.frame._product_total)
        self.assertIn("请先登录", self.frame.product_total_var.get())
        self.login()  # Even the same username gets a new generation.
        old[1]({"total": 99999, "stock_total": "99999", "buy_total": "99999", "sell_total": "99999"})
        old[2](main.PospalError("old failure"))
        self.assertIn("读取中", self.frame.product_total_var.get())
        self.complete()
        self.assertEqual(self.frame._product_total, 10565)

    def test_replaced_session_rejects_count_and_full_load_supersedes_older_count(self) -> None:
        self.login()
        old = self.pending[-1]
        self.app._client = Mock(spec=main.PospalClient)
        old[1]({"total": 99999, "stock_total": "99999", "buy_total": "99999", "sell_total": "99999"})
        self.assertIsNone(self.frame._product_total)
        self.app._client = self.client
        tasks = []
        self.app.async_runner.submit_progress = lambda *args: tasks.append(args)
        self.frame._on_fetch_catalog("products")
        old[1]({"total": 99999, "stock_total": "99999", "buy_total": "99999", "sell_total": "99999"})
        tasks[-1][3]({"page": 0, "pages": 106, "total": 10565, "loaded": 0})
        self.assertEqual(self.frame._product_total, 10565)
        self.frame._on_fetch_catalog("products")
        self.assertEqual(len(tasks), 1)
        tasks[-1][2](main.PospalError("网络超时"))
        self.assertIn("读取失败", self.frame.product_progress_var.get())
        self.assertEqual(str(self.frame.product_fetch_btn.cget("state")), "normal")

    def test_stop_cancels_initial_poll_before_first_event(self) -> None:
        poll_id = self.app.async_runner._after_id
        self.assertIn(poll_id, self.app.tk.call("after", "info"))
        self.app.async_runner.stop()
        self.assertNotIn(poll_id, self.app.tk.call("after", "info"))

    def test_catalog_tabs_and_scrollbars_remain_independent(self) -> None:
        self.assertEqual(len(self.frame.catalog_pane.tabs()), 7)
        self.assertIsInstance(self.frame.catalog_pane, main.ttk.Notebook)
        commands = [tree.cget("yscrollcommand") for tree in
                    (self.frame.product_tree, self.frame.customer_tree, self.frame.promotion_tree)]
        self.assertEqual(len(set(commands)), 3)
        self.assertEqual(self.frame.product_tree.grid_info()["row"], 2)
        self.assertEqual(self.frame.product_tree.master.grid_slaves(row=2, column=1)[0].winfo_class(), "TScrollbar")

    def test_ten_thousand_rows_render_in_batches_and_search_is_local(self) -> None:
        self.login()
        self.complete()
        self.frame._products = [{"barcode": "%08d" % index, "name": "康师傅冰红茶", "pinyin": "ksfbhc"}
                                for index in range(10565)]
        self.frame._render_products()
        initial_rows = len(self.frame.product_tree.get_children())
        self.assertGreater(initial_rows, 0)
        self.assertLessEqual(initial_rows, 200)
        heartbeat_times = []
        def heartbeat():
            heartbeat_times.append(time.monotonic())
            if self.frame._product_render_after is not None:
                self.app.after(10, heartbeat)
        self.app.after(0, heartbeat)
        self.pump(lambda: self.frame._product_render_after is None, timeout=20)
        self.assertGreater(len(heartbeat_times), 5)
        self.assertLess(max(b - a for a, b in zip(heartbeat_times, heartbeat_times[1:])), 0.16)
        self.assertEqual(len(self.frame.product_tree.get_children()), 10565)
        self.frame.product_search_var.set("KSF")
        self.frame._render_products()
        self.pump(lambda: self.frame._product_render_after is None, timeout=20)
        self.assertEqual(len(self.frame.product_tree.get_children()), 10565)
        self.frame.product_search_var.set("00010564")
        self.pump(lambda: self.frame._product_search_after is None and self.frame._product_render_after is None)
        self.assertEqual(len(self.frame.product_tree.get_children()), 1)
        self.frame.product_search_var.set("not-found")
        self.frame._render_products()
        self.pump(lambda: self.frame._product_render_after is None, timeout=20)
        self.assertEqual(self.frame.product_tree.get_children(), ())
        self.assertIn("未找到", self.frame.product_progress_var.get())
        self.client.get_products.assert_not_called()
        self.assertEqual(self.client.get_product_summary.call_count, 1)

    def test_queued_render_cannot_repopulate_after_logout(self) -> None:
        self.login()
        self.complete()
        self.frame._products = [{"name": "offline", "barcode": str(index)} for index in range(1000)]
        self.frame._render_products()
        self.frame._on_logged_out()
        self.app.update()
        self.assertEqual(self.frame.product_tree.get_children(), ())
        self.assertIsNone(self.frame._product_render_after)
        self.assertEqual(self.frame._products, [])

    def test_real_runner_reads_in_worker_and_delivers_count_to_main_thread(self) -> None:
        self.app.async_runner.submit = main.AsyncRunner.submit.__get__(self.app.async_runner)
        entered, release = threading.Event(), threading.Event()
        threads = []
        def work() -> dict:
            threads.append(threading.get_ident())
            entered.set()
            if not release.wait(2):
                raise RuntimeError("test release timed out")
            return {"total": 0, "stock_total": "0", "buy_total": "0.00", "sell_total": "0.00"}
        self.client.get_product_summary.side_effect = work
        self.login()
        self.assertTrue(entered.wait(1))
        self.assertNotEqual(threads[0], threading.get_ident())
        heartbeat = []
        self.app.after(0, lambda: heartbeat.append(True))
        self.app.update()
        self.assertTrue(heartbeat)
        release.set()
        self.pump(lambda: self.frame._product_total_token is None)
        self.assertEqual(self.frame._product_total, 0)
        self.assertIn("共 0 种", self.frame.product_total_var.get())


if __name__ == "__main__":
    unittest.main()
