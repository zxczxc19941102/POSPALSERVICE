"""Focused tests for the observed product/member delete contracts and UI guards."""
from __future__ import annotations

import json
import unittest
from unittest.mock import Mock, patch

import main


class FakeResponse:
    """Small JSON response compatible with the project's validated request helpers."""

    status_code = 200
    headers = {"Content-Type": "application/json; charset=utf-8"}

    def __init__(self, payload: dict[str, object]) -> None:
        self.content = json.dumps(payload).encode("utf-8")


class CatalogDeleteApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = object.__new__(main.PospalClient)
        self.client.account_origin = "https://beta64.pospal.cn"
        self.client._request = Mock()

    def _queue_product_preflight(self, *, product: dict[str, object] | None = None,
                                 combo: dict[str, object] | None = None) -> None:
        self.client._request.side_effect = [
            FakeResponse({"successed": True, "showType": 0,
                          "product": product or {"BindPassProductNames": [], "isPassPromotionProduct": False,
                                                  "attribute7": "0", "attribute5": ""}}),
            FakeResponse({"successed": True, **(combo or {"hasAvailablePromotionCombo": False})}),
        ]

    def test_catalog_parser_preserves_product_id_and_spec_group_id(self) -> None:
        html = ("<table><tr><th data=\"name\">Name</th></tr>"
                "<tr data=\"p-1\" data-spu=\"spu-1\"><td>Test product</td></tr></table>")
        row = main.normalize_product_row(main.parse_catalog_rows(html)[0])
        self.assertEqual(row["product_id"], "p-1")
        self.assertEqual(row["spu"], "spu-1")

    def test_product_preflight_uses_observed_read_endpoints_and_detects_combo(self) -> None:
        self._queue_product_preflight(
            product={"BindPassProductNames": [], "isPassPromotionProduct": False,
                     "attribute7": "1", "attribute5": "spu-1"},
            combo={"hasAvailablePromotionCombo": True, "ruleName": "Test rule A", "totalRecord": 2},
        )
        result = self.client.get_product_delete_preflight("p-1")
        calls = self.client._request.call_args_list
        self.assertEqual(calls[0].args[:2], ("POST", "https://beta64.pospal.cn/Product/FindProduct"))
        self.assertEqual(calls[0].kwargs["data"], {"productId": "p-1"})
        self.assertEqual(calls[1].args[:2], ("POST", "https://beta64.pospal.cn/Promotion/CheckHasAvailablePromotionCombo"))
        self.assertEqual(calls[1].kwargs["data"], {"productId": "p-1"})
        self.assertTrue(result["remove_group"])
        self.assertTrue(result["has_available_combo"])
        self.assertEqual(result["rule_name"], "Test rule A")
        self.assertEqual(result["combo_count"], 2)

    def test_product_preflight_blocks_pass_product_before_any_write(self) -> None:
        self.client._request.return_value = FakeResponse({
            "successed": True,
            "product": {"BindPassProductNames": ["Test rule A"], "isPassPromotionProduct": False},
        })
        with self.assertRaises(main.PospalError):
            self.client.get_product_delete_preflight("p-1")
        self.client._request.assert_called_once()
        self.assertEqual(self.client._request.call_args.args[1], "https://beta64.pospal.cn/Product/FindProduct")

    def test_product_delete_rechecks_then_posts_exact_delete_payload(self) -> None:
        self.client._request.side_effect = [
            FakeResponse({"successed": True, "showType": 0,
                          "product": {"BindPassProductNames": [], "isPassPromotionProduct": False,
                                      "attribute7": "0", "attribute5": ""}}),
            FakeResponse({"successed": True, "hasAvailablePromotionCombo": False}),
            FakeResponse({"successed": True, "syncStores": []}),
        ]
        result = self.client.delete_product("p-1")
        call = self.client._request.call_args_list[-1]
        self.assertEqual(call.args[:2], ("POST", "https://beta64.pospal.cn/Product/DeleteProduct"))
        self.assertEqual(call.kwargs["data"], {"productId": "p-1", "getSyncStores": "true"})
        self.assertEqual(result["product_id"], "p-1")
        self.assertEqual(result["sync_store_count"], 0)

    def test_available_combo_requires_ui_confirmation_snapshot_before_write(self) -> None:
        self._queue_product_preflight(combo={"hasAvailablePromotionCombo": True,
                                             "ruleName": "Test rule A"})
        with self.assertRaises(main.PospalError):
            self.client.delete_product("p-1", allow_available_combo=True)
        self.assertEqual(self.client._request.call_count, 2)

    def test_changed_preflight_after_confirmation_never_sends_delete(self) -> None:
        old = {"product_id": "p-1", "spu": "", "remove_group": False,
               "is_default_spec": False, "is_multi_color_size": False,
               "has_available_combo": False, "rule_name": "", "combo_count": 0}
        self.client._request.side_effect = [
            FakeResponse({"successed": True, "showType": 0,
                          "product": {"BindPassProductNames": [], "isPassPromotionProduct": False,
                                      "attribute7": "0", "attribute5": ""}}),
            FakeResponse({"successed": True, "hasAvailablePromotionCombo": True,
                          "ruleName": "New rule", "totalRecord": 1}),
        ]
        with self.assertRaises(main.PospalError):
            self.client.delete_product("p-1", confirmed_preflight=old)
        self.assertEqual(self.client._request.call_count, 2)
        self.assertFalse(any("/Product/DeleteProduct" in call.args[1]
                             for call in self.client._request.call_args_list))

    def test_product_group_delete_requires_explicit_scope_confirmation(self) -> None:
        self.client._request.side_effect = [
            FakeResponse({"successed": True, "showType": 2,
                          "product": {"BindPassProductNames": [], "isPassPromotionProduct": False,
                                      "attribute7": "0", "attribute5": "SPU-1"}}),
            FakeResponse({"successed": True, "hasAvailablePromotionCombo": False}),
        ]
        with self.assertRaises(main.PospalError):
            self.client.delete_product("p-1")
        self.assertEqual(self.client._request.call_count, 2)

    def test_product_delete_requires_explicit_confirmation_for_combo(self) -> None:
        self._queue_product_preflight(combo={"hasAvailablePromotionCombo": True, "ruleName": "Test rule A"})
        with self.assertRaises(main.PospalError):
            self.client.delete_product("p-1")
        self.assertEqual(self.client._request.call_count, 2)

    def test_customer_delete_preserves_member_number_as_string(self) -> None:
        self.client._request.return_value = FakeResponse({"successed": True})
        result = self.client.delete_customer("0000123")
        call = self.client._request.call_args
        self.assertEqual(call.args[:2], ("POST", "https://beta64.pospal.cn/Customer/DeleteCustomer"))
        self.assertEqual(call.kwargs["data"], {"number": "0000123"})
        self.assertEqual(result, {"number": "0000123"})

    def test_missing_identifier_does_not_issue_write_request(self) -> None:
        with self.assertRaises(main.PospalError):
            self.client.delete_customer("-")
        self.client._request.assert_not_called()
        with self.assertRaises(main.PospalError):
            self.client.delete_product("")
        self.client._request.assert_not_called()


class CatalogDeleteUiTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            self.app = main.App(silent_smoke=True)
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame._global_stopped = False
        self.frame.info = {"username": "offline-test"}
        self.addCleanup(self.app.reset_client)
        self.addCleanup(self.app.destroy)

    @staticmethod
    def _menu_labels(menu: main.tk.Menu) -> list[str]:
        return [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)
                if menu.type(i) == "command"]

    def test_product_and_customer_menus_have_single_delete_actions(self) -> None:
        self.assertIn("\u5220\u9664\u5546\u54c1", self._menu_labels(self.frame.product_menu))
        self.assertIn("\u5220\u9664\u4f1a\u5458", self._menu_labels(self.frame.customer_menu))

    def test_cancel_customer_delete_never_starts_worker(self) -> None:
        row_id = "customer:delete-test"
        self.frame.customer_tree.insert("", "end", iid=row_id, values=("0001", "Offline member", "-") )
        self.frame.customer_tree.selection_set(row_id)
        self.frame._customer_tree_rows[row_id] = {
            "number": "0001", "name": "Offline member", "customer_id": "c-1"}
        with patch.object(main.messagebox, "askyesno", return_value=False) as confirm, \
                patch.object(self.app.async_runner, "submit") as submit:
            self.frame._delete_selected_customer()
        submit.assert_not_called()
        confirm.assert_called_once()
        self.assertEqual(confirm.call_args.kwargs.get("default"), main.messagebox.NO)
        self.assertNotIn("customers", self.frame._catalog_delete_busy)

    def test_product_preflight_cancel_does_not_submit_delete(self) -> None:
        row_id = "product:delete-test"
        self.frame.product_tree.insert("", "end", iid=row_id,
                                       values=("001", "Offline product", "", "", "", ""))
        self.frame.product_tree.selection_set(row_id)
        row = {"product_id": "p-1", "barcode": "001", "name": "Offline product", "spu": ""}
        self.frame._product_tree_rows[row_id] = row
        callbacks = []
        with patch.object(main.messagebox, "askyesno", return_value=False) as confirm, \
                patch.object(self.app.async_runner, "submit",
                             side_effect=lambda *args: callbacks.append(args)):
            self.frame._delete_selected_product()
            callbacks[0][1]({"product_id": "p-1", "remove_group": False,
                             "has_available_combo": False})
        self.assertEqual(len(callbacks), 1, "cancel must not queue a delete request")
        self.assertEqual(confirm.call_args.kwargs.get("default"), main.messagebox.NO)
        self.assertNotIn("products", self.frame._catalog_delete_busy)

    def test_accepted_product_confirmation_queues_one_worker_with_snapshot(self) -> None:
        row_id = "product:delete-confirm"
        self.frame.product_tree.insert("", "end", iid=row_id,
                                       values=("001", "Offline product", "", "", "", ""))
        self.frame.product_tree.selection_set(row_id)
        self.frame._product_tree_rows[row_id] = {
            "product_id": "p-1", "barcode": "001", "name": "Offline product", "spu": ""}
        callbacks = []
        snapshot = {"product_id": "p-1", "remove_group": False,
                    "has_available_combo": False, "is_default_spec": False,
                    "is_multi_color_size": False, "spu": "", "rule_name": "", "combo_count": 0}
        with patch.object(main.messagebox, "askyesno", return_value=True) as confirm, \
                patch.object(self.app.async_runner, "submit",
                             side_effect=lambda *args: callbacks.append(args)):
            self.frame._delete_selected_product()
            callbacks[0][1](snapshot)
        self.assertEqual(len(callbacks), 2)
        self.assertEqual(confirm.call_args.kwargs.get("default"), main.messagebox.NO)
        self.assertTrue(callable(callbacks[1][0]))
        self.assertTrue(self.frame._catalog_delete_callback_valid(
            "products", self.frame._catalog_delete_tokens["products"], "offline-test"))

    def test_stale_account_delete_callback_is_discarded(self) -> None:
        token = object()
        self.frame._catalog_delete_tokens["customers"] = token
        self.frame._catalog_delete_busy.add("customers")
        self.frame.info = {"username": "other-account"}
        self.frame._on_customer_deleted(token, "offline-test", {"number": "0001"}, {"number": "0001"})
        self.assertIn("customers", self.frame._catalog_delete_busy)
        self.assertEqual(self.frame.customer_total_var.get(), "\u4f1a\u5458\u6570\u91cf\u5c1a\u672a\u8bfb\u53d6")


if __name__ == "__main__":
    unittest.main()
