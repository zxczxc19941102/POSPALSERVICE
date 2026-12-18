"""Synthetic native-create contracts, permission/lifecycle and real Tk slow-IO checks."""
from __future__ import annotations

from copy import deepcopy
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from marketing_create import (CREATE_KINDS, CREATE_LABELS, MarketingCreateService,
                              CreateDraft, create_entry, create_fields)
from marketing_create_ui import NativeMarketingCreateWindow
from marketing_native import NativeError, NativeUncertain
from marketing_query import MarketingQuery
from reports import ReportPage, ReportRow
import main

ORIGIN = 'https://beta64.pospal.cn'
HTML = '''<input id="hf_storeId" value="12"><div id="btnAdd" class="btnBlue">新增</div>
<script>var storeOptions = [{"text":"Fixture store","value":"12"}];var promotionCouponTypeOptions=[{"text":"Cash","value":"10"},{"text":"Discount","value":"20"}];</script>'''

HTML += '<script>' + ''.join(
    'new pospal.ui.dateTimePicker({container:$("#txt_' + key + '"),'
    'type:"single",yearRange:"2015:" + (parseInt(new Date().getFullYear()) + 10)});'
    for key in ('makeStartDate','makeEndDate','startDate','endDate')) + '</script>'


def official(kind: str) -> str:
    return HTML.replace('>\u65b0\u589e</div>', '>'+CREATE_LABELS[kind]+'</div>')


def defaults(draft: CreateDraft) -> dict:
    values = {field.key: deepcopy(field.default) for field in draft.fields}
    for field in draft.fields:
        if field.kind in ('stores','categories'):
            values[field.key] = []
    if 'name' in values:
        values['name'] = 'Fixture card'
    if draft.kind == 'pass':
        values.update(description='Fixture card', productUid='45', price='12.50', times='10')
    if draft.kind == 'prepaid':
        values.update(cardAmount='100', sellPrice='90')
    if draft.kind=='coupon':
        values.update(name='Fixture create',couponType='10',makeStartDate='2030-01-01',makeEndDate='2030-12-31',startDate='2030-01-01',endDate='2030-12-31',backAmount='5')
    if draft.kind=='privilege':
        values.update(Name='Fixture create',SellPrice='10',MaxQuantity='100',AvailableDays='30',AssignmentUserIds=['12'],product='501',discountValue='70')
    return values


class FakeClient:
    """Offline fixture; assert no unallowlisted API or silent duplicate writes."""
    def __init__(self) -> None:
        self.account_origin = ORIGIN
        self.writes: list[tuple[str, dict]] = []
        self.calls: list[str] = []
        self.failure: Exception | None = None
        self.reject = False
        self.delay = 0.
        self.entered = threading.Event()
        self.threads: list[int] = []

    def _raise_if_cancelled(self):
        pass

    def _request(self, method: str, url: str, **kwargs):
        self.calls.append(url)
        self.threads.append(threading.get_ident())
        if '/Save' in url:
            self.writes.append((url, deepcopy(kwargs.get('data'))))
            if self.failure:
                raise self.failure
            result = {'successed':not self.reject, 'msg':'Fixture validation'}
        elif method == 'GET':
            self.entered.set()
            if self.delay:
                time.sleep(self.delay)
            kind = next((k for k in CREATE_KINDS if url.split('?')[0].endswith(__import__('marketing').PAGES[k][1])), 'privilege')
            return SimpleNamespace(url=url,status_code=200,content=(official(kind)+'<div id="mainDiv">Official fixture form</div>').encode())
        elif url.endswith('/Category/LoadCategoryDDLJson'):
            result = {'successed':True,'categorys':[{'name':'Category A','txtUid':'21'}]}
        elif url.endswith('/PassProduct/LoadPassProductCategorys'):
            result = {'successed':True,'categorys':[{'name':'Pass A','id':'31'}]}
        else:
            raise AssertionError('Unexpected request path')
        return SimpleNamespace(url=url,status_code=200,content=json.dumps(result).encode())

    def get_products(self):
        return [{'product_uid':'45','name':'Fixture item','barcode':'000123','search_initials':'fi'}]


