from __future__ import annotations

import tkinter as tk
import unittest

from taste_group_create_ui import TasteGroupCreateDialog


class TasteGroupCreateDialogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.withdraw()
        self.submitted = []
        self.closed = []

    def tearDown(self) -> None:
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _make_dialog(self) -> TasteGroupCreateDialog:
        return TasteGroupCreateDialog(
            self.root,
            on_submit=lambda draft, _window: self.submitted.append(draft),
            on_close=lambda: self.closed.append(True),
        )

    def test_scope_gate_and_multiple_choice_fields(self) -> None:
        dialog = self._make_dialog()
        self.assertEqual(str(dialog.save_button["state"]), "disabled")
        dialog.set_scope_ready(True)
        self.assertEqual(str(dialog.save_button["state"]), "normal")
        dialog.group_type.set("\u591a\u9009")
        dialog._sync_type_fields()
        self.assertTrue(dialog.multi_frame.grid_info())
        dialog.name.set("group")
        dialog._items[0]["name"].set("taste")
        dialog.submit()
        self.assertEqual(len(self.submitted), 1)
        self.assertEqual(self.submitted[0].group_type, "multiple")
        self.assertEqual(self.submitted[0].options[0].name, "taste")
        dialog.close(force=True)
        self.assertEqual(self.closed, [True])

    def test_default_mode_is_single_and_discount_flag_is_submitted(self) -> None:
        dialog = self._make_dialog()
        self.assertEqual(dialog.group_type.get(), "\u5355\u9009")
        self.assertFalse(dialog.enjoy_discount.get())
        dialog.set_scope_ready(True)
        dialog.name.set("group")
        dialog._items[0]["name"].set("taste")
        dialog.enjoy_discount.set(True)
        dialog.submit()
        self.assertEqual(self.submitted[0].group_type, "single")
        self.assertTrue(self.submitted[0].enjoy_discount)
        dialog.close(force=True)

    def test_edit_dialog_populates_existing_group_and_preserves_option_uid(self) -> None:
        package = {
            "uid": "pkg-7", "packageName": "\u6d4b\u8bd5\u7ec4", "packageType": 4,
            "enjoyDiscount": "1", "sortValue": "8", "productAttributes": [
                {"uid": "attr-3", "attributeName": "\u5c11\u51b0", "attributeValue": "2.5",
                 "sortValue": "1", "limitForSell": "2", "minSellQuantity": "0"}
            ]}
        dialog = TasteGroupCreateDialog(
            self.root, on_submit=lambda draft, _window: self.submitted.append(draft),
            on_close=lambda: self.closed.append(True), initial_package=package)
        self.assertTrue(dialog.editing)
        self.assertEqual(dialog.name.get(), "\u6d4b\u8bd5\u7ec4")
        self.assertEqual(dialog.group_type.get(), "\u5355\u9009")
        self.assertTrue(dialog.required.get())
        self.assertTrue(dialog.enjoy_discount.get())
        dialog.set_scope_ready(True)
        dialog.submit()
        self.assertEqual(self.submitted[0].options[0].uid, "attr-3")
        self.assertEqual(self.submitted[0].options[0].price, "2.5")
        dialog.close(force=True)

    def test_pending_write_cannot_be_closed_until_cancel_or_completion(self) -> None:
        dialog = self._make_dialog()
        dialog.set_scope_ready(True)
        dialog.set_loading(True)
        dialog.close()
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual(self.closed, [])
        dialog.close(force=True)
        self.assertFalse(dialog.winfo_exists())
        self.assertEqual(self.closed, [True])


if __name__ == "__main__":
    unittest.main()
