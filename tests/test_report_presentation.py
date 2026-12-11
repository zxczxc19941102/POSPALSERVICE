"""Website report presentation contracts and silent native-table regressions."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from unittest.mock import patch
import unittest

import main
from report_table_ui import EMPTY_REPORT_TEXT, ReportTable
from reports import (Fragment, ReportPage, ReportQuery, ReportReader, ReportRow, SPECS,
                     display_text, parse_table)


class WebsiteReportParserTests(unittest.TestCase):
    def test_visible_lines_keep_numbers_and_exclude_tooltip_hidden_values(self) -> None:
        node = Fragment('''<td>销售额 <span>001.00</span><br>利润 9.500
            <div>网单销售额 0.00</div><span class="nodis">隐藏金额 999</span>
            <i class="help-tip-right">解释</i><span style="display: none">不能显示</span>
            <script>neverExecute()</script></td>''').root
        self.assertEqual(display_text(node), '销售额 001.00\n利润 9.500\n网单销售额 0.00')

    def test_backend_columns_multiline_blanks_and_alignment_are_preserved(self) -> None:
        options: list[dict] = []
        html = '''<tr><th width="120"></th><th width="300">概况</th>
            <th style="min-width:100px" class="tdAlignCenter">现金支付</th></tr>
            <tr><td>商品销售</td><td><div>销售额 0.00<br>利润 0.00</div><div>单数 0</div></td>
            <td class="tdAlignRight"></td></tr>'''
        headings, rows = parse_table(html, 'business', column_options=options)
        self.assertEqual(headings[0], '指标')
        self.assertEqual(options[0]['title'], '')  # The real website's first heading is blank.
        self.assertEqual([x['width'] for x in options], [120, 300, 100])
        self.assertEqual(rows[0].display_values, ('商品销售', '销售额 0.00\n利润 0.00\n单数 0', ''))
        self.assertEqual(rows[0].cell_options[2]['anchor'], 'e')
        self.assertEqual(rows[0].values[2], '-')  # Preserve detail-reader compatibility.

    def test_exact_no_record_row_is_not_a_data_row_with_or_without_headers(self) -> None:
        for kind in SPECS:
            for head in ('', '<tr><th>名称</th><th>数量</th></tr>'):
                with self.subTest(kind=kind, header=bool(head)):
                    _, rows = parse_table(head + '<tr class="noRecord"><td colspan="2">'
                                          + EMPTY_REPORT_TEXT + '</td></tr>', kind)
                    self.assertEqual(rows, [])

    def test_header_help_is_not_part_of_the_column_title(self) -> None:
        columns, _ = parse_table('<tr><th>成本单价<i class="help-tip-left">这段仅为悬停说明</i></th></tr>', 'flow_history')
        self.assertEqual(columns, ('成本单价',))

    def test_percentage_cells_follow_observed_frontend_rules(self) -> None:
        html = '''<tr><th>销量</th><th>销量占比</th><th>金额</th><th>销售占比</th></tr>
            <tr><td class="productNum"><span>1</span></td><td class="productNumPercent"></td>
            <td class="amount">3.00</td><td class="amountPercent"></td></tr>'''
        summary = "<label class='totalProductNum'>4</label><label class='totalAmount'>10</label>"
        _, rows = parse_table(html, 'product_sales', summary_html=summary)
        self.assertEqual(rows[0].display_values, ('1', '25.00%', '3.00', '30.00%'))
        zero = "<label class='totalProductNum'>0</label><label class='totalAmount'>0</label>"
        _, rows = parse_table(html, 'product_sales', summary_html=zero)
        self.assertEqual(rows[0].display_values[1::2], ('-%', '-%'))
        _, rows = parse_table(html, 'product_sales')
        self.assertEqual(rows[0].display_values[1::2], ('', ''))  # No invented inputs.

    def test_percentage_uses_the_frontends_float_before_rounding(self) -> None:
        html = """<tr><th>Percent</th></tr><tr data-json='{"totalAmount":1.335}'>
            <td col-key="totalAmountPercent"></td></tr>"""
        _, rows = parse_table(html, 'sales_lines', summary_data={'totalAmount': 100})
        self.assertEqual(rows[0].display_values, ('1.33%',))

    def test_sales_lines_percentage_uses_real_row_json_and_summary(self) -> None:
        html = '''<tr><th>名称</th><th>金额占比</th></tr><tr data-json='{"totalAmount":2.5}'>
            <td>商品</td><td col-key="totalAmountPercent"></td></tr>'''
        _, rows = parse_table(html, 'sales_lines', summary_data={'totalAmount': 10})
        self.assertEqual(rows[0].display_values[-1], '25.00%')


class NativeReportTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = tk.Tk()
        self.root.geometry('800x480')
        self.table = ReportTable(self.root)
        self.table.pack(fill='both', expand=True)
        self.table.configure(columns=('c0', 'c1'))
        self.table.heading('c0', text='指标')
        self.table.heading('c1', text='概况')
        self.table.column('c0', width=120)
        self.table.column('c1', width=300)
        self.table.prepare_columns()
        self.root.update()

    def tearDown(self) -> None:
        self.root.destroy()

    def test_variable_row_heights_do_not_clip_multiline_results(self) -> None:
        self.table.insert('', 'end', iid='a', values=('商品销售', '第一行\n第二行\n第三行\n第四行'))
        self.table.insert('', 'end', iid='b', values=('充值', '0.00'))
        self.root.update()
        self.assertGreater(self.table._heights[0], self.table._heights[1])
        self.assertGreater(self.table._heights[0], self.table._line*4)
        self.assertIn('第一行\n第二行\n第三行\n第四行',
                      [self.table.itemcget(i, 'text') for i in self.table.find_all() if self.table.type(i) == 'text'])

    def test_empty_message_is_visible_centered_and_not_selectable(self) -> None:
        self.table.column('c1', width=3500)
        self.table.show_empty(EMPTY_REPORT_TEXT)
        self.root.update()
        labels = [i for i in self.table.find_all() if self.table.type(i) == 'text'
                  and self.table.itemcget(i, 'text') == EMPTY_REPORT_TEXT]
        self.assertEqual(len(labels), 1)
        self.assertAlmostEqual(self.table.coords(labels[0])[0], self.table.winfo_width()/2, delta=2)
        self.assertEqual(self.table.get_children(), ())
        self.assertEqual(self.table.identify_row(90), '')

    def test_scrolling_keeps_heading_pinned_and_identifies_real_row(self) -> None:
        for i in range(100):
            self.table.insert('', 'end', iid=str(i), values=(str(i), '0.00'))
        self.root.update()
        self.table.yview_moveto(.6)
        self.root.update()
        y = self.table._header_height + 15
        iid = self.table.identify_row(y)
        self.assertTrue(iid)
        self.assertGreater(int(iid), 0)
        self.table.selection_set(iid)
        self.assertEqual(self.table.selection(), (iid,))
        self.assertEqual(self.table.identify_row(10), '')
        self.assertLess(self.table._rendered_rows, 30)

    def test_wrapping_keeps_decimal_amounts_and_latin_words_together(self) -> None:
        lines = self.table._wrap('Amount 0.00 Amount 0.00 Amount 0.00', 90)
        self.assertEqual(' '.join(lines).count('0.00'), 3)
        self.assertNotIn('0.', lines)
        self.assertTrue(all(self.table._font.measure(line) <= 90 for line in lines))

    def test_idle_table_does_not_continuously_repaint(self) -> None:
        self.table.insert('', 'end', iid='0', values=('0', '0.00'))
        end = time.monotonic() + .08
        while time.monotonic() < end:
            self.root.update()
            time.sleep(.002)
        with patch.object(self.table, '_paint', wraps=self.table._paint) as paint:
            end = time.monotonic() + .08
            while time.monotonic() < end:
                self.root.update()
                time.sleep(.002)
            paint.assert_not_called()


class ReportsWebsiteUiTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, 'load_config', return_value={}):
            self.app = main.App(silent_smoke=True)
        self.app.deiconify()
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame.info = {'username': 'offline'}
        self.frame._account_key = lambda: 'offline'
        self.app.update()

    def tearDown(self) -> None:
        self.app.destroy()

    def drain(self, until: object | None = None) -> None:
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            self.app.update()
            if not self.frame._report_jobs and (until is None or until()):
                return
            time.sleep(.002)
        self.fail('report rendering did not finish')

    def test_all_nine_modules_show_exact_empty_message_without_fake_rows(self) -> None:
        for kind in SPECS:
            with self.subTest(kind=kind):
                self.frame._report_states[kind] = {'result': ReportPage(('名称',), [], 0)}
                self.frame._render_report_rows(kind, [])
                self.app.update()
                widgets = self.frame._report_widgets[kind]
                self.assertEqual(widgets['tree']._empty, EMPTY_REPORT_TEXT)
                self.assertEqual(widgets['tree'].get_children(), ())
                self.assertEqual(widgets['status'].get(), EMPTY_REPORT_TEXT)
                self.assertFalse(widgets['row_map'])

    def test_zero_business_metrics_are_real_rows_not_an_empty_result(self) -> None:
        row = ReportRow(('销售额', '0.00'), display_values=('销售额', '0.00'))
        self.frame._report_states['business'] = {'result': ReportPage(('指标', '概况'), [row], 1)}
        self.frame._render_report_rows('business', [row])
        self.app.update()
        table = self.frame._report_widgets['business']['tree']
        self.assertEqual(table._empty, '')
        self.assertEqual(table.item('0', 'values'), ('销售额', '0.00'))

    def test_large_result_is_time_sliced_and_visible_rows_are_virtualized(self) -> None:
        kind = 'stock'
        rows = [ReportRow((f'{i:013}', '康师傅冰红茶', '0.00', '9.500')) for i in range(1200)]
        result = ReportPage(('条码', '商品名称', '进价', '售价'), rows, len(rows), complete=True)
        self.frame._report_states[kind] = {'result': result}
        self.frame.pack_forget()
        self.frame.place(x=0, y=0, width=960, height=800)
        self.frame.catalog_pane.select(self.frame.reports_panel)
        self.frame._report_widgets[kind]['panel'].tkraise()
        self.app.update()
        ticks: list[float] = []
        running = True
        beat_job: list[str] = []
        def beat() -> None:
            if running:
                ticks.append(time.perf_counter())
                beat_job[:] = [self.app.after(5, beat)]
        beat()
        self.frame._render_report_rows(kind, rows)
        self.assertLess(len(self.frame._report_widgets[kind]['tree'].get_children()), len(rows))
        self.drain()
        running = False
        if beat_job:
            self.app.after_cancel(beat_job[0])
        self.assertEqual(len(self.frame._report_widgets[kind]['tree'].get_children()), 1200)
        self.assertGreater(len(ticks), 5)
        max_gap = max((b-a for a, b in zip(ticks, ticks[1:])), default=0)
        print(f'Report UI 1200 rows: heartbeat max gap={max_gap:.3f}s')
        self.assertLess(max_gap, .15)

    def test_filter_again_cancels_old_render_before_showing_empty_state(self) -> None:
        rows = [ReportRow((str(i),)) for i in range(500)]
        self.frame._report_states['stock'] = {'result': ReportPage(('Name',), rows, len(rows), complete=True)}
        self.frame._render_report_rows('stock', rows)
        self.frame._render_report_rows('stock', [])
        self.app.update()
        self.assertFalse(self.frame._report_widgets['stock']['tree'].get_children())
        self.assertEqual(self.frame._report_widgets['stock']['tree']._empty, EMPTY_REPORT_TEXT)
        self.assertNotIn('stock', self.frame._report_jobs)

    def test_slow_report_io_keeps_ui_responsive_and_returns_to_main_thread(self) -> None:
        main_thread = threading.get_ident()
        calls: list[int] = []
        callbacks: list[int] = []
        started = threading.Event()
        released = threading.Event()
        beat = threading.Event()
        original = self.frame._report_loaded
        def query(*args: object, **kwargs: object) -> ReportPage:
            calls.append(threading.get_ident())
            started.set()
            released.wait(2)
            return ReportPage(('Name',), [], 0)
        def loaded(*args: object) -> None:
            callbacks.append(threading.get_ident())
            original(*args)
        self.app.after(20, beat.set)
        try:
            with patch.object(ReportReader, 'query', query), \
                    patch.object(self.frame, '_report_loaded', loaded):
                self.frame._start_report_query('product_sales')
                self.assertTrue(started.wait(1))
                deadline = time.monotonic()+.15
                while not beat.is_set() and time.monotonic() < deadline:
                    self.app.update()
                    time.sleep(.002)
                self.assertTrue(beat.is_set(), 'slow report IO blocked UI')
                released.set()
                self.drain(lambda: bool(callbacks))
            self.assertNotEqual(calls, [main_thread])
            self.assertEqual(callbacks, [main_thread])
            self.assertEqual(self.frame._report_widgets['product_sales']['status'].get(), EMPTY_REPORT_TEXT)
        finally:
            released.set()


if __name__ == '__main__':
    unittest.main()
