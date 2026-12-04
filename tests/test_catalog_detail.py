# -*- coding: utf-8 -*-
"""Offline tests for read-only product/member detail mapping."""
import unittest

import main


class DetailMappingTests(unittest.TestCase):
    def test_product_maps_taste_and_printers_without_raw_json(self):
        detail = {
            "product": {
                "name": "Tea",
                "barcode": "00123",
                "category": {"name": "Drink"},
                "buyPrice": "1.20",
                "sellPrice": "5.00",
                "customerPrice": "4.50",
                "stock": "8",
                "enable": 1,
                "productCommonAttribute": {"ifNeedMake": 1, "isPacking": 0},
                "cateAttribute": {
                    "printerUids": "printer-1",
                    "labelPrinterUids": "label-1",
                    "printerSetting": "[]",
                },
                "TasteMappingList": [
                    {"PackageName": "Sweetness", "AttributeName": "Less", "suggest": 1},
                    {"PackageName": "Sweetness", "AttributeName": "Normal", "suggest": 0},
                ],
            }
        }
        view = main.build_product_detail_view(
            detail,
            [{"uid": "printer-1", "name": "Kitchen Printer"}],
            [{"uid": "label-1", "name": "Label Printer"}],
        )
        text = repr(view)
        self.assertIn("Kitchen Printer", text)
        self.assertIn("Label Printer", text)
        self.assertIn("Less", text)
        self.assertIn("Kitchen Printer", text)
        self.assertNotIn("printer-1", text)

    def test_unknown_printer_uid_is_explicit_not_silent(self):
        view = main.build_product_detail_view(
            {"product": {"name": "Tea", "cateAttribute": {"printerUids": "p-x"}}}
        )
        self.assertIn("打印机UID=p-x", repr(view))

    def test_customer_maps_extended_real_fields_and_never_password(self):
        view = main.build_customer_detail_view({
            "customer": {
                "number": "0007",
                "name": "Alice",
                "tel": "0013800000000",
                "money": "99.90",
                "point": "12",
                "expiryDate": "2030-01-01 23:59:59",
                "password": "must-not-display",
                "customerExt": {
                    "totalPoint": 20,
                    "totalRechargeAmount": 100,
                    "totalTicketAmount": 50,
                    "totalTicketNum": 3,
                    "creditLimit": 200,
                },
            }
        })
        text = repr(view)
        self.assertIn("2030-01-01", text)
        self.assertIn("累计积分", text)
        self.assertNotIn("must-not-display", text)


if __name__ == "__main__":
    unittest.main()
