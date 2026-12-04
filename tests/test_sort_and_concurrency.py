# -*- coding: utf-8 -*-
"""Coverage for bounded catalogue concurrency and local header sorting."""
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main


class FakeResponse:
    def __init__(self, data=None, html=""):
        self.status_code = 200
        self.headers = {"Content-Type": "application/json"}
        self.content = (json.dumps(data).encode("utf-8") if data is not None else html.encode("utf-8"))


class CatalogConcurrencyTests(unittest.TestCase):
    def _client(self, total: int) -> main.PospalClient:
        client = main.PospalClient()
        client.account_origin = "https://beta64.pospal.cn"
        client._catalog_store_id = Mock(return_value="store-1")
        client._request = Mock(return_value=FakeResponse({"successed": True, "totalRecord": str(total)}))
        return client

    def test_large_product_catalog_uses_bounded_isolated_workers_and_page_order(self):
        client = self._client(650)
        calls = []
        lock = threading.Lock()

        def fetch(kind, page, page_size, content_path, headers, criteria, label, isolated=True):
            with lock:
                calls.append((page, isolated))
            return page, [{"name": str(page), "barcode": str(page)}]

        with patch.object(client, "_fetch_catalog_page", side_effect=fetch):
            rows = client.get_products()

        self.assertEqual([row["name"] for row in rows], [str(i) for i in range(1, 8)])
        self.assertEqual({isolated for _page, isolated in calls}, {True})
        self.assertEqual(len(calls), 7)

    def test_small_customer_catalog_keeps_sequential_request_path(self):
        client = self._client(200)
        calls = []

        def fetch(kind, page, page_size, content_path, headers, criteria, label, isolated=False):
            calls.append((page, isolated, threading.get_ident()))
            return page, [{"number": str(page), "name": "member"}]

        with patch.object(client, "_fetch_catalog_page", side_effect=fetch):
            rows = client.get_customers()

        self.assertEqual(len(rows), 2)
        self.assertEqual([page for page, _isolated, _thread in calls], [1, 2])
        self.assertEqual({isolated for _page, isolated, _thread in calls}, {False})
        self.assertEqual(len({thread_id for _page, _isolated, thread_id in calls}), 1)

    def test_large_promotions_use_concurrent_page_path(self):
        client = self._client(600)
        client._request = Mock(side_effect=[
            FakeResponse(None, '<input id="hf_storeId" value="store-1">'),
            FakeResponse({"successed": True, "totalRecord": "600"}),
        ])
        calls = []

        def fetch(page, page_size, headers, criteria, isolated=True):
            calls.append((page, isolated))
            return page, [{"name": str(page)}]

        with patch.object(client, "_fetch_promotion_page", side_effect=fetch):
            rows = client.get_promotions()

        self.assertEqual(len(rows), 6)
        self.assertEqual({isolated for _page, isolated in calls}, {True})
        self.assertEqual([row["name"] for row in rows], [str(i) for i in range(1, 7)])


class CatalogSortingTests(unittest.TestCase):
    def _frame(self, kind: str, column: str, ascending: bool = True):
        frame = object.__new__(main.MainFrame)
        frame._sort_state = {"products": (None, True), "customers": (None, True), "promotions": (None, True)}
        frame._sort_state[kind] = (column, ascending)
        return frame

    def test_product_price_sort_uses_numeric_data_field(self):
        frame = self._frame("products", "buy")
        rows = [{"name": "ten", "buy_price": "10"}, {"name": "two", "buy_price": "2"}]
        self.assertEqual([row["name"] for row in frame._sorted_rows("products", rows)], ["two", "ten"])

    def test_customer_balance_sort_and_promotion_date_sort(self):
        frame = self._frame("customers", "balance", ascending=False)
        rows = [{"number": "a", "balance": "2"}, {"number": "b", "balance": "10"}]
        self.assertEqual([row["number"] for row in frame._sorted_rows("customers", rows)], ["b", "a"])
        frame._sort_state["promotions"] = ("start", True)
        promotions = [{"name": "later", "startDatetime": "2026-12-02"}, {"name": "early", "startDatetime": "2026-01-02"}]
        self.assertEqual([row["name"] for row in frame._sorted_rows("promotions", promotions)], ["early", "later"])


if __name__ == "__main__":
    unittest.main()
