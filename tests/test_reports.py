"""Offline contracts and hidden real-Tk regression tests for the report workbench."""
from __future__ import annotations

from dataclasses import replace
import json
import threading
import time
from unittest import TestCase, main as run_tests
from unittest.mock import Mock, patch

import main
from reports import (CHANGE_TYPES, SPECS, Fragment, ReportError, ReportPage,
                     ReportQuery, ReportReader, ReportRow, parse_table, readable_summary)


def response(data: dict, status: int = 200, url: str = "https://beta321.pospal.cn/read") -> Mock:
    """Create a synthetic response with no real personal or server data."""
    return Mock(status_code=status, content=json.dumps(data).encode(), url=url)


def table(start: int = 0, count: int = 2, stock: bool = False) -> str:
    headings = ("商品名称", "条码", "拼音码", "库存") if stock else ("商品名称", "商品条码", "实收金额")
    html = "<tr>" + "".join("<th>" + x + "</th>" for x in headings) + "</tr>"
    for i in range(start, start + count):
        values = ("康师傅冰红茶", "00%04d" % i, "ksfbhc", "1.00") if stock else ("商品%d" % i, "00%04d" % i, "9.500")
        html += "<tr>" + "".join("<td>" + x + "</td>" for x in values) + "</tr>"
    return html


def client() -> Mock:
    c = Mock(spec=main.PospalClient)
    c.account_origin = "https://beta321.pospal.cn"
    c._catalog_store_id.return_value = "00123"
    return c


class ReportParserTests(TestCase):
    def test_identifiers_precision_and_empty_cells_remain_text(self) -> None:
        columns, rows = parse_table('<tr><th>操作</th><th>条码</th><th>售价</th><th>空值</th></tr><tr><td><a>删除</a></td><td>00123</td><td>9.500</td><td></td></tr>', "stock")
        self.assertEqual(columns, ("条码", "售价", "空值"))
        self.assertEqual(rows[0].values, ("00123", "9.500", "-"))
        self.assertNotIn("删除", str(rows))

    def test_ticket_nested_details_associate_without_counting_as_tickets(self) -> None:
        html = ('<tr><th>操作</th><th>流水号</th><th>日期</th><th>金额</th></tr>'
                '<tr><td><a>反结账</a></td><td>0001</td><td>2026-12-08</td><td>9.50</td></tr>'
                '<tr class="ticketItemRow sn_0001"><td colspan="2">商品甲 [00123]</td><td>2</td><td>9.50</td></tr>'
                '<tr class="ticketItemRow sn_0001"><td colspan="4"><table><tr><td>现金</td><td>9.50</td></tr></table>备注</td></tr>'
                '<tr><td></td><td>0002</td><td>2026-12-08</td><td>2.00</td></tr>'
                '<tr class="ticketItemRow sn_0002"><td colspan="4">商品乙</td></tr>'
                '<tr class="ticketItemRow sn_0001"><td colspan="4">补充支付信息</td></tr>')
        cols, rows = parse_table(html, "tickets")
        self.assertEqual(len(rows), 2)
        self.assertEqual(cols[0], "流水号")
        self.assertEqual(len(rows[0].sections), 4)
        self.assertIn("现金", str(rows[0].sections))
        self.assertNotIn("商品乙", str(rows[0].sections))
        self.assertNotIn("<table", str(rows))
        self.assertNotIn("反结账", str(rows))

    def test_business_blank_heading_is_readable_metric(self) -> None:
        columns, rows = parse_table('<tr><th></th><th>概况</th><th>现金</th></tr><tr><td>实收</td><td>9.50</td><td>8.00</td></tr>', "business")
        self.assertEqual(columns[0], "指标")
        self.assertEqual(rows[0].values, ("实收", "9.50", "8.00"))

    def test_taste_identifier_not_executed_and_actions_removed(self) -> None:
        _, rows = parse_table('<tr><th>操作</th><th>口味组名称</th></tr><tr data="0007"><td><button onclick="evil()">保存</button></td><td>甜度</td></tr>', "tastes")
        self.assertEqual(rows[0].uid, "0007")
        self.assertEqual(rows[0].values, ("甜度",))

    def test_summary_is_text_not_javascript_or_controls(self) -> None:
        self.assertEqual(readable_summary('<div>合计：<b>9.500</b><script>secret()</script><input value="private"><button>编辑</button></div>'), '合计：9.500')

    def test_stock_search_index_uses_real_pinyin_and_barcode(self) -> None:
        columns, rows = parse_table(table(stock=True), "stock")
        self.assertEqual(rows[0].search['pinyin'], 'ksfbhc')
        self.assertTrue(rows[0].search['barcode'].startswith('00'))
        self.assertEqual(len(columns), 4)

    def test_empty_data_and_contract_changes(self) -> None:
        self.assertEqual(parse_table('', 'stock'), ((), []))
        self.assertEqual(parse_table('<tr><td colspan="8">暂无数据</td></tr>', 'stock'), ((), []))
        with self.assertRaises(ReportError):
            parse_table('<tr><td>unexpected data</td></tr>', 'stock')