class CreateContracts(unittest.TestCase):
    def service(self, kind='prepaid'):
        client = FakeClient()
        service = MarketingCreateService(client,kind)
        draft = service.load()
        self.assertFalse(client.writes)
        return client, service, draft

    def test_five_official_entries_include_div_and_ancestors(self):
        for kind in CREATE_KINDS:
            self.assertEqual(create_entry(official(kind),kind),CREATE_LABELS[kind])
            for blocked in ('hidden','disabled','style="display:none"','aria-disabled="true"'):
                self.assertEqual(create_entry('<section '+blocked+'>'+official(kind)+'</section>',kind),'')
        self.assertEqual(create_entry('<div id="other">新增</div>','pass'),'')
        self.assertEqual(create_entry(HTML,'gift'),'')

    def test_visible_entry_is_not_enough_without_store_or_permission(self):
        client = FakeClient()
        with patch('marketing_query.load_marketing_html',return_value='<div id="btnAdd">新增</div>'):
            with self.assertRaises(NativeError): MarketingCreateService(client,'pass').load()
        with patch('marketing_query.load_marketing_html',return_value=HTML.replace('btnAdd','disabledEntry')):
            with self.assertRaises(NativeError): MarketingCreateService(client,'pass').load()
        with self.assertRaises(NativeError): MarketingCreateService(client,'gift')
        self.assertFalse(client.writes)

    def test_prepaid_defaults_and_exact_nested_scope_contract(self):
        client, service, draft = self.service()
        values = defaults(draft)
        _,data,_ = service.payload(draft,values)
        payload = json.loads(data['ruleJson'])
        self.assertEqual(payload['id'],'0')
        self.assertEqual(payload['userId'],'12')
        self.assertEqual(payload['isAllowBindMember'],1)
        self.assertEqual(payload['productSelectionRule'],{'ruleItems':[]})
        self.assertIsNone(payload['posPayCheckPwd'])
        self.assertEqual(payload['beginDateTime'],'')
        self.assertEqual(payload['cardAmount'],'100')
        self.assertEqual(payload['sellInEShop'],0)
        service.read_options('categories')
        values.update(scope='category',categoryUids=['21'])
        self.assertEqual(json.loads(service.payload(draft,values)[1]['ruleJson'])['productSelectionRule'],
                         {'ruleItems':[{'entityType':'category','entityKey':'21','includeType':1}]})
        values['categoryUids'] = ['999']
        with self.assertRaises(NativeError): service.payload(draft,values)
        self.assertFalse(client.writes)

    def test_pass_uses_official_zero_sentinel_not_edit_identity_and_product_whitelist(self):
        c,s,d = self.service('pass')
        v=defaults(d)
        with self.assertRaises(NativeError): s.payload(d,v)
        s.read_options('product')
        payload = json.loads(s.payload(d,v)[1]['passProductJson'])
        self.assertEqual(payload['productUid'],'45')
        self.assertEqual(payload['createUserId'],'12')
        self.assertEqual(payload['passProductType'],0)
        self.assertEqual(payload['id'],'0')
        self.assertEqual(payload['timeLimitable'],1)
        self.assertEqual(payload['timeLimitType'],0)
        v.update(timeLimitType=1,durationInDays='30',timeLimitable=0)
        self.assertEqual(json.loads(s.payload(d,v)[1]['passProductJson'])['times'],'')
        v.update(timeLimitType=2, startDate='2030-01-01', endDate='2030-02-02',
                 showInEshop=1, showInRShop=0, selfrefundable=1)
        fixed = json.loads(s.payload(d,v)[1]['passProductJson'])
        self.assertEqual(fixed['limitBeginDateTime'], '2030-01-01')
        self.assertEqual(fixed['limitEndDateTime'], '2030-02-02 23:59:59')
        self.assertEqual(fixed['selfrefundable'], 1)
        self.assertEqual(fixed['commissionType'], 0)
        self.assertNotIn('hasGuiderCommission', fixed)
        self.assertNotIn('startDate', fixed)
        v.update(timeLimitType=2,startDate='2030-02-02',endDate='2030-01-01')
        with self.assertRaises(NativeError): s.payload(d,v)
        self.assertFalse(c.writes)

    def test_shopping_all_and_category_rule_contract_and_discounts(self):
        c,s,d = self.service('shopping');v=defaults(d)
        self.assertIsNone(json.loads(s.payload(d,v)[1]['ruleJson'])['durationInDays'])
        self.assertIsNone(json.loads(s.payload(d,v)[1]['ruleJson'])['productSelectionRule'])
        self.assertEqual(s.payload(d,v)[1]['promotionProductDiscountsJson'],'[]')
        s.read_options('categories');v.update(scope='category',categoryUids=['21'],isForever='0',durationInDays='30')
        p=json.loads(s.payload(d,v)[1]['ruleJson'])
        self.assertEqual(p['durationInDays'],'30')
        self.assertEqual(p['productSelectionRule']['isIncludeAll'],0)
        v['payLimit']='101'
        with self.assertRaises(NativeError):s.payload(d,v)
        self.assertFalse(c.writes)

    def test_coupon_privilege_complex_rules_fail_closed_without_browser(self):
        c,s,d=self.service('coupon');v=defaults(d)
        self.assertFalse(d.write_block)
        self.assertEqual(json.loads(s.payload(d,v)[1]['promotionRuleJson'])['id'],0)
        v['couponType']='20'
        d.fields=[type(f)(f.key,f.label,f.kind,f.default,(('Other','20'),) if f.key=='couponType' else f.choices,f.required,f.section,f.when) for f in d.fields]
        with self.assertRaises(NativeError):s.payload(d,v)
        c,s,d=self.service('privilege');v=defaults(d)
        s.option_values['product']={'501'}
        payload=json.loads(s.payload(d,v)[1]['detailJson'])
        self.assertEqual(payload['RuleUid'],'0')
        self.assertEqual(payload['PrivilegeDiscount'][0]['entityUid'],'501')
        v['discountValue']='101'
        with self.assertRaises(NativeError):s.payload(d,v)
        self.assertFalse(c.writes)

    def test_all_five_native_builders_dispatch_single_write_and_readback(self):
        for kind in CREATE_KINDS:
            with self.subTest(kind=kind):
                c,service,draft=self.service(kind)
                values=defaults(draft)
                if kind=='pass':service.option_values['product']={'45'}
                if kind=='privilege':service.option_values['product']={'501'}
                name=values['description'] if kind=='pass' else values['Name'] if kind=='privilege' else values['name']
                before=ReportPage(('Name',),[],0,complete=True)
                after=ReportPage(('Name',),[ReportRow((name,))],1,complete=True)
                with patch.object(service,'snapshot',side_effect=[before,after]):
                    result=service.save(draft,values)
                self.assertTrue(result['verified'])
                self.assertEqual(len(c.writes),1)
                with self.assertRaises(NativeUncertain):service.save(draft,values)

    def test_coupon_snapshot_reads_every_page_and_rejects_changed_totals(self):
        c,service,draft=self.service('coupon')
        first=ReportPage(('Name',),[ReportRow(('One',))],2,complete=False)
        second=ReportPage(('Name',),[ReportRow(('Two',))],2,complete=False)
        with patch('marketing_create.MarketingReader') as reader:
            reader.return_value.query.side_effect=[first,second]
            result=service.snapshot('12')
            self.assertEqual(len(result.rows),2)
            self.assertTrue(result.complete)
            self.assertEqual(reader.return_value.query.call_count,2)
        second.total=3
        with patch('marketing_create.MarketingReader') as reader:
            reader.return_value.query.side_effect=[first,second]
            with self.assertRaises(NativeError):service.snapshot('12')
        self.assertFalse(c.writes)

    def test_payload_validates_choice_required_numeric_dates_unknown_and_scope(self):
        c,s,d=self.service();v=defaults(d)
        for key,value in [('name',''),('cardAmount','NaN'),('sellPrice','-1'),('isAllowBindMember',5),('beginDateTime','bad')]:
            bad=deepcopy(v);bad[key]=value
            with self.subTest(key=key):
                with self.assertRaises(NativeError):s.payload(d,bad)
        with self.assertRaises(NativeError):s.payload(d,{**v,'unknown':42})
        with self.assertRaises(NativeError):s.payload(d,{**v,'assignUserIds':['999']})
        self.assertFalse(c.writes)

    def test_submit_is_once_rechecks_permission_and_reads_back(self):
        c,s,d=self.service();v=defaults(d)
        before=ReportPage(('name',),[],0,complete=True)
        after=ReportPage(('name',),[ReportRow(('Fixture card',))],1,complete=True)
        with patch('marketing_create.MarketingReader.query',side_effect=[before,after]):
            notices=[];result=s.save(d,v,notices.append)
        self.assertTrue(result['verified']);self.assertEqual(s.state,'committed')
        self.assertEqual(len(c.writes),1)
        self.assertEqual(json.loads(c.writes[0][1]['ruleJson'])['id'],'0')
        self.assertTrue(notices[0].startswith('0%'));self.assertTrue(notices[-1].startswith('100%'))
        with self.assertRaises(NativeError):s.save(d,v)
        self.assertEqual(len(c.writes),1)

    def test_timeout_uncertain_no_retry_and_no_raw_network_error(self):
        c,s,d=self.service();c.failure=TimeoutError('PRIVATE_COOKIE')
        with patch('marketing_create.MarketingReader.query',return_value=ReportPage(('name',),[],0,complete=True)):
            with self.assertRaises(NativeUncertain) as error:s.save(d,defaults(d))
        self.assertNotIn('PRIVATE',str(error.exception));self.assertEqual(s.state,'uncertain')
        with self.assertRaises(NativeError):s.save(d,defaults(d))
        self.assertEqual(len(c.writes),1)

    def test_explicit_validation_rejection_can_retry_but_success_unconfirmed_cannot(self):
        c,s,d=self.service();c.reject=True
        with patch('marketing_create.MarketingReader.query',return_value=ReportPage(('name',),[],0,complete=True)):
            with self.assertRaises(NativeError):s.save(d,defaults(d))
            self.assertEqual(s.state,'rejected');c.reject=False
            result=s.save(d,defaults(d))
        self.assertFalse(result['verified']);self.assertEqual(len(c.writes),2)
        with self.assertRaises(NativeError):s.save(d,defaults(d))

    def test_cancel_account_switch_permission_loss_and_single_flight_prevent_write(self):
        for mode in ('cancel','origin','permission','lock'):
            c,s,d=self.service()
            if mode=='cancel':s.cancel()
            if mode=='origin':c.account_origin='https://beta99.pospal.cn'
            if mode=='lock':s._lock.acquire()
            scope=patch('marketing_query.load_marketing_html',return_value=HTML.replace('btnAdd','removed')) if mode=='permission' else patch('marketing_create.MarketingReader.query',return_value=ReportPage(('name',),[],0,complete=True))
            with scope:
                with self.assertRaises(NativeError):s.save(d,defaults(d))
            self.assertFalse(c.writes)


