"""Read-only marketing contracts, real Tk integration and slow-I/O regression."""
from __future__ import annotations

import json
import os
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import main
from marketing import MarketingPageUnavailable, PAGES
from marketing_query import (COUPON_SUMMARY, ENDPOINTS, MarketingQuery, MarketingReader,
                             parse_marketing_table)
from report_table_ui import EMPTY_REPORT_TEXT
from reports import ReportPage, ReportRow

PAGE = '''<input id="hf_storeId" value="123"><script>
var storeOptions = [{"text":"测试门店","value":"123"},{"text":"分店","value":"456"}];
var promotionCouponTypeOptions = [{"text":"全场抵现券","value":"10"}];</script>'''
HEADER = '<thead><tr><th>序号</th><th>操作<i class="help-tip-right">说明</i></th><th>名称</th><th>金额</th></tr></thead>'
TABLE = HEADER + '<tbody><tr data="100"><td>1</td><td>编辑</td><td>测试</td><td>0.00</td></tr></tbody>'
EMPTY = HEADER + '<tbody><tr class="noRecord"><td colspan="4">未查询到符合条件的记录</td></tr></tbody>'


def client_for(payload: dict | None = None) -> SimpleNamespace:
    """Build only synthetic, account-relative HTTP responses."""
    client = SimpleNamespace(account_origin="https://beta93.pospal.cn", _raise_if_cancelled=Mock())

    def request(method: str, url: str, **kwargs: object) -> SimpleNamespace:
        if method == "GET":
            content = PAGE.encode("utf-8")
        else:
            data = payload or {"successed": True, "view": TABLE, "contentView": TABLE,
                               "totalRecord": 1, "categoryGroupList": []}
            content = json.dumps(data, ensure_ascii=False).encode("utf-8")
        return SimpleNamespace(status_code=200, url=url, content=content)

    client._request = Mock(side_effect=request)
    return client


