"""Synthetic contract tests for native batch taste association."""
from __future__ import annotations

import json
import threading
import unittest
from unittest.mock import Mock

from taste_batch import (
    BatchProduct,
    TasteBatchService,
    TasteBatchError,
    TasteBatchUncertain,
    TasteGroup,
    TasteOption,
    _parse_products,
)


class _Response:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = "https://beta64.pospal.cn/Product/ProductBatchUpdateTaste"
        self.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")


class TasteBatchContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = Mock()
        self.client.account_origin = "https://beta64.pospal.cn"
        self.client._raise_if_cancelled.return_value = None
        self.service = TasteBatchService(self.client)
        self.groups = (
            TasteGroup("g1", "甜度", (TasteOption("o1", "无糖"), TasteOption("o2", "少糖"))),
            TasteGroup("g2", "温度", (TasteOption("o3", "冰"),)),
        )

    def test_parser_keeps_server_uid_and_does_not_use_barcode(self) -> None:
        html = (
            '<table><tr><th data="name">商品名称</th><th data="barcode">测试</th>'
            '<th data="categoryName">商品名称</th><th data="stock">测试</th></tr>'
            '<tr uid="server-uid"><td>商品名称</td><td>0000123</td><td>测试</td><td>2</td></tr></table>'
        )
        rows = _parse_products(html)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].uid, "server-uid")
        self.assertEqual(rows[0].barcode, "0000123")

    def test_load_scope_reads_store_and_requested_status(self) -> None:
        self.service.store_id = lambda: "store-1"
        self.client._request.return_value = _Response({"successed": True, "isRequested": True})
        self.assertEqual(self.service.load_scope(), ("store-1", True))
        args = self.client._request.call_args
        self.assertEqual(args.kwargs["data"]["userId"], "store-1")

    def test_load_groups_uses_observed_group_and_option_fields(self) -> None:
        self.client._request.return_value = _Response({
            "successed": True,
            "productTasteGroups": [{
                "uid": "group-1", "packageName": "甜度",
                "productAttributes": [{"uid": "taste-1", "attributeName": "无糖"}],
            }],
        })
        groups = self.service.load_taste_groups("store-1")
        self.assertEqual(groups, (TasteGroup("group-1", "甜度", (TasteOption("taste-1", "无糖"),)),))
        self.assertIn("/Product/LoadStoreProductTasteGroups", self.client._request.call_args.args[1])

    def test_load_page_posts_paging_and_parses_uid(self) -> None:
        summary = _Response({"successed": True, "totalRecord": 2})
        page = _Response({"successed": True, "contentView": (
            '<table><tr><th data="name">测试</th><th data="barcode">测试</th>'
            '<th data="categoryName">测试</th><th data="stock">测试</th></tr>'
            '<tr uid="p-1"><td>测试</td><td>00001</td><td>测试</td><td>4</td></tr></table>'
        )})
        self.client._request.side_effect = [summary, page]
        result = self.service.load_product_page(2, 20, "测试", "store-1", False)
        self.assertEqual((result.total, result.page, result.products[0].uid), (2, 2, "p-1"))
        self.assertEqual(result.products[0].barcode, "00001")
        args = self.client._request.call_args
        self.assertEqual(args.kwargs["data"]["pageIndex"], "2")
        self.assertEqual(args.kwargs["data"]["pageSize"], "20")
        self.assertEqual(args.kwargs["data"]["menuTabId"], "productTaste")

    def test_mapping_preserves_group_order_and_recommended_taste(self) -> None:
        mapping = self.service.build_mapping(
            self.groups,
            {"g1": {"o1", "o2"}, "g2": {"o3"}},
            {"g1": "o2"},
        )
        self.assertEqual(mapping, [
            {"AttributeName": "无糖", "PackageName": "甜度", "suggest": 0},
            {"AttributeName": "少糖", "PackageName": "甜度", "suggest": 1},
            {"AttributeName": "冰", "PackageName": "温度", "suggest": 0},
        ])

    def test_product_range_is_scoped_to_explicit_uids(self) -> None:
        payload = self.service.build_product_range("5932075", ["u1", "u1", "u2"], False)
        self.assertEqual(json.loads(payload["productUidsJson"]), ["u1", "u2"])
        self.assertEqual(payload["isAddvancedSearch"], "false")
        self.assertEqual(payload["isUpdateAllProduct"], "false")
        self.assertEqual(payload["menuTabId"], "productTaste")

    def test_save_uses_official_nested_product_range_and_success_message(self) -> None:
        self.client._request.return_value = _Response({"successed": True})
        text = self.service.save(
            "5932075", False, ["u1"], "1", self.groups,
            {"g1": {"o1"}, "g2": set()}, {},
        )
        self.assertEqual(text, "\u5546\u54c1\u53e3\u5473\u8bbe\u7f6e\u6210\u529f")
        kwargs = self.client._request.call_args.kwargs
        self.assertEqual(kwargs["data"]["productRange[userId]"], "5932075")
        self.assertEqual(json.loads(kwargs["data"]["productRange[productUidsJson]"]), ["u1"])
        self.assertEqual(kwargs["data"]["actionType"], "1")
        mapping = json.loads(kwargs["data"]["mappingList"])
        self.assertEqual(mapping[0]["PackageName"], "甜度")

    def test_write_timeout_marks_service_uncertain_and_blocks_retry(self) -> None:
        self.client._request.side_effect = TimeoutError("synthetic timeout")
        with self.assertRaises(TasteBatchUncertain):
            self.service.save("5932075", False, ["u1"], "1", self.groups, {"g1": {"o1"}}, {},)
        self.assertTrue(self.service.write_uncertain)
        with self.assertRaises(TasteBatchUncertain):
            self.service.save("5932075", False, ["u1"], "1", self.groups, {"g1": {"o1"}}, {},)
        self.assertEqual(self.client._request.call_count, 1)


    def test_invalid_product_range_does_not_latch_write_lock(self) -> None:
        with self.assertRaises(TasteBatchError):
            self.service.save("5932075", False, [], "1", self.groups, {"g1": {"o1"}}, {})
        self.assertFalse(self.service._write_pending)
        self.client._request.assert_not_called()
        self.client._request.return_value = _Response({"successed": True})
        self.service.save("5932075", False, ["u1"], "1", self.groups, {"g1": {"o1"}}, {})
        self.client._request.assert_called_once()

    def test_rejected_write_is_not_reported_as_success(self) -> None:
        self.client._request.return_value = _Response({"successed": False, "msg": "权限不足"})
        with self.assertRaisesRegex(TasteBatchError, "权限不足"):
            self.service.save("5932075", False, ["u1"], "1", self.groups, {"g1": {"o1"}}, {})
        self.assertFalse(self.service.write_uncertain)
        self.assertFalse(self.service._write_pending)

    def test_concurrent_saves_submit_only_once(self) -> None:
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        def request(*_args, **_kwargs):
            entered.set()
            if not release.wait(2):
                raise RuntimeError("fixture release timed out")
            return _Response({"successed": True})
        self.client._request.side_effect = request
        def save():
            try:
                outcomes.append(self.service.save("store-1", False, ["u1"], "1",
                                                  self.groups, {"g1": {"o1"}}, {}))
            except Exception as exc:
                outcomes.append(exc)
        worker = threading.Thread(target=save, daemon=True)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            with self.assertRaises(TasteBatchError):
                self.service.save("store-1", False, ["u1"], "1", self.groups,
                                  {"g1": {"o1"}}, {})
        finally:
            release.set()
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(outcomes), 1)
        self.assertIsInstance(outcomes[0], str)
        self.client._request.assert_called_once()

    def test_unexpected_response_blocks_repeat_write(self) -> None:
        for response in (_Response({}, 503), _Response({"msg": "unexpected"})):
            with self.subTest(status=response.status_code):
                service = TasteBatchService(self.client)
                self.client._request.return_value = response
                with self.assertRaises(TasteBatchUncertain):
                    service.save("5932075", False, ["u1"], "1", self.groups, {"g1": {"o1"}}, {})
                self.assertTrue(service.write_uncertain)
                self.assertFalse(service._write_pending)


if __name__ == "__main__":
    unittest.main()
