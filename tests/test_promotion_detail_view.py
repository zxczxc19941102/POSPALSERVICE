# -*- coding: utf-8 -*-
"""Readable promotion presentation using synthetic, explicitly offline field fixtures."""
import unittest
from unittest.mock import patch

import main


def fixture() -> tuple[dict, dict]:
    """Reproduce the observed response shape without storing private backend records."""
    row = {"name": "离线换购活动", "promotionTypeName": "换购促销", "status": "已结束"}
    detail = {
        "promotionRule": {"name": row["name"], "forRShop": True, "forEShop": True,
                          "forMeiTuanPlatform": 0, "forCustomer": False, "enjoyCustomerDiscount": False,
                          "startDatetime": "2026-10-08 00:00:00", "endDatetime": "2026-10-22 23:59:59"},
        "productRules": {
            "promotionProductRedemptionGroup": {
                "requireType": 1, "requireTotalAmount": 1.0, "redemptionPrice": 10.0,
                "limitTimes": 999, "isWholeMulti": 0, "limitSameProduct": 0,
                "productSelectionRule": {"originIncludeType": "product", "isIncludeAll": 0,
                                         "ruleItems": [{"entityKeyStr": "offline-trigger-id"}]}},
            "promotionOptionPackage": {"optionQuantity": 1.0},
            "promotionProductRedemptionNewList": [
                {"Product": {"name": "离线换购商品", "barcode": "0011", "categoryName": "离线分类",
                             "sellPrice": 10.0, "customerPrice": 0}}]}}
    return row, detail


class PromotionDetailViewTests(unittest.TestCase):
    def test_readable_fields_use_confirmed_redemption_meaning(self) -> None:
        row, detail = fixture()
        view = main.build_promotion_detail_view(row, detail)
        fields = dict(pair for section in view["sections"] for pair in section["fields"])
        self.assertEqual(fields["适用范围"], "实体店、网店")
        self.assertEqual(fields["网店配送方式"], "外卖、自取")
        self.assertEqual(fields["会员专享"], "否")
        self.assertEqual(fields["会员折上折"], "否")
        self.assertEqual(fields["消费满"], "1 件")
        self.assertEqual(fields["补差价"], "10 元")
        self.assertEqual(fields["单笔订单最多使用"], "999 次")
        self.assertEqual(view["products"][0]["barcode"], "0011")
        self.assertEqual(view["products"][0]["member_price"], "0")
        self.assertNotIn("离线换购商品", fields["消费范围"])
        self.assertNotIn("offline-trigger-id", str(view))
        self.assertIn("未提供名称", fields["消费范围"])
        self.assertNotIn("?", str(view))

    def test_boolean_encodings_do_not_enable_unknown_values(self) -> None:
        for value in (True, 1, "true", "1", "YES"):
            self.assertEqual(main._promotion_yes_no(value), "是")
        for value in (False, 0, "false", "0", "no"):
            self.assertEqual(main._promotion_yes_no(value), "否")
        for value in (None, {}, [], "anything", 2):
            self.assertEqual(main._promotion_yes_no(value), "未提供")

    def test_unknown_modes_are_not_guessed_as_both(self) -> None:
        row, detail = fixture()
        for mode, expected in ((0, "均未选择"), (1, "自取"), (2, "外卖"), (3, "未识别，请在后台核对")):
            detail["promotionRule"]["modes"] = mode
            fields = dict(main.build_promotion_detail_view(row, detail)["sections"][0]["fields"])
            self.assertEqual(fields["网店配送方式"], expected)

    def test_number_display_keeps_precision_and_rejects_invalid_numbers(self) -> None:
        self.assertEqual(main._promotion_number("12345678901234567890.123456"), "12345678901234567890.123456")
        self.assertEqual(main._promotion_number("1E-7"), "0.0000001")
        self.assertEqual(main._promotion_number(None), "-")
        self.assertEqual(main._promotion_number(float("nan")), "-")
        self.assertEqual(main._promotion_number("not-a-number"), "-")

    def test_empty_or_other_type_has_explicit_limit_not_raw_source(self) -> None:
        view = main.build_promotion_detail_view({"name": "offline"}, {"promotionRule": [], "productRules": None})
        self.assertIn("暂未适配", str(view))
        self.assertEqual(view["products"], [])

    def test_hidden_detail_dialog_contains_readable_labels_and_no_edit_actions(self) -> None:
        with patch.object(main, "load_config", return_value={}):
            app = main.App(silent_smoke=True)
        self.addCleanup(app.destroy)
        original = main.tk.Toplevel
        windows = []
        def hidden_window(*args, **kwargs):
            window = original(*args, **kwargs)
            window.withdraw()
            windows.append(window)
            return window
        with patch.object(main.tk, "Toplevel", hidden_window):
            app.main_frame._open_promotion_detail(*fixture())
        def texts(widget):
            values = [str(widget.cget("text"))] if "text" in widget.keys() else []
            for child in widget.winfo_children():
                values.extend(texts(child))
            return values
        labels = "\n".join(texts(windows[0]))
        self.assertIn("换购规则", labels)
        self.assertIn("消费满：", labels)
        self.assertIn("可换购商品", labels)
        self.assertNotIn("???", labels)
        self.assertNotIn("保存", [value for value in texts(windows[0]) if value == "保存"])
        self.assertFalse(windows[0].winfo_ismapped())
        self.assertFalse(app.winfo_ismapped())


if __name__ == "__main__":
    unittest.main()
