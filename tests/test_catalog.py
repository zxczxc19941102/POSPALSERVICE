# -*- coding: utf-8 -*-
"""??/??????????????"""
import unittest

import main


class CatalogHelperTests(unittest.TestCase):
    def test_parse_product_and_preserve_discount_meaning(self):
        html = (
            "<table><tr>"
            '<th data="name">\u540d\u79f0</th><th data="barcode">\u6761\u7801</th>'
            '<th data="categoryName">\u5206\u7c7b</th><th data="buyPrice">\u8fdb\u4ef7</th>'
            '<th data="sellPrice">\u552e\u4ef7</th><th data="isCustomerDiscount">\u4f1a\u5458\u6298\u6263</th>'
            '<th data="pinyin">\u62fc\u97f3\u7801</th></tr><tr>'
            '<td>\u5eb7\u5e08\u5085\u51b0\u7ea2\u8336</td><td>00123</td><td>\u996e\u6599</td>'
            '<td></td><td>9.50</td><td>\u662f</td><td>ksfbhc</td></tr></table>'
        )
        rows = main.parse_catalog_rows(html)
        product = main.normalize_product_row(rows[0])
        self.assertEqual(product["barcode"], "00123")
        self.assertEqual(product["buy_price"], "-")
        self.assertEqual(product["member_discount"], "\u662f")
        self.assertEqual(product["category"], "\u996e\u6599")

    def test_parse_customer_uses_column_order_and_keeps_identifiers_as_text(self):
        html = (
            '<table><tr><th data="number">\u4f1a\u5458\u53f7</th><th data="name">\u59d3\u540d</th>'
            '<th data="tel">\u624b\u673a</th></tr><tr><td>0007</td><td>\u5f20\u4e09</td>'
            '<td>0013800000000</td></tr></table>'
        )
        customer = main.normalize_customer_row(main.parse_catalog_rows(html)[0])
        self.assertEqual(customer["number"], "0007")
        self.assertEqual(customer["tel"], "0013800000000")
        self.assertEqual(customer["name"], "\u5f20\u4e09")

    def test_local_search_supports_server_pinyin_initials_and_barcode(self):
        products = [{"barcode": "00123", "name": "\u5eb7\u5e08\u5085\u51b0\u7ea2\u8336", "pinyin": "ksfbhc"}]
        self.assertEqual(len(main.filter_products(products, "KSF")), 1)
        self.assertEqual(len(main.filter_products(products, "bhc")), 1)
        self.assertEqual(len(main.filter_products(products, "123")), 1)
        self.assertEqual(len(main.filter_products(products, "not-found")), 0)

    def test_customer_search_is_containment_and_case_insensitive(self):
        customers = [{"number": "A001", "name": "Alice", "tel": "13800000000"}]
        self.assertEqual(len(main.filter_customers(customers, "a00")), 1)
        self.assertEqual(len(main.filter_customers(customers, "8000")), 1)
        self.assertEqual(len(main.filter_customers(customers, "nobody")), 0)


if __name__ == "__main__":
    unittest.main()
