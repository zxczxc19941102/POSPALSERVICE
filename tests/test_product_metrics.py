# -*- coding: utf-8 -*-
"""Backend summary metrics: precision, missing permissions and account isolation."""
import unittest
from unittest.mock import Mock, patch

import main
import test_product_summary as summary_tests

response = summary_tests.response


class ProductMetricParserTests(unittest.TestCase):
    def test_observed_summary_fragment(self) -> None:
        value = main.parse_product_summary_metrics(
            '<span>共 7 种商品，库存总量：42.8，总进价：1234.20，总售价：5678.90</span>')
        self.assertEqual(value, {"stock_total": "42.8", "buy_total": "1234.20", "sell_total": "5678.90"})

    def test_user_sample_and_nested_tags(self) -> None:
        self.assertEqual(main.parse_product_summary_metrics(
            '<div class="pLeft"><span>共 10565 种商品，库存总量：<b>725</b>，'
            '总进价：<em>183.66</em>，总售价：7177.50</span></div>'),
            {"stock_total": "725", "buy_total": "183.66", "sell_total": "7177.50"})

    def test_zero_negative_fraction_and_large_money_are_not_floats(self) -> None:
        self.assertEqual(main.parse_product_summary_metrics(
            '<span>库存总量: -0.125; 总售价: 9007199254740993.50; 总进价: 0.00</span>'),
            {"stock_total": "-0.125", "buy_total": "0.00", "sell_total": "9007199254740993.50"})

    def test_thousands_separators_and_whitespace_preserved(self) -> None:
        self.assertEqual(main.parse_product_summary_metrics(
            '库存总量:&nbsp;12,345.50，总进价： 1,234,567.80，总售价：0'),
            {"stock_total": "12,345.50", "buy_total": "1,234,567.80", "sell_total": "0"})

    def test_missing_or_restricted_fields_are_not_invented_zeroes(self) -> None:
        for value in (None, 100, {}, [], "", '<span>共 5 种商品</span>',
                      '<span>库存总量：无权限，总进价：--，总售价：保密</span>',
                      '库存总量:NaN，总进价:1e3，总售价:Infinity',
                      '库存总量:12,34，总进价:123x，总售价:20元'):
            with self.subTest(value=value):
                self.assertEqual(main.parse_product_summary_metrics(value),
                                 {"stock_total": "-", "buy_total": "-", "sell_total": "-"})

    def test_partial_data_does_not_hide_valid_fields(self) -> None:
        self.assertEqual(main.parse_product_summary_metrics('库存总量：12，总进价：无权限，总售价：20.00'),
                         {"stock_total": "12", "buy_total": "-", "sell_total": "20.00"})

    def test_scripts_and_styles_cannot_supply_fake_metrics(self) -> None:
        self.assertEqual(main.parse_product_summary_metrics(
            '<script>库存总量：999，总进价：999，总售价：999</script>'
            '<style>总售价：999</style><span>库存总量：1，总进价：2.00，总售价：3.00</span>'),
            {"stock_total": "1", "buy_total": "2.00", "sell_total": "3.00"})


class ProductMetricClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = main.PospalClient()
        self.client.account_origin = "https://beta59.pospal.cn"
        self.addCleanup(self.client.session.close)

    def responses(self, html: str) -> Mock:
        request = Mock(side_effect=[response('<input id="hf_storeId" value="42">', html=True),
                                   response({"successed": True, "totalRecord": 10565, "summaryView": html})])
        self.client._request = request
        return request

    def test_count_and_three_metrics_share_two_lightweight_requests(self) -> None:
        request = self.responses('<span>共 10565 种商品，库存总量：725，总进价：183.66，总售价：7177.50</span>')
        result = self.client.get_product_summary()
        self.assertEqual(result, {"total": 10565, "stock_total": "725", "buy_total": "183.66", "sell_total": "7177.50"})
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.args[1], "https://beta59.pospal.cn/Product/LoadProductSummary")
        self.assertNotIn("pageIndex", request.call_args.kwargs["data"])

    def test_metrics_unavailable_does_not_prevent_count(self) -> None:
        self.responses('共 10565 种商品')
        self.assertEqual(self.client.get_product_summary(),
                         {"total": 10565, "stock_total": "-", "buy_total": "-", "sell_total": "-"})

    def test_full_load_uses_same_summary_without_extra_requests(self) -> None:
        self.client._request = Mock(side_effect=[response('<input id="hf_storeId" value="42">', html=True),
            response({"successed": True, "totalRecord": 0,
                      "summaryView": '<span>库存总量：0，总进价：0.00，总售价：0.00</span>'})])
        events = []
        self.assertEqual(self.client.get_products(events.append), [])
        self.assertEqual(self.client._request.call_count, 2)
        self.assertEqual(events[0]["summary"],
                         {"total": 0, "stock_total": "0", "buy_total": "0.00", "sell_total": "0.00"})