class ReportServiceTests(TestCase):
    def setUp(self) -> None:
        self.c = client()
        self.reader = ReportReader(self.c)
        self.query = ReportQuery(begin='2026-12-01 00:00:00', end='2026-12-08 23:59:59')

    def test_every_spec_uses_observed_read_endpoint_and_dynamic_origin(self) -> None:
        for kind, spec in SPECS.items():
            with self.subTest(kind=kind):
                self.c._request.reset_mock()
                self.c._request.side_effect = None
                self.c._request.return_value = response({'successed': True, 'totalRecord': 2, 'summaryView': '<b>合计</b>', 'view': table(), 'mainTableView': table(), 'contentView': table()})
                q = replace(self.query, barcode='0001', kind_value='allStockChange') if kind == 'stock_changes' else self.query
                result = self.reader.query(kind, q, page_size=20)
                self.assertEqual(len(result.rows), 2)
                calls = self.c._request.call_args_list
                self.assertEqual(len(calls), 2 if spec.summary else 1)
                self.assertEqual(calls[-1].args[:2], ('POST', self.c.account_origin + spec.content))
                self.assertEqual(calls[-1].kwargs['headers']['Referer'], self.c.account_origin + spec.page)
                self.assertTrue(all(call.args[1].split('.cn')[-1] in self.reader.ALLOWED for call in calls))

    def test_pagination_preserves_server_count_and_request_parameters(self) -> None:
        self.c._request.side_effect = [response({'successed': True, 'totalRecord': 74, 'summaryView': '<b>销售汇总</b>'}), response({'successed': True, 'contentView': table(20,20)})]
        result = self.reader.query('product_sales', self.query, page=2, page_size=20)
        self.assertEqual(result.total, 74)
        self.assertEqual(result.page, 2)
        self.assertFalse(result.complete)
        params = self.c._request.call_args.kwargs['data']
        self.assertEqual((params['pageIndex'], params['pageSize']), (2,20))
        self.assertEqual(params['userIds'], ['00123'])

    def test_actual_ticket_and_inventory_parameter_names(self) -> None:
        q = self.reader.criteria('tickets', replace(self.query, kind_value='4'))
        self.assertEqual(q['reversed'], 0)
        self.assertEqual(q['onlyReturn'], 'true')
        self.assertIn('beginTime', q)
        self.assertNotIn('beginDateTime', q)
        q = self.reader.criteria('stock', replace(self.query, category='0007'))
        self.assertEqual(json.loads(q['mulUserIds']), ['00123'])
        self.assertEqual(json.loads(q['categorysJson']), ['0007'])
        q = self.reader.criteria('product_sales', replace(self.query, supplier='0008'))
        self.assertEqual(json.loads(q['supplierUids']), ['0008'])

    def test_invalid_date_and_missing_product_never_request(self) -> None:
        for q in (replace(self.query, begin='invalid'), replace(self.query, begin='2027-01-01 00:00:00')):
            with self.assertRaises(ReportError):
                self.reader.query('business', q)
        with self.assertRaises(ReportError):
            self.reader.query('stock_changes', replace(self.query, kind_value='allStockChange'))
        self.c._request.assert_not_called()
        self.c._catalog_store_id.assert_not_called()

    def test_flow_parameter_shapes_and_state_validation(self) -> None:
        q = self.reader.criteria('flows', replace(self.query, supplier='0008', kind_value='12', state='1'))
        self.assertEqual(q['userId'], ['00123'])
        self.assertEqual(json.loads(q['supplierUids']), ['0008'])
        self.assertEqual(json.loads(q['stockFlowTypes']), ['12'])
        for invalid in (replace(self.query, kind_value='17', state='1'), replace(self.query, time_type='9')):
            with self.assertRaises(ReportError):
                self.reader.criteria('flow_history', invalid)

    def test_empty_page_with_nonzero_total_is_not_success(self) -> None:
        self.c._request.side_effect = [response({'successed': True, 'totalRecord': 5}), response({'successed': True, 'contentView': ''})]
        with self.assertRaisesRegex(ReportError, '空页'):
            self.reader.query('stock', ReportQuery())

    def test_backend_errors_do_not_echo_private_body_or_url(self) -> None:
        for result in (response({'successed': False, 'msg':'private token Cookie password'}), response({'private':'secret'}, 500), response({}, 403), Mock(status_code=200, url='https://beta321.pospal.cn/account/signin', content=b'private')):
            self.c._request.return_value = result
            with self.assertRaises(ReportError) as caught:
                self.reader.query('business', self.query)
            self.assertNotIn('private', str(caught.exception))
            self.assertNotIn('token', str(caught.exception))

    def test_read_allowlist_rejects_write_endpoints(self) -> None:
        with self.assertRaises(ReportError):
            self.reader._post('/Product/SaveProductPackage', {}, 'tastes')
        self.c._request.assert_not_called()

    def test_product_candidates_are_li_and_identifiers_stay_strings(self) -> None:
        self.c._request.return_value = response({'successed':True,'view':'<ul><li class="productOption" data="00123"><b>红茶</b></li></ul>'})
        self.assertEqual(self.reader.product_options('红茶'), [('红茶','00123')])
        self.assertEqual(self.c._request.call_args.kwargs['data']['excludeBigProduct'], 'true')

    def test_option_ids_and_duplicate_labels_preserved(self) -> None:
        self.c._request.side_effect = [response({'successed':True,'categorys':[{'name':'分类','txtUid':'0007','uid':7}]}),response({'successed':True,'supplierDDL':[{'text':'相同','value':'0001'},{'text':'相同','value':'0002'}]})]
        options = self.reader.options('product_sales')
        self.assertEqual(options['category'], [('分类','0007')])
        self.assertEqual(options['supplier'], [('相同','0001'),('相同','0002')])

    def test_taste_detail_maps_observed_fields_without_raw_json(self) -> None:
        self.c._request.return_value = response({'successed':True,'package':{'packageName':'甜度','productAttributes':[{'attributeName':'微甜','attributeValue':'1.50','fixedPrice':0,'attributeCode':'0012'}]}})
        sections = self.reader.taste_detail(ReportRow(('甜度',),uid='0007'))
        self.assertIn(('价格','1.50'),sections[-1]['fields'])
        self.assertIn(('口味编码','0012'),sections[-1]['fields'])

    def test_stock_full_fetches_every_page_and_fails_on_repeats(self) -> None:
        page1 = ReportPage(('条码',), [ReportRow((str(i),)) for i in range(100)], 103, page_size=100)
        page2 = ReportPage(('条码',), [ReportRow((str(i),)) for i in range(100,103)], 103, page=2, page_size=100)
        with patch.object(self.reader,'query',side_effect=[page1,page2]) as query, patch('reports.time.sleep'):
            result = self.reader.stock_all(ReportQuery())
        self.assertEqual(len(result.rows),103)
        self.assertTrue(result.complete)
        self.assertEqual(query.call_args.args[2],2)
        repeated = ReportPage(('条码',),[ReportRow(('1',))],200,page_size=100)
        with patch.object(self.reader,'query',side_effect=[repeated,repeated]),patch('reports.time.sleep'),self.assertRaisesRegex(ReportError,'重复'):
            self.reader.stock_all(ReportQuery())

    def test_cancelled_full_fetch_does_not_request_next_page(self) -> None:
        first = ReportPage(('条码',), [ReportRow(('0001',))], 2)
        self.c._raise_if_cancelled.side_effect = main.OperationCancelled()
        with patch.object(self.reader,'query',return_value=first) as request,self.assertRaises(main.OperationCancelled):
            self.reader.stock_all(ReportQuery())
        request.assert_called_once()


