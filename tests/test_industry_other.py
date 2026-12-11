"""Industry default locking uses observed backend values, not display labels."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import main


class IndustryOtherTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, 'load_config', return_value={}):
            self.app = main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.addCleanup(self.app.reset_client)
        self.frame = self.app.main_frame
        with patch.object(self.frame, '_on_refresh_product_total'):
            self.frame._on_logged_in({'username': 'offline-industry', 'current_industry': '餐饮行业',
                                     'second_industry': '中餐', 'trial_available': False})

    def test_edit_existing_subcategory_defaults_to_locked_real_other(self) -> None:
        self.frame._open_profile_editor('profile_industry')
        self.assertEqual(self.frame.second_var.get(), '其它')
        self.assertEqual(str(self.frame.second_cb.cget('state')), 'disabled')
        self.assertEqual(self.frame.info['second_industry'], '中餐')

    def test_each_observed_other_option_is_locked_on_primary_change(self) -> None:
        for first, options in main.SECOND_LEVEL.items():
            other = next(((text, value) for text, value in options if text in {'其它', '其他'}), None)
            if other is None:
                continue
            with self.subTest(first=first):
                self.frame.first_var.set(first)
                self.frame._on_first_changed()
                self.assertEqual(self.frame.second_var.get(), other[0])
                self.assertEqual(self.frame.second_cb.cget('values'), (other[0],))
                self.assertEqual(str(self.frame.second_cb.cget('state')), 'disabled')
                self.assertEqual(main.industry_other_option(first), other)

    def test_no_secondary_stays_empty_disabled_and_pet_has_no_synthetic_other(self) -> None:
        for first in main.NO_SECOND_LEVEL | {'琴行行业'}:
            self.frame.first_var.set(first)
            self.frame._on_first_changed()
            self.assertEqual(self.frame.second_var.get(), '')
            self.assertEqual(str(self.frame.second_cb.cget('state')), 'disabled')
        self.frame.first_var.set('宠物行业')
        self.frame._on_first_changed()
        self.assertEqual(str(self.frame.second_cb.cget('state')), 'readonly')
        self.assertEqual(tuple(self.frame.second_cb.cget('values')), ('宠物门店', '宠物医院'))
        self.assertIsNone(main.industry_other_option('宠物行业'))

    def test_save_enforces_real_other_value_and_reads_backend_after_update(self) -> None:
        self.frame._enter_edit()
        self.frame.second_var.set('中餐')  # Even stale/programmatic text cannot bypass the policy.
        client = Mock()
        client.get_info.return_value = {'current_industry': '餐饮行业', 'second_industry': ''}
        with patch.object(self.app, 'get_client', return_value=client), \
                patch.object(self.app.async_runner, 'submit') as submit:
            self.frame._on_save()
        client.update_industry.assert_not_called()
        work = submit.call_args.args[0]
        self.assertEqual(work(), client.get_info.return_value)
        client.update_industry.assert_called_once_with('餐饮行业', '')
        client.get_info.assert_called_once_with()

    def test_cancel_does_not_write_or_replace_account_data(self) -> None:
        before = self.frame.info.copy()
        client = Mock()
        with patch.object(self.app, 'get_client', return_value=client):
            self.frame._enter_edit()
            self.frame._exit_edit()
        client.update_industry.assert_not_called()
        self.assertEqual(self.frame.info, before)


if __name__ == '__main__':
    unittest.main()