class ProductMetricHiddenTkTests(unittest.TestCase):
    # Reuse the existing isolated hidden-window harness, not its test methods.
    setUp = summary_tests.ProductSummaryHiddenTkTests.setUp
    login = summary_tests.ProductSummaryHiddenTkTests.login
    complete = summary_tests.ProductSummaryHiddenTkTests.complete

    def test_login_and_refresh_show_original_backend_text(self) -> None:
        self.login()
        self.assertIn("读取中", self.frame.product_metrics_var.get())
        self.complete()
        self.assertEqual(self.frame.product_metrics_var.get(), "库存总量：725，总进价：183.66，总售价：7177.50")
        self.client.get_products.assert_not_called()
        self.client.get_product_summary.return_value = {
            "total": 10, "stock_total": "-2.50", "buy_total": "0.00", "sell_total": "123.40"}
        self.frame._on_refresh_product_total()
        self.assertIn("暂为上次数据", self.frame.product_metrics_var.get())
        self.complete()
        self.assertEqual(self.frame.product_metrics_var.get(), "库存总量：-2.50，总进价：0.00，总售价：123.40")
        self.assertEqual(self.frame._product_total, 10)

    def test_failure_keeps_old_metrics_but_clearly_marks_stale(self) -> None:
        self.login()
        self.complete()
        self.client.get_product_summary.side_effect = main.PospalError("网络超时")
        self.frame._on_refresh_product_total()
        self.complete()
        self.assertIn("总售价：7177.50", self.frame.product_metrics_var.get())
        self.assertIn("上次数据，刷新失败", self.frame.product_metrics_var.get())
        self.assertEqual(str(self.frame.product_count_btn.cget("state")), "normal")

    def test_logout_and_relogin_clear_all_three_metrics_and_reject_old_results(self) -> None:
        self.login()
        old = self.pending[-1]
        self.complete()
        self.frame._on_logged_out()
        self.assertIsNone(self.frame._product_summary)
        self.assertIn("库存总量：-", self.frame.product_metrics_var.get())
        self.assertNotIn("7177.50", self.frame.product_metrics_var.get())
        self.login("another-offline-account")
        old[1]({"total": 999, "stock_total": "999", "buy_total": "999", "sell_total": "999"})
        self.assertNotIn("999", self.frame.product_metrics_var.get())
        self.assertIn("读取中", self.frame.product_metrics_var.get())

    def test_full_fetch_updates_metrics_from_same_progress_snapshot(self) -> None:
        self.login()
        self.complete()
        tasks = []
        self.app.async_runner.submit_progress = lambda *args: tasks.append(args)
        self.frame._on_fetch_catalog("products")
        tasks[-1][3]({"page": 0, "pages": 0, "total": 0, "loaded": 0,
                      "summary": {"total": 0, "stock_total": "0", "buy_total": "0.00", "sell_total": "0.00"}})
        self.assertEqual(self.frame.product_metrics_var.get(), "库存总量：0，总进价：0.00，总售价：0.00")
        tasks[-1][1]([])
        self.assertEqual(self.frame._product_total, 0)

    def test_local_search_does_not_change_account_wide_totals(self) -> None:
        self.login()
        self.complete()
        before = self.frame.product_metrics_var.get()
        self.frame.product_search_var.set("no-match")
        self.frame._render_products()
        self.assertEqual(self.frame.product_metrics_var.get(), before)
        self.assertEqual(self.client.get_product_summary.call_count, 1)

    def test_metrics_have_independent_wrapping_row_above_product_list(self) -> None:
        grid = self.frame.product_metrics_label.grid_info()
        self.assertEqual(grid["row"], 1)
        self.assertEqual(grid["columnspan"], 3)
        self.assertEqual(self.frame.product_tree.grid_info()["row"], 2)
        self.frame.product_metrics_label.master.event_generate("<Configure>", width=620, height=60)
        self.assertLessEqual(int(self.frame.product_metrics_label.cget("wraplength")), 620)
        self.assertFalse(self.app.winfo_ismapped())


if __name__ == "__main__":
    unittest.main()
