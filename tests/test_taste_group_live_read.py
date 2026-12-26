"""Pure extraction checks plus opt-in, read-only live taste-page discovery."""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from taste_group_live_probe import _extract_contract, inspect_live_taste_page


class TasteGroupContractExtractionTests(unittest.TestCase):
    def test_extracts_only_ui_contract_markers_and_routes(self) -> None:
        label = "".join(map(chr, (0x53e3, 0x5473, 0x7ec4, 0x540d, 0x79f0)))
        script = ("var label='" + label + "'; "
                  "var selector='[name=\"packageName\"] #tasteName'; "
                  "url='/Product/SaveProductPackage';")
        contract = _extract_contract("", {"/js/tastes.js": script})
        self.assertIn(label, contract["labels"])
        self.assertIn("packageName", contract["field_ids"])
        self.assertIn("tasteName", contract["field_ids"])
        self.assertIn("/Product/SaveProductPackage", contract["action_routes"])
        self.assertEqual(contract["script_paths"], ["/js/tastes.js"])
        self.assertEqual(contract["route_contexts"], [])
        self.assertEqual(contract["create_contexts"], [])

    def test_extracts_bounded_save_route_context_and_redacts_credentials(self) -> None:
        source = ("var before=1; $.post('/Product/SaveProductAttributePackage', "
                  "{packageName:name, token:'sensitive-value', password: 'also-sensitive'});")
        contract = _extract_contract("", {"/js/tastes.js": source})
        contexts = contract["route_contexts"]
        self.assertEqual(len(contexts), 1)
        self.assertIn("packageName", contexts[0]["snippet"])
        self.assertNotIn("sensitive-value", contexts[0]["snippet"])
        self.assertNotIn("also-sensitive", contexts[0]["snippet"])
        self.assertIn("[REDACTED]", contexts[0]["snippet"])

    def test_extracts_only_taste_create_source_markers(self) -> None:
        source = "productTastes = { btnAdd: function () {}, buildPackage: function () { return {}; } }"
        contract = _extract_contract("", {"/scripts/website.product.tastes.js": source})
        markers = [item["marker"] for item in contract["create_contexts"]]
        self.assertIn("btnAdd", markers)
        self.assertIn("buildPackage: function", markers)
        self.assertEqual(len(contract["create_contexts"]), 2)

    def test_runtime_page_values_are_excluded_from_contract_report(self) -> None:
        private_value = "".join(map(chr, (0x6d4b, 0x8bd5, 0x53e3, 0x5473)))
        contract = _extract_contract("<div>" + private_value + "</div>", {})
        self.assertNotIn(private_value, json.dumps(contract, ensure_ascii=False))

    def test_requires_explicit_live_environment(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "opt-in"):
                inspect_live_taste_page()


@unittest.skipUnless(os.environ.get("POSPAL_LIVE_USER") and os.environ.get("POSPAL_LIVE_PASSWORD"),
                     "Live taste-page read is opt-in")
class TasteGroupLiveReadOnlyTests(unittest.TestCase):
    def test_page_and_same_origin_scripts_load_without_any_write_request(self) -> None:
        contract = inspect_live_taste_page()
        self.assertTrue(contract["page_loaded"])
        self.assertGreater(contract["scripts_read"], 0)
        self.assertTrue(contract["action_routes"], "No save/read route strings found in loaded page scripts")
        relevant_fields = [value for value in contract["field_ids"]
                           if value.startswith(("edit_", "sb_", "rg_", "tip_"))]
        relevant_terms = ("??", "??", "??", "??", "??", "??", "??", "??", "??")
        relevant_labels = [value for value in contract["labels"]
                           if any(term in value for term in relevant_terms)]
        focused = {"create_contexts": contract["create_contexts"],
                   "field_ids": relevant_fields, "labels": relevant_labels}
        print("Taste group create-form read-only contract: " +
              json.dumps(focused, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