class CreateUI(unittest.TestCase):
    def setUp(self):
        with patch.object(main,'load_config',return_value={}):
            self.app=main.App(silent_smoke=True)
        self.frame=self.app.main_frame
        self.app.username='fixture'
        self.frame.info['username']='fixture'
        self.frame._logged_in=True;self.frame._global_stopped=False
        self.client=FakeClient()
        self.app._client=self.client
        self.editor=None

    def tearDown(self):
        if self.editor and self.editor.alive:self.editor.cancel()
        self.app.async_runner.stop()
        self.app._client=None
        for ident in self.app.tk.call('after','info'):
            self.app.after_cancel(ident)
        self.app.destroy()

    def drain(self,predicate,seconds=3):
        end=time.monotonic()+seconds
        while not predicate() and time.monotonic()<end:
            self.app.update();time.sleep(.002)
        self.assertTrue(predicate())

    def open(self,kind='prepaid'):
        service=MarketingCreateService(self.client,kind)
        self.editor=NativeMarketingCreateWindow(self.frame,self.client,kind,MarketingQuery(),lambda:True,Mock(),service)
        self.editor.start()
        self.drain(lambda:self.editor.draft is not None and (bool(self.editor.draft.write_block) or len(self.editor.fields)==len(self.editor.draft.fields)))
        return self.editor

    def test_five_buttons_visible_only_after_verified_query_no_seventh_button(self):
        for k in CREATE_KINDS:
            w=self.frame._marketing_widgets[k]
            self.assertIn('create',w);self.assertEqual(str(w['create']['state']),'disabled')
            self.frame._sync_marketing_create(k,official(k))
            self.assertEqual(str(w['create']['state']),'normal')
            self.frame._sync_marketing_create(k,'')
            self.assertEqual(str(w['create']['state']),'disabled')
        self.assertNotIn('create',self.frame._marketing_widgets['gift'])

    def test_slow_entry_parsing_is_off_tk_and_open_does_not_reparse(self):
        reader = SimpleNamespace(
            context_html={'prepaid': official('prepaid')},
            contexts={'prepaid': SimpleNamespace(stores=[], coupon_types=[])},
            query=Mock(return_value=ReportPage(['name'], [], 0, complete=True)))
        parser_threads = []
        entered = threading.Event()
        def slow_parser(html, kind):
            parser_threads.append(threading.get_ident())
            entered.set()
            time.sleep(.25)
            return create_entry(html, kind)
        beats = []
        running = [True]
        def beat():
            if running[0]:
                beats.append(time.monotonic())
                self.app.after(10, beat)
        beat()
        try:
            with patch('marketing_ui.MarketingReader', return_value=reader), \
                    patch('marketing_ui.create_entry', side_effect=slow_parser):
                self.frame._query_marketing('prepaid')
                self.drain(lambda: entered.is_set())
                self.drain(lambda: 'prepaid' not in self.frame._marketing_tokens)
            self.assertGreater(len(beats), 10)
            self.assertLess(max(b-a for a,b in zip(beats, beats[1:])), .16)
            self.assertNotIn(threading.get_ident(), parser_threads)
            with patch('marketing_ui.create_entry', side_effect=AssertionError('Tk reparsed HTML')), \
                    patch('marketing_create_ui.NativeMarketingCreateWindow') as window:
                self.frame._open_marketing_create('prepaid')
                window.return_value.start.assert_called_once()
                window.call_args.args[-1](False)
        finally:
            running[0] = False

    def test_linked_fields_disabled_without_rebuild_and_escape_closes(self):
        editor=self.open()
        self.assertEqual(str(editor.controls['categoryUids']['state']),'disabled')
        widget=editor.controls['categoryUids']
        editor.variables['scope'].set('指定分类')
        self.assertEqual(str(widget['state']),'normal')
        editor.variables['scope'].set('全场')
        self.assertEqual(str(widget['state']),'disabled')
        self.assertIs(editor.controls['categoryUids'],widget)
        self.assertTrue(editor.window.bind('<Escape>'))
        editor.cancel();self.assertFalse(editor.alive)

    def test_coupon_required_fields_are_highlighted_until_filled(self):
        editor = self.open('coupon')
        self.assertEqual(str(editor.save_button['state']), 'disabled')
        self.assertEqual(editor.validation_labels['couponType'].cget('text'), '\u4f18\u60e0\u5238\u7c7b\u578b\u4e0d\u80fd\u4e3a\u7a7a')
        self.assertEqual(editor.validation_labels['name'].cget('text'), '\u4f18\u60e0\u5238\u540d\u79f0\u4e0d\u80fd\u4e3a\u7a7a')
        self.assertEqual(str(editor.field_labels['name'].cget('foreground')), '#F56C6C')
        self.assertEqual(str(editor.controls['name'].cget('style')), 'Invalid.TEntry')
        self.assertEqual(str(editor.controls['couponType'].cget('style')), 'Invalid.TCombobox')
        editor.variables['couponType'].set('Cash')
        editor.variables['name'].set('Summer coupon')
        self.assertEqual(editor.validation_labels['couponType'].cget('text'), '')
        self.assertEqual(editor.validation_labels['name'].cget('text'), '')
        self.assertEqual(str(editor.controls['name'].cget('style')), 'TEntry')
        self.assertEqual(str(editor.save_button['state']), 'disabled')
        self.assertFalse(self.client.writes)
        editor.cancel()

    def test_complex_forms_have_explicit_disabled_save_no_webview_fallback(self):
        for kind in ('coupon','privilege'):
            editor=self.open(kind)
            self.assertFalse(editor.draft.write_block)
            self.assertTrue(editor.draft.fields)
            if kind=='coupon':
                editor.variables['couponType'].set('Discount');editor.sync_states()
                self.assertEqual(str(editor.save_button['state']),'disabled')
            editor.cancel()
        self.assertFalse(self.client.writes)

    def test_slow_io_heartbeats_and_cancel_ignore_late_callbacks(self):
        self.client.delay=.35
        service=MarketingCreateService(self.client,'prepaid')
        self.editor=NativeMarketingCreateWindow(self.frame,self.client,'prepaid',MarketingQuery(),lambda:True,Mock(),service)
        beats=[]
        def beat():
            beats.append(time.monotonic())
            if self.editor.alive:self.app.after(10,beat)
        beat();self.editor.start()
        self.drain(self.client.entered.is_set)
        until=time.monotonic()+.16
        while time.monotonic()<until:self.app.update();time.sleep(.002)
        self.assertGreater(len(beats),6)
        gap=max(b-a for a,b in zip(beats,beats[1:]))
        self.assertLess(gap,.16)
        self.editor.cancel()
        until=time.monotonic()+.45
        while time.monotonic()<until:self.app.update();time.sleep(.002)
        self.assertIsNone(self.editor.draft)
        self.assertFalse(self.client.writes)
        self.assertNotIn(threading.get_ident(),self.client.threads)
        print('Native create slow IO heartbeat max ms:',round(gap*1000))

    def test_unconfirmed_success_keeps_warning_visible_and_save_locked(self):
        editor = self.open()
        editor.service.state = 'committed'
        editor.saved({'verified': False})
        self.assertTrue(editor.alive)
        self.assertTrue(editor.changed)
        self.assertEqual(str(editor.save_button['state']), 'disabled')
        self.assertTrue(editor.status.get())
        self.assertFalse(self.client.writes)

    def test_product_selector_keeps_barcode_and_existing_pinyin_index(self):
        editor = self.open('pass')
        options = editor.service.read_options('product')
        self.assertEqual(options[0]['pinyin'], 'fi')
        self.assertTrue(options[0]['text'].startswith('000123'))

    def test_account_switch_drops_loading_result(self):
        self.client.delay=.2
        self.editor=NativeMarketingCreateWindow(self.frame,self.client,'prepaid',MarketingQuery(),lambda:True,Mock())
        self.editor.start();self.frame.info['username']='different-account'
        until=time.monotonic()+.35
        while time.monotonic()<until:self.app.update();time.sleep(.002)
        self.assertIsNone(self.editor.draft)
        self.assertFalse(self.client.writes)


if __name__=='__main__':
    unittest.main()