class ReportUiTests(TestCase):
    def setUp(self) -> None:
        with patch.object(main,'load_config',return_value={}):
            self.app=main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.addCleanup(self.app.reset_client)
        self.frame=self.app.main_frame
        self.pending=[]
        self.app.async_runner.submit=lambda *args:self.pending.append(args)
        self.app.async_runner.submit_progress=lambda work,good,bad,progress:self.pending.append((lambda:work(progress),good,bad))
        with patch.object(self.frame,'_on_refresh_product_total'):
            self.frame._on_logged_in({'username':'offline','register_date':'2026','current_industry':'餐饮行业','trial_available':False})
        self.app.username='offline'
        self.c=client()
        self.app._client=self.c

    def complete(self, index: int = -1) -> None:
        work,good,bad=self.pending[index]
        try:
            result=work()
        except Exception as exc:
            bad(exc)
        else:
            good(result)
        self.app.update()

    def result(self, count: int = 2, complete: bool = False) -> ReportPage:
        return ReportPage(('商品名称','条码'),[ReportRow(('商品%d'%i,'00%d'%i)) for i in range(count)],100 if not complete else count,page_size=20,complete=complete)

    def test_taste_management_is_responsive_nested_under_products(self) -> None:
        self.assertEqual(len(self.frame.catalog_pane.tabs()),7)
        self.assertEqual(self.frame.catalog_pane.tab(self.frame.product_panel, "text"), "\u5546\u54c1\u8d44\u6599")
        self.assertEqual(self.frame.product_tabs.tab(self.frame.taste_panel, "text"), "\u53e3\u5473\u7ba1\u7406")
        self.assertEqual(self.frame.taste_panel.grid_columnconfigure(0)['weight'], 1)
        self.assertEqual(self.frame.taste_panel.grid_rowconfigure(0)['weight'], 1)
        self.assertFalse(self.frame.report_nav.exists("tastes"))
        self.assertEqual(set(self.frame._report_widgets),set(SPECS))
        commands=[w['tree'].cget('yscrollcommand') for w in self.frame._report_widgets.values()]
        self.assertEqual(len(set(commands)),9)
        self.assertFalse(self.app.winfo_ismapped())
        for kind,w in self.frame._report_widgets.items():
            if kind != "tastes":
                self.frame.report_nav.selection_set(kind)
                self.frame._select_report_page()
            self.assertEqual(w['panel'].grid_info()['column'],0)
        self.frame.catalog_pane.select(self.frame.product_panel)
        self.frame.product_tabs.select(self.frame.taste_panel)
        self.app.update()
        self.assertEqual(self.frame._report_widgets['tastes']['panel'].master, self.frame.taste_panel)
        self.assertEqual(self.frame.current_module_var.get(), "\u5f53\u524d\u6a21\u5757\uff1a\u53e3\u5473\u7ba1\u7406")

    def test_fetch_no_duplicates_and_independent_failure(self) -> None:
        with patch.object(ReportReader,'query',return_value=self.result()):
            self.frame._start_report_query('product_sales')
            self.frame._start_report_query('product_sales')
            self.assertEqual(len(self.pending),1)
            self.complete()
            self.frame._start_report_query('product_sales');self.complete()
        self.assertEqual(len(self.frame._report_widgets['product_sales']['tree'].get_children()),2)
        with patch.object(ReportReader,'query',side_effect=ReportError('没有权限')):
            self.frame._start_report_query('flows');self.complete()
        self.assertEqual(len(self.frame._report_widgets['product_sales']['tree'].get_children()),2)
        self.assertIn('权限',self.frame._report_widgets['flows']['status'].get())

    def test_paging_frozen_even_when_form_changes_and_back_to_page_one(self) -> None:
        widgets=self.frame._report_widgets['product_sales']
        widgets['filters']['keyword'].set('original')
        with patch.object(ReportReader,'query',return_value=self.result()) as read:
            self.frame._start_report_query('product_sales');self.complete()
            widgets['filters']['keyword'].set('edited')
            self.frame._report_turn('product_sales',1);self.complete()
            self.assertEqual(read.call_args.args[1].keyword,'original')
            self.assertEqual(read.call_args.args[2],2)
        state=self.frame._report_states['product_sales'];state['result'].page=2
        with patch.object(ReportReader,'query',return_value=self.result()) as read:
            self.frame._report_turn('product_sales',-1);self.complete()
            self.assertEqual(read.call_args.args[1].keyword,'original')
            self.assertEqual(read.call_args.args[2],1)

    def test_stop_drops_late_callbacks_and_keeps_query_buttons_enabled(self) -> None:
        self.frame._start_report_query('stock')
        old=self.pending[-1]
        self.frame._stop_all_operations()
        old[1](self.result())
        self.assertFalse(self.frame._report_states['stock'])
        for w in self.frame._report_widgets.values():
            self.assertEqual(str(w['query_button'].cget('state')),'normal')
        with patch.object(ReportReader,'query',return_value=self.result()):
            self.frame._start_report_query('stock');self.complete()
        self.assertTrue(self.frame._report_states['stock'])

    def test_logout_clears_rows_filters_options_and_open_windows(self) -> None:
        with patch.object(ReportReader,'query',return_value=self.result()):
            self.frame._start_report_query('stock');self.complete()
        with patch.object(self.frame,'_place_child_window',side_effect=lambda w,*a:w.withdraw()):
            self.frame._show_report_detail('stock',[{'title':'测试','fields':[('条码','0001')]}])
        window=self.frame._report_windows[-1]
        self.frame._on_logged_out()
        self.assertFalse(window.winfo_exists())
        self.assertFalse(self.frame._report_states['stock'])
        self.assertFalse(self.frame._report_widgets['stock']['tree'].get_children())
        self.frame._start_report_query('stock')
        self.assertIn('请先登录',self.frame.status_var.get())

    def test_inventory_full_local_pinyin_and_barcode_search(self) -> None:
        rows=[ReportRow(('康师傅冰红茶','00123'),search={'name':'康师傅冰红茶','barcode':'00123','pinyin':'ksfbhc'}),ReportRow(('牛奶','00234'),search={'name':'牛奶','barcode':'00234','pinyin':'nn'})]
        result=ReportPage(('名称','条码'),rows,2,complete=True)
        with patch.object(ReportReader,'stock_all',return_value=result):
            self.frame._start_report_query('stock',full=True);self.complete()
        search=self.frame._report_widgets['stock']['local_search'];tree=self.frame._report_widgets['stock']['tree']
        for query in ('KSF','bhc','123','冰红'):
            search.set(query);self.app.update();self.assertEqual(len(tree.get_children()),1)
        search.set('not-found');self.assertFalse(tree.get_children())
        search.set('');self.assertEqual(len(tree.get_children()),2)
        self.assertEqual(len(self.pending),1)

    def test_candidate_edit_invalidates_old_result_and_requires_selection(self) -> None:
        w=self.frame._report_widgets['stock_changes']
        w['filters']['keyword'].set('红茶')
        self.frame._report_find_product();old=self.pending[-1]
        w['filters']['keyword'].set('牛奶')
        old[1]([('红茶','0001')])
        self.assertEqual(w['candidates'],{})
        self.frame._start_report_query('stock_changes')
        self.assertIn('选择',w['status'].get())

    def test_duplicate_option_labels_select_by_index(self) -> None:
        self.frame._report_set_choices('tickets','cashier',[('同名','0001'),('同名','0002')])
        self.frame._report_widgets['tickets']['combos']['cashier'].current(1)
        self.assertEqual(self.frame._report_combo_value('tickets','cashier'),'0002')

    def test_backend_error_from_requests_is_privacy_safe(self) -> None:
        self.frame._start_report_query('stock');pending=self.pending[-1]
        pending[2](RuntimeError('Cookie=private Token=private password=private'))
        self.assertNotIn('private',self.frame._report_widgets['stock']['status'].get())

    def test_real_queue_network_work_is_not_on_ui_thread(self) -> None:
        del self.app.async_runner.submit
        del self.app.async_runner.submit_progress
        workers=[];callbacks=[];ui_thread=threading.get_ident()
        def read(reader,*args,**kw):
            workers.append(threading.get_ident())
            if len(args)>4 and args[4]:args[4]('正在获取')
            return self.result()
        original=self.frame._report_loaded
        def loaded(*args):
            callbacks.append(threading.get_ident());return original(*args)
        with patch.object(ReportReader,'query',read),patch.object(self.frame,'_report_loaded',side_effect=loaded):
            self.frame._start_report_query('product_sales')
            deadline=time.monotonic()+3
            while self.frame._report_tokens and time.monotonic()<deadline:
                self.app.update();time.sleep(.01)
        self.assertTrue(workers)
        self.assertNotEqual(workers,[ui_thread])
        self.assertEqual(callbacks,[ui_thread])

    def test_new_account_and_reload_reject_late_detail_and_option_callbacks(self) -> None:
        self.frame._report_load_options('tickets');options=self.pending[-1]
        self.app.username='different-account'
        self.frame.info['username'] = 'different-account'
        options[1]({'cashier':[('stale','0099')]})
        self.assertEqual(self.frame._report_widgets['tickets']['options']['cashier'],[('全部','')])
        self.app.username='offline'
        self.frame.info['username'] = 'offline'
        row=ReportRow(('口味',),uid='0007')
        result=ReportPage(('名称',),[row],1,complete=True)
        with patch.object(ReportReader,'query',return_value=result):
            self.frame._start_report_query('tastes');self.complete()
        self.frame._report_widgets['tastes']['tree'].selection_set('0')
        self.frame._report_detail('tastes');detail=self.pending[-1]
        self.frame._start_report_query('tastes')
        with patch.object(self.frame,'_show_report_detail') as show:
            detail[1]([{'title':'stale','fields':[]}])
            show.assert_not_called()

    def test_stop_then_pagination_uses_replacement_authenticated_client(self) -> None:
        with patch.object(ReportReader,'query',return_value=self.result()):
            self.frame._start_report_query('product_sales');self.complete()
        replacement=client()
        self.c.fork_authenticated.return_value=replacement
        self.frame._stop_all_operations()
        with patch.object(ReportReader,'query',autospec=True,return_value=self.result()) as read:
            self.frame._report_turn('product_sales',1);self.complete()
        self.assertIs(read.call_args.args[0].client,replacement)

    def test_compact_layout_leaves_visible_rows_at_minimum_size(self) -> None:
        f=self.frame
        f.pack_forget();f.place(x=0,y=0,width=960,height=800)
        f.catalog_pane.select(f.reports_panel);f._report_tab_changed()
        self.app.update()
        self.assertTrue(f._account_details_collapsed)
        for kind, w in f._report_widgets.items():
            if kind != "tastes":
                f.report_nav.selection_set(kind)
                f._select_report_page()
                self.app.update()
                self.assertGreater(w['tree'].winfo_height(),100)
                self.assertLessEqual(w['query_button'].winfo_x()+w['query_button'].winfo_width(),w['panel'].winfo_width())
        f.catalog_pane.select(f.product_panel);f._report_tab_changed()
        self.assertFalse(f._account_details_collapsed)
        f._toggle_account_details()
        self.assertTrue(f._account_details_collapsed)
        f._toggle_account_details()
        self.assertFalse(f._account_details_collapsed)

    def test_fast_date_ranges_and_state_dependent_options(self) -> None:
        from datetime import datetime
        f=self.frame
        for choice in ('今天','昨天','近7天','本月','上月'):
            f._report_date_range('business',choice)
            filters=f._report_widgets['business']['filters']
            begin=datetime.strptime(filters['begin'].get(),'%Y-%m-%d %H:%M:%S')
            end=datetime.strptime(filters['end'].get(),'%Y-%m-%d %H:%M:%S')
            self.assertLessEqual(begin,end)
        combo=f._report_widgets['flows']['combos']['kind_value']
        combo.current(1);f._report_flow_states('flows')
        self.assertIn(('待确认进货','0'),f._report_widgets['flows']['options']['state'])
        combo.current(2);f._report_flow_states('flows')
        self.assertNotIn(('待确认进货','0'),f._report_widgets['flows']['options']['state'])


class SilentEntryTests(TestCase):
    def test_input_isolation_only_for_explicit_smoke_entry(self) -> None:
        with patch.object(main.sys,'argv',['app','--silent-smoke','result.json']), \
             patch.object(main,'_suppress_native_smoke_error_dialogs') as suppress, \
             patch.object(main,'_attach_silent_smoke_station') as attach, \
             patch.object(main,'_prepare_silent_input') as isolate, \
             patch.object(main,'run_silent_self_test',return_value=0) as smoke, \
             patch.object(main,'App') as app:
            with self.assertRaises(SystemExit):
                main.main()
            suppress.assert_called_once_with()
            attach.assert_called_once_with()
            isolate.assert_called_once_with()
            smoke.assert_called_once_with('result.json', station_verified=True)
            app.assert_not_called()

    def test_normal_app_keeps_chinese_input_unchanged(self) -> None:
        with patch.object(main.sys,'argv',['app']), \
             patch.object(main,'_prepare_silent_input') as isolate, \
             patch.object(main,'App') as app:
            main.main()
            isolate.assert_not_called()
            app.return_value.mainloop.assert_called_once_with()


if __name__ == '__main__':
    run_tests()
