from __future__ import annotations

import json
import unittest
from unittest.mock import Mock

from taste_batch import TasteBatchError, TasteBatchUncertain
from taste_group_create import (TasteGroupCreateService, TasteGroupDraft,
                                TasteOptionDraft, build_taste_group_payload)


class TasteGroupPayloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.draft = TasteGroupDraft(
            name="\u6d4b\u8bd5\u7ec4", group_type="multiple", required=True, sort_value="2",
            min_tastes="1", max_tastes="2",
            options=(TasteOptionDraft("\u5c11\u51b0", "0", "1", "3", "0"),
                     TasteOptionDraft("\u5e38\u6e29", "1.5", "2", "3", "1")),
        )

    def test_builds_observed_nested_payload_and_required_type(self) -> None:
        payload = build_taste_group_payload("store-1", self.draft)
        self.assertEqual(payload["uid"], 0)
        self.assertEqual(payload["userId"], "store-1")
        self.assertEqual(payload["packageType"], 3)
        self.assertEqual(payload["maxTastes"], "2")
        self.assertEqual(payload["minTastes"], "1")
        self.assertEqual(payload["PaticipateRules"], [])
        self.assertEqual(payload["productAttributes"][0]["attributeGroup"], "\u6807\u7b7e")
        self.assertEqual(payload["productAttributes"][0]["packageUid"], 0)
        self.assertNotIn("flavorProducts", payload["productAttributes"][0])

    def test_single_type_omits_hidden_min_max_fields_and_maps_required(self) -> None:
        draft = TasteGroupDraft("\u7ec4", "single", True, "", "", "",
                                (TasteOptionDraft("\u53e3\u5473", "0"),))
        payload = build_taste_group_payload("store-1", draft)
        self.assertEqual(payload["packageType"], 4)
        self.assertNotIn("maxTastes", payload)
        self.assertNotIn("minTastes", payload)

    def test_invalid_names_prices_and_ranges_are_rejected_before_io(self) -> None:
        invalid = (
            TasteGroupDraft("", "single", False, "", "", "", (TasteOptionDraft("x"),)),
            TasteGroupDraft("g", "single", False, "", "", "", ()),
            TasteGroupDraft("g", "multiple", False, "", "5", "2", (TasteOptionDraft("x"),)),
            TasteGroupDraft("g", "single", False, "", "", "", (TasteOptionDraft("x", "NaN"),)),
            TasteGroupDraft("g", "single", False, "", "", "", (TasteOptionDraft("x"), TasteOptionDraft("x"))),
            TasteGroupDraft("g", "single", False, "", "", "", (TasteOptionDraft("x", "0", "", "1", "2"),)),
        )
        for draft in invalid:
            with self.subTest(name=draft.name, kind=draft.group_type):
                with self.assertRaises(TasteBatchError):
                    build_taste_group_payload("store-1", draft)

    def test_single_and_multiple_type_codes_match_live_readback_mapping(self) -> None:
        for group_type, required, expected in (("single", False, 2), ("multiple", False, 1),
                                                ("single", True, 4), ("multiple", True, 3)):
            draft = TasteGroupDraft("?", group_type, required, "", "1", "2",
                                    (TasteOptionDraft("??", "0"),))
            with self.subTest(group_type=group_type, required=required):
                self.assertEqual(build_taste_group_payload("store-1", draft)["packageType"], expected)

    def test_discount_flag_is_serialized_as_official_string_enum(self) -> None:
        for enabled, expected in ((False, "0"), (True, "1")):
            draft = TasteGroupDraft("?", "single", False, "", "", "",
                                    (TasteOptionDraft("??", "0"),), enjoy_discount=enabled)
            self.assertEqual(build_taste_group_payload("store-1", draft)["enjoyDiscount"], expected)


class TasteGroupCreateServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = Mock()
        self.client.account_origin = "https://beta321.pospal.cn"
        self.client._raise_if_cancelled.return_value = None
        self.draft = TasteGroupDraft("\u6d4b\u8bd5\u7ec4", "single", False, "1", "", "",
                                     (TasteOptionDraft("\u53e3\u5473", "0", "1", "1", "0"),))

    @staticmethod
    def response(data: dict, status: int = 200) -> Mock:
        response = Mock(status_code=status, url="https://beta321.pospal.cn/Product/Tastes")
        response.content = json.dumps(data, ensure_ascii=False).encode("utf-8")
        return response

    def test_posts_official_route_then_reads_back_group(self) -> None:
        self.client._request.side_effect = [
            self.response({"successed": True, "syncStores": []}),
            self.response({"successed": True, "productTasteGroups": [{
                "uid": "new-1", "packageName": "\u6d4b\u8bd5\u7ec4",
                "productAttributes": [{"uid": "o1", "attributeName": "\u53e3\u5473"}],
            }]}),
        ]
        service = TasteGroupCreateService(self.client)
        message = service.create("store-1", self.draft)
        self.assertIn("\u65b0\u589e\u5e76\u8bfb\u56de", message)
        self.assertEqual(self.client._request.call_count, 2)
        method, url = self.client._request.call_args_list[0].args[:2]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://beta321.pospal.cn/Product/SaveProductAttributePackage")
        posted = self.client._request.call_args_list[0].kwargs["data"]
        payload = json.loads(posted["productPackageJson"])
        self.assertEqual(payload["productAttributes"][0]["attributeName"], "\u53e3\u5473")
        self.assertEqual(posted["userId"], "store-1")
        self.assertEqual(posted["getSyncStores"], "true")
        with self.assertRaises(TasteBatchError):
            service.create("store-1", self.draft)
        self.assertEqual(self.client._request.call_count, 2)

    def test_edit_loads_existing_package_and_updates_once_preserving_unedited_fields(self) -> None:
        original = {
            "uid": "pkg-4", "userId": "store-1", "packageName": "\u6d4b\u8bd5\u7ec4",
            "packageType": 2, "enjoyDiscount": "0", "customBackendField": {"keep": True},
            "productAttributes": [{"uid": "attr-8", "attributeName": "\u53e3\u5473",
                "attributeValue": "0", "fixedPrice": "1", "isDefault": "1",
                "minSellQuantity": "0", "sortValue": "1"}],
        }
        self.client._request.side_effect = [
            self.response({"successed": True, "package": original}),
            self.response({"successed": True}),
            self.response({"successed": True, "package": {**original, "enjoyDiscount": "1",
                "productAttributes": [{**original["productAttributes"][0], "attributeValue": "2"}]} }),
        ]
        service = TasteGroupCreateService(self.client)
        loaded = service.load_package("store-1", "pkg-4")
        edited_draft = TasteGroupDraft("\u6d4b\u8bd5\u7ec4", "single", False, "1", "", "",
            (TasteOptionDraft("\u53e3\u5473", "2", "1", "1", "0", "attr-8"),), enjoy_discount=True)
        self.assertIn("\u4fdd\u5b58", service.update("store-1", loaded, edited_draft))
        save_data = self.client._request.call_args_list[1].kwargs["data"]
        payload = json.loads(save_data["productPackageJson"])
        self.assertEqual(payload["uid"], "pkg-4")
        self.assertEqual(payload["customBackendField"], {"keep": True})
        self.assertEqual(payload["productAttributes"][0]["uid"], "attr-8")
        self.assertEqual(payload["productAttributes"][0]["fixedPrice"], "1")
        self.assertEqual(payload["productAttributes"][0]["attributeValue"], "2")
        self.assertEqual(self.client._request.call_args_list[0].args[1].endswith("/Product/LoadProductPackage"), True)
        with self.assertRaises(TasteBatchUncertain):
            service.update("store-1", loaded, edited_draft)
        self.assertEqual(self.client._request.call_count, 3)

    def test_edit_load_rejects_wrong_package_identity(self) -> None:
        self.client._request.return_value = self.response({"successed": True, "package": {
            "uid": "different", "productAttributes": []}})
        with self.assertRaises(TasteBatchError):
            TasteGroupCreateService(self.client).load_package("store-1", "pkg-4")

    def test_success_without_readback_blocks_duplicate_retry(self) -> None:
        self.client._request.side_effect = [
            self.response({"successed": True}),
            self.response({"successed": True, "productTasteGroups": []}),
        ]
        service = TasteGroupCreateService(self.client)
        with self.assertRaises(TasteBatchUncertain):
            service.create("store-1", self.draft)
        with self.assertRaises(TasteBatchUncertain):
            service.create("store-1", self.draft)
        self.assertEqual(self.client._request.call_count, 2)

    def test_server_rejection_is_definitive(self) -> None:
        self.client._request.return_value = self.response(
            {"successed": False, "msg": "\u6d4b\u8bd5\u62d2\u7edd"})
        service = TasteGroupCreateService(self.client)
        with self.assertRaisesRegex(TasteBatchError, "\u6d4b\u8bd5\u62d2\u7edd"):
            service.create("store-1", self.draft)
        self.assertFalse(service.write_uncertain)
        self.assertEqual(self.client._request.call_count, 1)

    def test_transport_failure_is_not_retried(self) -> None:
        self.client._request.side_effect = TimeoutError("network")
        service = TasteGroupCreateService(self.client)
        with self.assertRaises(TasteBatchUncertain):
            service.create("store-1", self.draft)
        with self.assertRaises(TasteBatchUncertain):
            service.create("store-1", self.draft)
        self.assertEqual(self.client._request.call_count, 1)


if __name__ == "__main__":
    unittest.main()
