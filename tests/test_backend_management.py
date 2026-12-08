"""Offline coverage for observed management APIs and confirmed profile writes."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import TestCase, main as run_tests
from unittest.mock import Mock, patch

import main
from management import COLUMNS, ManagementReader, TableFragment
from profile_edit import ProfileWriter


def response(data: dict | None = None, html: str = ""):
    body = html.encode() if data is None else json.dumps(data).encode()
    return SimpleNamespace(status_code=200, url="https://beta82.pospal.cn/Setting/Info", content=body,
                           headers={"Content-Type": "text/html" if data is None else "application/json"})


def client():
    c = main.PospalClient()
    c.account_origin = "https://beta82.pospal.cn"
    c.INFO_URL = c.account_origin + "/Setting/Info"
    c._catalog_store_id = Mock(return_value="123")
    c._request = Mock()
    return c


def cashiers(count: int = 1) -> str:
    return "".join('<tr data-id="%s"><td data-col="jobNumber">%s</td><td>离线员工</td><td>收银</td><td>测试店</td><td data-col="password">NEVER-COPY-PASSWORD</td><td>0012345</td><td>2026-01-01</td><td>启用</td><td>编辑 删除</td></tr>' % (i, str(i).zfill(4)) for i in range(count))


def payments() -> str:
    return '<table><tr>' + ''.join('<th>'+h+'</th>' for h in ('操作','排序','支付方式','支付编码','是否用于收款','是否用于会员充值','费率或折扣','计入折扣类型','使用门店','创建时间')) + '</tr><tr><td>删除 编辑</td><td>0</td><td>离线支付</td><td>0001</td><td>是</td><td>否</td><td>0.95</td><td>-</td><td>离线店</td><td>2026-01-01</td></tr></table>'


class ManagementTests(TestCase):
    def setUp(self):
        self.c = client()
        self.addCleanup(self.c.session.close)
        self.reader = ManagementReader(self.c)

    def test_cashier_complete_fragment_more_than_one_web_page_and_no_password(self):
        self.c._request.return_value = response({'successed': True, 'view': cashiers(53)})
        rows = self.reader.fetch('cashiers')
        self.assertEqual(len(rows), 53)
        self.assertEqual(rows[0]['number'], '0000')
        self.assertEqual(rows[0]['phone'], '0012345')
        self.assertNotIn('NEVER-COPY-PASSWORD', str(rows))
        self.assertNotIn('删除', str(rows))
        self.assertEqual(self.c._request.call_count, 1)
        self.assertEqual(self.c._request.call_args.args[1], self.c.account_origin+'/Cashier/LoadCashiersV2')

    def test_payment_fields_preserve_raw_discount_and_full_list(self):
        self.c._request.return_value = response({'successed': True, 'contentView': payments()})
        rows = self.reader.fetch('payments')
        self.assertEqual(rows[0]['rate'], '0.95')
        self.assertEqual(rows[0]['code'], '0001')
        self.assertEqual(rows[0]['receivable'], '是')
        self.assertNotIn('删除', str(rows))

    def test_tables_fetch_every_area_and_does_not_guess_state_codes(self):
        self.c._request.side_effect = [response(html='<input id="areaAndTableType" value="0">'),
            response({'successed':True,'view':'<table><tr data="1"><td>区域甲</td></tr><tr data="2"><td>区域乙</td></tr></table>'}),
            response({'successed':True,'area':{'name':'区域甲','tables':[{'number':'001','name':'桌一','enable':1,'tableState':9,'seatingQuantity':0,'seatingFee':'0.00'}]}}),
            response({'successed':True,'area':{'name':'区域乙','tables':[{'number':'002','name':'桌二','enable':0,'tableState':0}]}})]
        rows = self.reader.fetch('tables')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['number'], '001')
        self.assertEqual(rows[0]['fee'], '0.00')
        self.assertEqual(rows[0]['state'], '9')
        self.assertEqual(rows[1]['enabled'], '否')
        self.assertEqual(self.c._request.call_args_list[-1].kwargs['data']['areaUid'], '2')

    def test_printers_merge_store_and_native_types_with_verified_enums(self):
        self.c._request.side_effect = [response({'successed':True,'printerList':[{'name':'厨打','printSize':0,'printType':1,'portTypeRule':'{"portType":1,"portValue":"192.0.2.1"}'}]}),
            response({'successed':True,'printers':[{'name':'本地票据','printSize':1,'printSort':0,'clientPrintTypeRule':'[{"clientPrintType":5}]'}], 'clientPrinterPrintTypes':[{'value':5,'text':'结账单'}]})]
        rows = self.reader.fetch('printers')
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['size'],'58mm')
        self.assertEqual(rows[0]['print_type'],'一单一切')
        self.assertEqual(rows[1]['print_type'],'结账单')
        self.assertEqual(rows[1]['sort'],'按下单顺序')

    def test_missing_schema_and_expired_auth_are_not_reported_empty(self):
        self.c._request.return_value=response({'successed':True,'unexpected':[]})
        with self.assertRaises(ValueError):self.reader.fetch('cashiers')
        self.c._request.return_value=response(html='<script src="website.account.login.js"></script>')
        with self.assertRaises(main.PospalError):self.reader.fetch('cashiers')

    def test_empty_and_cancelled_results(self):
        self.c._request.return_value=response({'successed':True,'view':''})
        self.assertEqual(self.reader.fetch('cashiers'),[])
        self.c.abort()
        with self.assertRaises(main.OperationCancelled):self.reader.fetch('cashiers')


class ProfileWriteTests(TestCase):
    def setUp(self):
        self.c=client()
        self.addCleanup(self.c.session.close)
        self.c.get_info=Mock(return_value={'username':'offline-user','store_name':'新店名'})
        self.writer=ProfileWriter(self.c)

    def test_save_name_and_phone_use_observed_contract_then_read_real_info(self):
        self.c._request.return_value=response({'successed':True})
        result=self.writer.save('store_name',' 新店名 ')
        self.assertEqual(self.c._request.call_args.kwargs['data'],{'attribute':'company','value':'新店名'})
        self.assertIs(result['info'],self.c.get_info.return_value)
        self.writer.save('contact_phone','0012345')
        self.assertEqual(self.c._request.call_args.kwargs['data'],{'attribute':'tel','value':'0012345'})

    def test_no_password_or_verification_bypass_for_mobile(self):
        self.c._request.side_effect=[response(html='<input id="bindTel" value="13800000000">'),response({'successed':True}),response({'successed':True})]
        self.writer.save('bound_mobile','13900000000',password='offline-pwd',old_code='111111',new_code='222222',method='mobileNO')
        self.assertEqual(self.c._request.call_args_list[1].kwargs['data'],{'password':'offline-pwd','mobileNOCode':'111111'})
        self.assertEqual(self.c._request.call_args_list[2].kwargs['data']['verifyCode'],'222222')
        self.assertEqual(self.c._request.call_args_list[2].args[1],self.c.account_origin+'/Setting/UpdateMobileNOWithVerifyCode')

    def test_missing_old_code_cannot_submit(self):
        self.c._request.return_value=response(html='<input id="storeEmail" value="old@example.invalid">')
        with self.assertRaises(ValueError):self.writer.save('bound_email','new@example.invalid',password='offline',new_code='123456')
        self.assertEqual(self.c._request.call_count,1)
        self.c.get_info.assert_not_called()

    def test_email_verification_sends_expected_fields(self):
        self.c._request.side_effect=[response(html='<input id="storeEmail" value="old@example.invalid">'),response({'successed':True}),response({'successed':True})]
        self.writer.save('bound_email','new@example.invalid',password='offline-pwd',old_code='123',new_code='456')
        payload=self.c._request.call_args.kwargs['data']
        self.assertEqual(payload['email'],'new@example.invalid')
        self.assertEqual(payload['oldEditType'],'email')
        self.assertEqual(payload['oldVerifyCode'],'123')

    def test_verified_session_does_not_replay_single_use_original_otp(self):
        self.c._request.side_effect=[response(html='<input id="storeEmail" value="old@example.invalid">'),response({'successed':True}),response({'successed':True})]
        self.writer.authorize('email','offline-pwd','123')
        ProfileWriter(self.c).save('bound_email','new@example.invalid',password='offline-pwd',old_code='123',new_code='456')
        self.assertEqual(self.c._request.call_count,3)
        self.assertTrue(self.c._request.call_args_list[1].args[1].endswith('/Setting/ValidateStorePassword'))
        self.assertTrue(self.c._request.call_args_list[2].args[1].endswith('/Setting/UpdateEmailWithVerifyCode'))
        self.assertIsNone(self.c._profile_verified)

    def test_address_requires_valid_coordinates_and_serializes_observed_model(self):
        with self.assertRaises(ValueError):self.writer.save('contact_address','测试路')
        self.c._request.side_effect=[response(html='<input id="hf_storeId" value="123">'),response({'successed':True})]
        self.writer.save('contact_address','测试路',province='上海',city='测试区',latitude='31',longitude='121')
        data=self.c._request.call_args.kwargs['data']
        model=json.loads(data['userAddress'])
        self.assertEqual(data['userId'],'123')
        self.assertEqual(model['city'],'上海')
        self.assertEqual(model['district'],'测试区')
        self.assertEqual(model['longitude'],121)

    def test_sms_captcha_boundary_and_email_code_endpoints(self):
        with self.assertRaises(ValueError):self.writer.send_code('mobileNO','13900000000')
        self.c._request.assert_not_called()
        self.c._request.return_value=response({'successed':True})
        self.writer.send_code('email','new@example.invalid')
        self.assertEqual(self.c._request.call_args.kwargs['data'],{'email':'new@example.invalid'})
        self.writer.send_code('email',old=True)
        self.assertTrue(self.c._request.call_args.args[1].endswith('/Setting/GetOldVerifyCodeForUpdateEmail'))

    def test_write_failure_never_echoes_server_secrets_or_retries(self):
        self.c._request.return_value=response({'successed':False,'msg':'offline-pwd 111111 cookie=secret'})
        with self.assertRaises(ValueError) as error:self.writer.save('store_name','新店名')
        self.assertNotIn('offline-pwd',str(error.exception))
        self.assertEqual(self.c._request.call_count,1)
        self.c.get_info.assert_not_called()

    def test_accepted_save_readback_failure_is_not_retried(self):
        self.c._request.return_value=response({'successed':True})
        self.c.get_info.side_effect=RuntimeError('private backend data')
        with self.assertRaisesRegex(ValueError,'后台已接受保存'):self.writer.save('store_name','新店名')
        self.assertEqual(self.c._request.call_count,1)


class BackendUiTests(TestCase):
    def setUp(self):
        with patch.object(main,'load_config',return_value={}):self.app=main.App(silent_smoke=True)
        self.addCleanup(self.app.destroy)
        self.addCleanup(self.app.reset_client)
        self.frame=self.app.main_frame
        self.pending=[]
        self.app.async_runner.submit=lambda *args:self.pending.append(args)
        self.app.async_runner.submit_progress=lambda work, good, bad, progress: self.pending.append((lambda: work(progress),good,bad))
        with patch.object(self.frame,'_on_refresh_product_total'):
            self.frame._on_logged_in({'username':'offline-user','register_date':'2026','current_industry':'餐饮行业','store_name':'旧店名','trial_available':False})
        self.app.username='offline-user'
        self.c=client();self.app._client=self.c

    def complete(self,index=-1):
        work,good,bad=self.pending[index]
        try:r=work()
        except Exception as exc:bad(exc)
        else:good(r)
        self.app.update()

    def test_four_panels_fetch_filter_no_duplicates_and_independent_scrollbars(self):
        self.c._request.return_value=response({'successed':True,'view':cashiers(53)})
        self.frame._fetch_management('cashiers');self.frame._fetch_management('cashiers')
        self.assertEqual(len(self.pending),1)
        self.complete()
        widgets=self.frame._management_widgets['cashiers']
        self.assertEqual(len(widgets['tree'].get_children()),53)
        widgets['search'].set('0001');self.app.update()
        self.assertEqual(len(widgets['tree'].get_children()),1)
        self.assertEqual(len(self.frame.backend_pane.tabs()),4)
        self.assertEqual(self.frame.catalog_pane.tab(self.frame.product_panel,'text'),'商品资料')
        self.assertFalse(self.app.winfo_ismapped())

    def test_stop_and_logout_drop_old_results_and_clear_private_rows(self):
        self.c._request.return_value=response({'successed':True,'view':cashiers()})
        self.frame._fetch_management('cashiers');old=self.pending[-1]
        self.frame._stop_all_operations()
        old[1]([{'name':'must-not-appear'}])
        self.assertEqual(self.frame._management_rows.get('cashiers'),[])
        self.frame._on_logged_out()
        self.assertEqual(self.frame._management_rows,{})
        self.frame._fetch_management('cashiers')
        self.assertEqual(len(self.pending),1)
        self.assertIn('请先登录',self.frame.status_var.get())

    def _open_name(self):
        with patch.object(self.frame,'_place_child_window',side_effect=lambda w,*args:w.withdraw()):self.frame._open_profile_editor('store_name')
        window=self.frame._profile_windows[-1]
        def walk(w):
            for child in w.winfo_children():
                yield child
                yield from walk(child)
        button=next(w for w in walk(window) if w.winfo_class()=='TButton' and w.cget('text')=='保存到后台')
        return window,button

    def test_profile_editor_cancel_does_not_write_and_confirm_refreshes(self):
        window,button=self._open_name()
        with patch('backend_ui.messagebox.askyesno',return_value=False):button.invoke()
        self.assertEqual(self.pending,[])
        self.c._request.return_value=response({'successed':True})
        self.c.get_info=Mock(return_value={'username':'offline-user','store_name':'保存后的门店','current_industry':'餐饮行业'})
        with patch('backend_ui.messagebox.askyesno',return_value=True):button.invoke();button.invoke()
        self.assertEqual(len(self.pending),1)
        self.complete()
        self.assertEqual(self.frame.profile_vars['store_name'].get(),'保存后的门店')
        self.assertFalse(window.winfo_exists())

    def test_stop_during_save_warns_may_have_reached_server_and_closes_editor(self):
        window,button=self._open_name()
        with patch('backend_ui.messagebox.askyesno',return_value=True):button.invoke()
        self.frame._stop_all_operations()
        self.assertFalse(window.winfo_exists())
        self.assertIn('可能已生效',self.frame.status_var.get())
        self.assertFalse(self.frame._busy)
        self.pending[-1][1]({'info':{'store_name':'stale'},'message':'old'})
        self.assertNotEqual(self.frame.profile_vars['store_name'].get(),'stale')

    def test_real_async_queue_keeps_ui_progress_on_main_thread(self):
        import threading
        import time
        # Restore the real runner for this integration check; no network is allowed.
        del self.app.async_runner.submit
        del self.app.async_runner.submit_progress
        ui_thread=threading.get_ident()
        worker_threads=[]
        callback_threads=[]
        self.c._request.return_value=response({'successed':True,'view':cashiers(4)})
        original=ManagementReader.fetch
        def read(reader,kind,progress=None):
            worker_threads.append(threading.get_ident())
            return original(reader,kind,progress)
        loaded=self.frame._management_loaded
        def callback(*args):
            callback_threads.append(threading.get_ident())
            return loaded(*args)
        with patch.object(ManagementReader,'fetch',read),patch.object(self.frame,'_management_loaded',side_effect=callback):
            self.frame._fetch_management('cashiers')
            deadline=time.monotonic()+3
            while self.frame._management_tokens and time.monotonic()<deadline:
                self.app.update()
                time.sleep(0.01)
        self.assertTrue(worker_threads)
        self.assertTrue(all(t!=ui_thread for t in worker_threads))
        self.assertEqual(callback_threads,[ui_thread])
        self.assertEqual(len(self.frame._management_widgets['cashiers']['tree'].get_children()),4)

    def test_industry_editor_reuses_existing_panel(self):
        with patch.object(self.frame,'_enter_edit') as enter:self.frame._open_profile_editor('profile_industry')
        enter.assert_called_once_with()
        self.assertEqual(self.frame._profile_windows,[])


if __name__=='__main__':run_tests()