class MarketingQueryContractTests(unittest.TestCase):
    def test_all_seven_use_real_read_endpoints_and_dynamic_origin(self) -> None:
        for kind in PAGES:
            with self.subTest(kind=kind):
                client = client_for()
                result = MarketingReader(client).query(kind, MarketingQuery())
                paths = [call.args[1] for call in client._request.call_args_list]
                self.assertEqual(paths[0], client.account_origin + PAGES[kind][1])
                self.assertIn(client.account_origin + ENDPOINTS[kind], paths)
                self.assertTrue(all(url.startswith(client.account_origin + "/") for url in paths))
                self.assertTrue(result.complete or kind == "coupon")
                self.assertFalse(any(word in url for word in ("Save", "Delete", "Produce", "Update") for url in paths))

    def test_correct_pass_gift_shopping_and_prepaid_criteria(self) -> None:
        cases = [
            ("pass", MarketingQuery(keyword="年卡", status="2"), {"userId": "123", "keyword": "年卡", "categorysJson": "[]", "isPastDue": 1}),
            ("pass", MarketingQuery(status="0"), {"userId": "123", "keyword": "", "categorysJson": "[]", "isAllowSale": "0"}),
            ("shopping", MarketingQuery(status="-1"), {"userId": "123", "allowSell": "-1"}),
            ("gift", MarketingQuery(keyword="礼包"), {"userId": "123", "keyword": "礼包"}),
            ("prepaid", MarketingQuery(begin="2026-01-01", end="2026-01-31", card_number="00001"),
             {"userId": "123", "beginDate": "2026-01-01", "endDate": "2026-01-31", "cardNumber": "00001", "keyword": ""}),
        ]
        for kind, query, expected in cases:
            with self.subTest(kind=kind, query=query):
                client = client_for()
                MarketingReader(client).query(kind, query)
                self.assertEqual(client._request.call_args.kwargs["data"], expected)

    def test_coupon_page_two_preserves_criteria_and_uses_one_based_paging(self) -> None:
        client = client_for({"successed": True, "totalRecord": 51, "contentView": TABLE,
                             "summaryView": "<span>共 51 条记录</span>"})
        result = MarketingReader(client).query("coupon", MarketingQuery(store="456", keyword="春", status="1", coupon_type="10"), 2)
        data = client._request.call_args.kwargs["data"]
        self.assertEqual(data["pageIndex"], 2)
        self.assertEqual(data["pageSize"], 50)
        self.assertEqual(data["userIds[]"], ["456"])
        self.assertEqual(data["keyword"], "春")
        self.assertEqual(data["status"], "1")
        self.assertEqual(data["promotionCouponType"], "10")
        self.assertEqual((result.page, result.total, result.complete), (2, 51, False))

    def test_empty_coupon_uses_summary_content_without_extra_request(self) -> None:
        client = client_for({"successed": True, "totalRecord": 0, "contentView": EMPTY})
        result = MarketingReader(client).query("coupon", MarketingQuery())
        self.assertEqual(result.rows, [])
        self.assertEqual(client._request.call_count, 2)
        self.assertTrue(client._request.call_args.args[1].endswith(COUPON_SUMMARY))
        self.assertNotIn("userIds[]", client._request.call_args.kwargs["data"])

    def test_bad_totals_and_inconsistent_pages_never_claim_completion(self) -> None:
        for total in (None, True, -1, 1.5, "1.0"):
            with self.subTest(total=total):
                with self.assertRaises(MarketingPageUnavailable):
                    MarketingReader(client_for({"successed": True, "totalRecord": total})).query("coupon", MarketingQuery())
        with self.assertRaisesRegex(MarketingPageUnavailable, "不一致"):
            MarketingReader(client_for({"successed": True, "totalRecord": 8, "contentView": EMPTY})).query("coupon", MarketingQuery())

    def test_custom_codes_preserve_leading_zeroes_and_empty_groups(self) -> None:
        client = client_for({"successed": True, "categoryGroupList": [
            {"name": "默认分类", "PromotionCouponList": []},
            {"name": "测试分类", "PromotionCouponList": [{"customCode": "000012", "name": "Tea券"}]},
        ]})
        reader = MarketingReader(client)
        result = reader.query("custom_code", MarketingQuery())
        self.assertEqual((len(result.rows), result.total), (2, 1))
        self.assertEqual(result.rows[1].values, ("测试分类", "000012", "Tea券", ""))
        result = reader.query("custom_code", MarketingQuery(keyword="TEA"))
        self.assertEqual((len(result.rows), result.total), (1, 1))
        self.assertEqual(reader.query("custom_code", MarketingQuery(keyword="不存在")).rows, [])

    def test_access_failures_and_html_session_expiry_do_not_become_empty_results(self) -> None:
        for status, final, body, message in (
            (403, "/Promotion/LoadCustomCodeCategoryList", b'{}', "未开通"),
            (200, "/Account/Signin", b'<html>signin</html>', "重新登录"),
            (200, "/Promotion/LoadCustomCodeCategoryList", b'<html>error</html>', "有效"),
            (200, "/Promotion/LoadCustomCodeCategoryList", b'{"successed":false}', "未开通"),
        ):
            with self.subTest(status=status, final=final, body=body):
                client = client_for()
                reader = MarketingReader(client)
                reader.context("custom_code")
                client._request.side_effect = None
                client._request.return_value = SimpleNamespace(status_code=status, url=client.account_origin + final, content=body)
                with self.assertRaisesRegex(MarketingPageUnavailable, message):
                    reader.query("custom_code", MarketingQuery())

    def test_validations_and_write_allowlist_fail_before_network(self) -> None:
        client = client_for()
        reader = MarketingReader(client)
        for query in (MarketingQuery(begin="bad"), MarketingQuery(begin="2026-02-02", end="2026-01-01")):
            with self.assertRaises(MarketingPageUnavailable):
                reader.query("prepaid", query)
        for page in (0, True, 1.2):
            with self.assertRaises(MarketingPageUnavailable):
                reader.query("coupon", MarketingQuery(), page)
        with self.assertRaises(ValueError):
            reader._post("gift", "/GiftPackage/Delete", {})
        client._request.assert_not_called()
        with self.assertRaisesRegex(MarketingPageUnavailable, "范围"):
            reader.query("pass", MarketingQuery(store="999"))

    def test_queued_tab_event_after_account_widgets_destroyed_is_ignored(self) -> None:
        from reports_ui import ReportsPanelMixin
        fake = SimpleNamespace(account_details=Mock(), catalog_pane=Mock())
        fake.account_details.winfo_exists.return_value = False
        ReportsPanelMixin._report_tab_changed(fake)
        fake.catalog_pane.select.assert_not_called()

    def test_cancel_event_is_checked_before_read_and_after_response(self) -> None:
        client = client_for()
        reader = MarketingReader(client)
        reader.context("gift")
        client._raise_if_cancelled.side_effect = main.OperationCancelled
        with self.assertRaises(main.OperationCancelled):
            reader.query("gift", MarketingQuery())
        self.assertEqual(client._request.call_count, 1)


