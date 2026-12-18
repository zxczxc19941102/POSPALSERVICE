"""Isolated Tk regressions for native selectors, live validation and calendars."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from tkinter import ttk

import test_marketing_create as fixtures
from marketing_create import CREATE_KINDS, CreateField, MarketingCreateService
from marketing_create_ui import NativeMarketingCreateWindow
from marketing_dates import coupon_date_bounds, validate_date
from marketing_native import NativeError, editor_fields
from ui_dates import DateInput


class CalendarContract(unittest.TestCase):
    def test_dynamic_literal_conflict_and_unsupported_ranges(self):
        bounds = coupon_date_bounds(fixtures.HTML, 2026)
        self.assertEqual(len(bounds), 4)
        self.assertEqual(bounds['makeEndDate'], ('2015-01-01', '2036-12-31'))
        literal = 'new pospal.ui.dateTimePicker({container:$("#txt_makeEndDate"),yearRange:"2020:2028"})'
        self.assertEqual(coupon_date_bounds(literal)['makeEndDate'], ('2020-01-01','2028-12-31'))
        self.assertNotIn('makeEndDate', coupon_date_bounds(fixtures.HTML + literal, 2026))
        self.assertFalse(coupon_date_bounds(literal.replace('"2020:2028"', 'evil()')))

    def test_strict_iso_and_bounds(self):
        for value in ('2026-2-01','2026-02-30','not-date','2037-01-01','2014-12-31'):
            with self.subTest(value=value), self.assertRaises(NativeError):
                validate_date(value, 'date', '2015-01-01','2036-12-31')
        self.assertEqual(validate_date('2036-12-31','date','2015-01-01','2036-12-31'),'2036-12-31')

    def test_picker_double_click_single_multi_and_blank(self):
        tree = Mock()
        tree.identify_row.return_value = 'row2'
        tree.identify_region.return_value = 'cell'
        accept = Mock()
        event = SimpleNamespace(x=20,y=40)
        NativeMarketingCreateWindow.picker_double_click(tree,event,accept,multiple=False)
        tree.selection_set.assert_called_once_with('row2')
        accept.assert_called_once()
        accept.reset_mock()
        NativeMarketingCreateWindow.picker_double_click(tree,event,accept,multiple=True)
        tree.selection_add.assert_called_once_with('row2')
        accept.assert_not_called()
        tree.identify_row.return_value = ''
        NativeMarketingCreateWindow.picker_double_click(tree,event,accept,multiple=False)
        accept.assert_not_called()

    def test_incomplete_privilege_rules_block_edit_save(self):
        fields, block = editor_fields('privilege', {'PromotionTypeName':'PrivilegeCardDiscount'}, '')
        self.assertTrue(fields)
        self.assertTrue(block)


class FormInteractions(unittest.TestCase):
    setUp = fixtures.CreateUI.setUp
    tearDown = fixtures.CreateUI.tearDown
    drain = fixtures.CreateUI.drain
    open = fixtures.CreateUI.open

    def set_values(self, editor, values):
        for key, value in values.items():
            field = editor.fields[key]
            if field.kind == 'choice':
                editor.variables[key].set(next((text for text,item in editor.choices[key] if type(item) is type(value) and item == value), ''))
            elif field.kind in ('product','stores','categories','category'):
                editor.picked[key] = list(value) if isinstance(value,list) else [str(value)]
                editor.variables[key].set(str(value))
            elif field.kind == 'multiline':
                editor.controls[key].delete('1.0','end')
                editor.controls[key].insert('1.0',str(value))
            else:
                editor.variables[key].set(str(value))
        editor.sync_states()

    def test_all_five_forms_clear_required_numeric_and_choice_warnings(self):
        errors = []
        self.app.report_callback_exception = lambda *args: errors.append(args)
        for kind in CREATE_KINDS:
            with self.subTest(kind=kind):
                editor = self.open(kind)
                self.set_values(editor, fixtures.defaults(editor.draft))
                self.assertFalse(editor.service.field_errors(editor.draft,editor.values()))
                for key,field in editor.fields.items():
                    if not editor.service.field_visible(field,editor.fields,editor.values()):
                        continue
                    if field.kind in ('text','money','int') and (field.required or field.kind in ('money','int')):
                        old = editor.variables[key].get()
                        editor.variables[key].set('' if field.required else 'invalid')
                        self.assertTrue(editor.validation_labels[key].cget('text'),key)
                        editor.variables[key].set(old)
                        self.assertFalse(editor.validation_labels[key].cget('text'),key)
                        self.assertEqual(str(editor.field_labels[key].cget('foreground')),'')
                editor.cancel()
        self.assertFalse(errors, [str(item[1]) for item in errors])
        self.assertFalse(self.client.writes)

    def test_coupon_dates_manual_calendar_bounds_and_live_cross_validation(self):
        editor = self.open('coupon')
        self.set_values(editor,fixtures.defaults(editor.draft))
        control = editor.controls['makeEndDate']
        self.assertIsInstance(control,DateInput)
        self.assertEqual(control.maximum.year,date.today().year+10)
        editor.variables['makeEndDate'].set('2029-01-01')
        self.assertTrue(editor.validation_labels['makeEndDate'].cget('text'))
        self.assertTrue(editor.validation_labels['makeStartDate'].cget('text'))
        editor.variables['makeEndDate'].set('2030-12-31')
        self.assertFalse(editor.validation_labels['makeStartDate'].cget('text'))
        self.assertFalse(editor.validation_labels['makeEndDate'].cget('text'))
        editor.variables['makeEndDate'].set('2030-02-30')
        self.assertTrue(editor.validation_labels['makeEndDate'].cget('text'))
        control.open_calendar()
        self.assertIn(control.popup,editor.child_windows)
        control.select_day(2030,12,31)
        self.assertIsNone(control.popup)
        self.assertFalse(editor.validation_labels['makeEndDate'].cget('text'))
        old = control.variable.get()
        control.select_day(control.maximum.year+1,1,1)
        self.assertEqual(control.variable.get(),old)
        control.open_calendar()
        popup = control.popup
        control.close_calendar()
        self.assertNotIn(popup,editor.child_windows)
        self.assertEqual(control.variable.get(),old)
        control.configure(state='disabled')
        control.open_calendar()
        self.assertIsNone(control.popup)
        control.configure(state='normal')
        control.open_calendar()
        popup = control.popup
        editor.cancel()
        self.assertFalse(popup.winfo_exists())

    def test_hidden_dependency_errors_disappear_and_return_without_rebuild(self):
        editor = self.open('pass')
        self.set_values(editor,fixtures.defaults(editor.draft))
        control = editor.controls['durationInDays']
        choices = dict((value,text) for text,value in editor.choices['timeLimitType'])
        editor.variables['timeLimitType'].set(choices[1])
        self.assertTrue(editor.validation_labels['durationInDays'].cget('text'))
        editor.variables['durationInDays'].set('30')
        self.assertFalse(editor.validation_labels['durationInDays'].cget('text'))
        editor.variables['durationInDays'].set('bad')
        editor.variables['timeLimitType'].set(choices[0])
        self.assertFalse(editor.validation_labels['durationInDays'].cget('text'))
        editor.variables['timeLimitType'].set(choices[1])
        self.assertTrue(editor.validation_labels['durationInDays'].cget('text'))
        self.assertIs(editor.controls['durationInDays'],control)

    def test_shared_selector_binds_double_click_for_every_selector_kind(self):
        editor = self.open('pass')
        for key in ('productUid','passproductCategoryName','assignUserIds'):
            editor.open_picker(key,[{'value':'45','text':'Fixture'}])
            popup = next(iter(editor.child_windows))
            def descendants(node):
                for child in node.winfo_children():
                    yield child
                    yield from descendants(child)
            tree = next(w for w in descendants(popup) if isinstance(w,ttk.Treeview))
            self.assertTrue(tree.bind('<Double-1>'))
            self.assertEqual(str(tree.cget('selectmode')),'extended' if key == 'assignUserIds' else 'browse')
            popup.destroy()
            editor.child_windows.discard(popup)

    def test_multiline_change_revalidates_without_tk_exceptions(self):
        editor = self.open('pass')
        field = CreateField('fixtureNotes','Notes','multiline',required=True)
        editor.draft.fields.append(field)
        editor.add_field(editor.body,field)
        self.assertTrue(editor.validation_labels['fixtureNotes'].cget('text'))
        editor.controls['fixtureNotes'].insert('1.0','corrected')
        self.app.update()
        self.assertFalse(editor.validation_labels['fixtureNotes'].cget('text'))