class MarketingPresentationTests(unittest.TestCase):
    def test_real_columns_keep_operations_but_hide_tips_and_duplicate_hover_text(self) -> None:
        table = HEADER + '''<tbody><tr data="1"><td>1</td><td>编辑 删除</td><td>
          <div>测试<br>第二行</div><div class="allText">不可重复</div></td><td>0.00</td></tr></tbody>'''
        result = parse_marketing_table(table)
        self.assertEqual(result.columns, ("序号", "操作", "名称", "金额"))
        self.assertEqual(result.rows[0].display_values, ("1", "", "测试\n第二行", "0.00"))

    def test_empty_rows_are_not_fabricated(self) -> None:
        result = parse_marketing_table(EMPTY)
        self.assertEqual(result.rows, [])
        self.assertEqual(result.total, 0)
        with self.assertRaises(MarketingPageUnavailable):
            parse_marketing_table("<html>changed</html>")

    def test_gift_continuation_is_merged_not_counted_as_new_package(self) -> None:
        html = HEADER + '''<tbody><tr data="1"><td>1</td><td>编辑</td><td>礼包A</td><td>余额 X10元</td></tr>
        <tr data="1"><td colspan="3"></td><td>积分 X10分</td></tr></tbody>'''
        result = parse_marketing_table(html)
        self.assertEqual(result.total, 1)
        self.assertEqual(result.rows[0].display_values[-1], "余额 X10元\n积分 X10分")

    def test_rowspan_data_stays_in_correct_columns(self) -> None:
        html = HEADER + '''<tbody><tr data="1"><td rowspan="2">1</td><td rowspan="2">编辑</td><td>A</td><td>10</td></tr>
        <tr data="1"><td>B</td><td>20</td></tr></tbody>'''
        result = parse_marketing_table(html)
        self.assertEqual(result.rows[1].values, ("1", "-", "B", "20"))


class MarketingNativeTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.addCleanup(self.app.reset_client)
        self.frame = self.app.main_frame
        self.app.username = "synthetic-user"
        self.frame.info["username"] = "synthetic-user"
        self.frame._logged_in = True
        self.frame._global_stopped = False
        self.client = client_for()
        self.app.get_client = lambda: self.client
        self.pending: list[tuple] = []
        self.real_submit = self.app.async_runner.submit_progress
        self.app.async_runner.submit_progress = lambda work, good, bad, progress: self.pending.append((work, good, bad, progress))

    def drain(self, predicate=lambda: True, timeout: float = 8) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.update()
            if predicate() and not self.frame._marketing_jobs:
                return
            time.sleep(.002)
        self.fail("marketing query/render did not finish")

    def complete_pending(self) -> None:
        work, good, bad, progress = self.pending.pop()
        try:
            result = work(progress)
        except Exception as exc:
            bad(exc)
        else:
            good(result)
        self.drain()

    def test_seven_queries_render_inside_native_panels_no_browser(self) -> None:
        with patch("mobile_verification.MobileVerification.run") as browser:
            for kind in PAGES:
                with self.subTest(kind=kind):
                    self.frame._query_marketing(kind)
                    self.complete_pending()
                    self.assertFalse(self.frame._marketing_tokens)
                    self.assertEqual(str(self.frame._marketing_widgets[kind]["button"]["state"]), "normal")
            browser.assert_not_called()
        self.assertEqual(self.frame._marketing_widgets["gift"]["tree"].item("0", "values"), ("1", "", "测试", "0.00"))

    def test_not_logged_in_and_repeated_clicks_do_not_request_io(self) -> None:
        self.frame._logged_in = False
        self.frame._query_marketing("gift")
        self.assertEqual(self.pending, [])
        self.frame._logged_in = True
        self.frame._query_marketing("gift")
        self.frame._query_marketing("gift")
        self.assertEqual(len(self.pending), 1)
        self.client._request.assert_not_called()

    def test_failure_clears_old_records_and_masks_network_details(self) -> None:
        self.frame._query_marketing("gift")
        self.complete_pending()
        self.frame._query_marketing("gift")
        self.assertEqual(self.frame._marketing_widgets["gift"]["tree"].get_children(), ())
        self.pending.pop()[2](RuntimeError("private-token-and-url"))
        self.assertNotIn("private-token", self.frame._marketing_status["gift"].get())
        self.assertEqual(self.frame._marketing_states["gift"], {})

    def test_empty_message_matches_backend_and_not_permission_errors(self) -> None:
        self.client = client_for({"successed": True, "view": EMPTY})
        self.frame._query_marketing("gift")
        self.complete_pending()
        tree = self.frame._marketing_widgets["gift"]["tree"]
        self.assertEqual(tree._empty, EMPTY_REPORT_TEXT)
        self.assertEqual(tree.get_children(), ())
        self.assertIn(EMPTY_REPORT_TEXT, self.frame._marketing_status["gift"].get())

    def test_pagination_including_page_one_uses_frozen_query(self) -> None:
        self.client = client_for({"successed": True, "totalRecord": 51, "contentView": TABLE})
        widgets = self.frame._marketing_widgets["coupon"]
        widgets["filters"]["keyword"].set("原条件")
        self.frame._query_marketing("coupon")
        self.complete_pending()
        widgets["filters"]["keyword"].set("新条件")
        widgets["page_size"].set("100")
        for delta, page in ((1, 2), (-1, 1)):
            self.frame._turn_marketing(delta)
            self.complete_pending()
            self.assertEqual(self.client._request.call_args.kwargs["data"]["keyword"], "原条件")
            self.assertEqual(self.frame._marketing_states["coupon"]["result"].page, page)
            self.assertEqual(self.frame._marketing_states["coupon"]["result"].page_size, 50)
        self.assertEqual(widgets["filters"]["keyword"].get(), "新条件")

    def test_stop_and_account_switch_ignore_delayed_results_and_clear_sensitive_rows(self) -> None:
        for action in (self.frame._stop_marketing_pages, self.frame._clear_marketing_data):
            self.frame._query_marketing("gift")
            work, good, bad, progress = self.pending.pop()
            result = work(progress)
            action()
            good(result)
            bad(RuntimeError("late"))
            self.assertEqual(self.frame._marketing_widgets["gift"]["tree"].get_children(), ())
            self.assertEqual(str(self.frame._marketing_widgets["gift"]["button"]["state"]), "normal")
        self.assertEqual(self.frame._marketing_states["gift"], {})
        self.assertEqual(len(self.frame._marketing_widgets["gift"]["choices"]["store"]), 1)

    def test_minimum_window_keeps_marketing_filters_and_query_buttons_visible(self) -> None:
        if not os.environ.get("POSPAL_TEST_DESKTOP"):
            self.skipTest("mapped-window checks require the isolated desktop runner")
        self.app.deiconify()
        self.app.geometry("960x800")
        self.frame.pack_forget()
        self.frame.place(x=0, y=0, width=960, height=800)
        self.frame.catalog_pane.select(self.frame.marketing_pane.master)
        for index, kind in enumerate(PAGES):
            self.frame.marketing_pane.select(index)
            self.app.update()
            button = self.frame._marketing_widgets[kind]["button"]
            toolbar = button.master
            self.assertTrue(button.winfo_ismapped(), kind)
            self.assertGreater(button.winfo_width(), 30, kind)
            self.assertLessEqual(button.winfo_x() + button.winfo_width(), toolbar.winfo_width(), kind)
            self.assertGreater(self.frame._marketing_widgets[kind]["tree"].winfo_height(), 60, kind)

    def test_slow_network_does_not_block_heartbeat_stop_or_other_module(self) -> None:
        self.app.async_runner.submit_progress = self.real_submit
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        main_thread = threading.get_ident()
        threads: list[int] = []
        base = self.client._request.side_effect

        def request(method: str, url: str, **kwargs: object) -> SimpleNamespace:
            threads.append(threading.get_ident())
            started.set()
            release.wait(2)
            try:
                return base(method, url, **kwargs)
            finally:
                finished.set()

        self.client._request.side_effect = request
        beat = threading.Event()
        self.app.after(20, beat.set)
        try:
            start = time.perf_counter()
            self.frame._query_marketing("gift")
            self.assertLess(time.perf_counter() - start, .12)
            self.assertTrue(started.wait(1))
            self.drain(beat.is_set, timeout=.15)
            self.frame.marketing_pane.select(0)
            self.app.update()
            start = time.perf_counter()
            self.frame._stop_marketing_pages()
            self.assertLess(time.perf_counter() - start, .12)
            release.set()
            self.drain(finished.is_set)
            self.assertNotIn(main_thread, threads)
            self.assertEqual(self.frame._marketing_widgets["gift"]["tree"].get_children(), ())
        finally:
            release.set()

    def test_large_result_renders_in_batches_without_freezing_visible_table(self) -> None:
        self.frame.pack_forget()
        self.frame.place(x=0, y=0, width=960, height=800)
        self.frame.catalog_pane.select(self.frame.marketing_pane.master)
        self.frame.marketing_pane.select(0)
        self.app.update()
        rows = [ReportRow((str(i), "礼包明细\n余额 X10元\n积分 X10分", "0.00")) for i in range(1200)]
        result = ReportPage(("序号", "礼品包详情", "金额"), rows, 1200, complete=True)
        ticks: list[float] = []
        running = True
        job: list[str] = []

        def heartbeat() -> None:
            if running:
                ticks.append(time.perf_counter())
                job[:] = [self.app.after(10, heartbeat)]

        heartbeat()
        try:
            self.frame._render_marketing("pass", result, self.frame._account_key())
            self.drain()
            self.assertEqual(len(self.frame._marketing_widgets["pass"]["tree"].get_children()), 1200)
            self.assertGreater(len(ticks), 2)
            gap = max(b - a for a, b in zip(ticks, ticks[1:]))
            print(f"Marketing UI 1200 rows: heartbeat max gap={gap:.3f}s")
            self.assertLess(gap, .15)
            self.assertLess(self.frame._marketing_widgets["pass"]["tree"]._rendered_rows, 100)
        finally:
            running = False
            if job:
                self.app.after_cancel(job[0])


if __name__ == "__main__":
    unittest.main()
