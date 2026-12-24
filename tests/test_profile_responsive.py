"""Geometry, cancellation and slow IO regression on the isolated desktop."""
from __future__ import annotations

import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main
from address_native import NativeAddress
from binding_native import BindingError


def response(payload=None, html=""):
    return SimpleNamespace(status_code=200, url="https://beta82.pospal.cn/Setting/Info",
        content=(json.dumps(payload) if payload is not None else html).encode())


class AddressContractTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(account_origin="https://beta82.pospal.cn")
        self.flow = NativeAddress(self.client)
        self.client._request.side_effect = [response(html='<input id="hf_storeId" value="10"><input id="hd_dbAddress" value="测试省测试市路1号">'),
            response({"successed": True, "location": {"latitude": 31, "longitude": 121}}),
            response(html="var GP = ['测试', '海外']; var GT = [['测试'], []];")]

    def test_read_is_dynamic_and_does_not_save(self):
        data = self.flow.load()
        self.assertEqual(data['province'], '测试')
        self.assertEqual(data['detail'], '路1号')
        self.assertEqual(data['latitude'], 31)
        self.assertEqual([c.args[1] for c in self.client._request.call_args_list],
            ['https://beta82.pospal.cn/Setting/Info', 'https://beta82.pospal.cn/Setting/GetUserLocation', 'https://beta82.pospal.cn/scripts/provincesdata.js'])

    def test_search_and_explicit_save_contract_only_refreshes_profile(self):
        self.flow.load()
        self.client._request.side_effect = [response({'successed':True,'aroundInfoItemList':[{'title':'离线候选','lat':31,'lng':121}]}),
            response(html='<input id="hf_storeId" value="10">'), response({'successed':True})]
        self.assertEqual(len(self.flow.search('测试路','测试省测试市')),1)
        model={'isOverseas':False,'country':'中国','province':'测试','city':'测试','address':'路2号',
               'newAddress':'测试省测试市路2号','latitude':31,'longitude':121}
        result=self.flow.save(model)
        payload=self.client._request.call_args.kwargs['data']
        self.assertEqual(payload['userId'],'10')
        self.assertEqual(json.loads(payload['userAddress']),model)
        self.assertEqual(result['info'], self.client.get_basic_profile.return_value)
        self.client.get_info.assert_not_called()
        with self.assertRaises(BindingError): self.flow.save(model)

    def test_invalid_coords_cancel_and_account_scope_prevent_write(self):
        self.flow.load()
        count=self.client._request.call_count
        with self.assertRaises(BindingError): self.flow.save({'address':'x','city':'c','latitude':float('nan'),'longitude':121})
        self.assertEqual(self.client._request.call_count,count)
        self.client.account_origin='https://beta99.pospal.cn'
        with self.assertRaises(BindingError): self.flow.search('测试','')
        self.client.account_origin=self.flow.origin
        self.flow.cancel()
        with self.assertRaises(BindingError): self.flow.search('测试','')

    def test_timeout_write_is_not_retried(self):
        self.flow.load()
        self.client._request.side_effect=[response(html='<input id="hf_storeId" value="10">'),TimeoutError()]
        model={'isOverseas':True,'address':'x','newAddress':'海外省市x'}
        with self.assertRaises(BindingError): self.flow.save(model)
        count=self.client._request.call_count
        with self.assertRaises(BindingError): self.flow.save(model)
        self.assertEqual(self.client._request.call_count,count)

    def test_unverified_region_data_fails_closed(self):
        self.client._request.side_effect = [response(html='<input id="hf_storeId" value="10">'),
            response({'successed':True,'location':None}),response(html='var GP = execute(); var GT = [];')]
        with self.assertRaises(BindingError):self.flow.load()
        self.assertFalse(self.flow.ready)
        with self.assertRaises(BindingError): self.flow.save({'isOverseas':True,'address':'x'})

    def test_server_rejection_is_not_success(self):
        self.flow.load()
        self.client._request.side_effect=[response(html='<input id="hf_storeId" value="10">'),response({'successed':False,'msg':'离线拒绝'})]
        with self.assertRaisesRegex(BindingError,'离线拒绝'):
            self.flow.save({'isOverseas':True,'address':'x','newAddress':'海外省市x'})
        self.client.get_basic_profile.assert_not_called()



class ResponsiveProfileTests(unittest.TestCase):
    def setUp(self):
        with patch.object(main,'load_config',return_value={}):
            self.app=main.App(silent_smoke=True)
        # Mapping occurs only on the runner's isolated desktop, never the input desktop.
        self.app.deiconify()
        self.app.geometry('960x800')
        self.frame=self.app.main_frame
        self.frame._logged_in=True
        self.frame.info={'username':'offline'}
        self.client=Mock(account_origin='https://beta82.pospal.cn')
        self.app._client=self.client
        self.app.update()
        self.addCleanup(self.app._on_close)

    def settle(self):
        self.app.update_idletasks()
        self.app.update()

    def test_email_steps_long_status_and_cancel_keep_geometry_stable(self):
        with patch.object(self.app.async_runner,'submit'):
            before=(self.app.winfo_width(),self.app.winfo_height(),self.frame.catalog_pane.winfo_y(),self.frame.catalog_pane.winfo_height())
            self.frame._open_profile_editor('bound_email')
            form=self.frame._binding_form
            form.flow.ready=True
            form.flow.requires_old=True
            form.flow.original='offline@example.invalid'
            for phase in (1,2,3,1):
                form.phase=phase
                form._render()
                form.status.set('离线状态提示'*100)
                self.settle()
                self.assertEqual(before,(self.app.winfo_width(),self.app.winfo_height(),self.frame.catalog_pane.winfo_y(),self.frame.catalog_pane.winfo_height()))
                self.assertGreater(self.frame.profile_view.canvas.winfo_width(),100)
                self.assertLessEqual(form.inputs[0].winfo_width() if form.inputs else 0,self.frame.profile_frame.winfo_width())
            form.cancel()
            self.settle()
            self.assertEqual(before,(self.app.winfo_width(),self.app.winfo_height(),self.frame.catalog_pane.winfo_y(),self.frame.catalog_pane.winfo_height()))

    def test_viewports_fit_multiple_sizes_and_mousewheel_reaches_overflow(self):
        from ui_scroll import route_wheel
        for width, height in ((960,800),(1200,900)):
            self.app.geometry(f'{width}x{height}')
            self.settle()
            self.assertEqual((self.app.winfo_width(),self.app.winfo_height()),(width,height))
            self.assertLessEqual(self.frame.profile_view.winfo_width(),self.frame.profile_frame.winfo_width())
            self.assertLessEqual(self.app.content_view.canvas.winfo_width(),width)
            self.assertLessEqual(self.frame.status_bar.winfo_y()+self.frame.status_bar.winfo_height(),self.frame.winfo_height())
            self.assertGreater(self.frame.catalog_pane.winfo_height(),100)
            self.assertGreater(self.frame.status_bar.winfo_height(),16)
        with patch.object(self.app.async_runner,'submit'):
            self.frame._open_profile_editor('bound_email')
            form=self.frame._binding_form
            form.status.set('长提示\n'*40)
            self.settle()
            self.assertEqual(route_wheel(SimpleNamespace(widget=form.status_label,delta=-120)),'break')
            self.assertGreater(self.frame.profile_view.canvas.yview()[0],0)
            form.cancel()

    def test_address_candidates_can_expand_and_shrink_without_resizing_window(self):
        with patch.object(self.app.async_runner, 'submit'):
            self.frame._open_profile_editor('contact_address')
            form = self.frame._binding_form
            self.settle()
            initial_size = (self.app.winfo_width(), self.app.winfo_height())
            self.assertEqual(form.tree.cget('height'), 3)
            self.assertEqual(form.candidates_toggle.cget('text'), '展开候选')

            form.toggle_candidates()
            self.settle()
            self.assertEqual(form.tree.cget('height'), 8)
            self.assertEqual(form.candidates_toggle.cget('text'), '收起候选')
            self.assertEqual((self.app.winfo_width(), self.app.winfo_height()), initial_size)

            form.toggle_candidates()
            self.assertEqual(form.tree.cget('height'), 3)
            self.assertEqual(form.candidates_toggle.cget('text'), '展开候选')
            form.cancel()

    def test_address_slow_read_can_cancel_without_blocking_or_late_callback(self):
        started=threading.Event()
        release=threading.Event()
        finished=threading.Event()
        def slow(_self):
            started.set()
            release.wait(1)
            finished.set()
            return {'province':'离线','city':'离线','detail':'迟到','latitude':31,'longitude':121}
        beats=[]
        def beat():
            beats.append(time.monotonic())
            if not release.is_set(): self.app.after(10,beat)
        with patch.object(NativeAddress,'load',slow):
            self.frame._open_profile_editor('contact_address')
            form=self.frame._binding_form
            self.app.after(10,beat)
            until=time.monotonic()+0.22
            while time.monotonic()<until:
                self.app.update();time.sleep(0.002)
            self.assertTrue(started.is_set())
            self.assertGreater(len(beats),5)
            self.assertLess(max(b-a for a,b in zip(beats,beats[1:])),0.16)
            form.cancel()
            release.set()
            self.assertTrue(finished.wait(1))
            self.settle()
            self.assertIsNone(self.frame._binding_form)
            self.assertEqual(self.frame.profile_vars['contact_address'].get(), '-')

    def test_address_successful_save_closes_editor_and_refreshes_profile(self):
        pending = []
        with patch.object(self.app.async_runner, 'submit', side_effect=lambda *args: pending.append(args)), \
                patch('address_native_ui.messagebox.askyesno', return_value=True):
            self.frame._open_profile_editor('contact_address')
            form = self.frame._binding_form
            pending.clear()
            form.busy = False
            form.flow.ready = True
            form.flow.uid = '10'
            form._loaded({'province': 'Test', 'city': 'Test', 'detail': 'Original',
                          'latitude': 31, 'longitude': 121, 'regions': {'Test': ['Test']}})
            form.save()
            self.assertEqual(len(pending), 1)
            _, done, _ = pending.pop()
            done({'info': {'contact_address': 'Saved address'}, 'message': 'success'})
            self.assertIsNone(self.frame._binding_form)
            self.assertEqual(self.frame.profile_vars['contact_address'].get(), 'Saved address')
            self.assertFalse(form.frame.winfo_exists())

    def test_address_slow_save_is_single_flight_and_switch_discards_result(self):
        pending=[]
        with patch.object(self.app.async_runner,'submit',side_effect=lambda *args:pending.append(args)), patch('address_native_ui.messagebox.askyesno',return_value=True):
            self.frame._open_profile_editor('contact_address')
            form=self.frame._binding_form
            pending.clear()
            form.busy=False
            form.flow.ready=True
            form.flow.uid='10'
            form._loaded({'province':'测试','city':'测试','detail':'原地址','latitude':31,'longitude':121,'regions':{'测试':['测试']}})
            form.save();form.save()
            self.assertEqual(len(pending),1)
            self.assertEqual(str(form.next['state']),'disabled')
            _,done,_=pending.pop()
            self.frame.info={'username':'different-offline-account'}
            done({'info':{'contact_address':'迟到'},'message':'success'})
            self.assertEqual(self.frame.profile_vars['contact_address'].get(), '-')
            form.cancel()

    def test_address_edit_invalidates_old_location_and_cannot_save_guess(self):
        with patch.object(self.app.async_runner,'submit'),patch('address_native_ui.messagebox.askyesno') as confirm:
            self.frame._open_profile_editor('contact_address')
            form=self.frame._binding_form
            form.busy=False
            form.flow.uid='10'
            form.flow.ready=True
            form._loaded({'province':'测试','city':'测试','detail':'原地址','latitude':31,'longitude':121})
            form.variables['detail'].set('新地址')
            form.save()
            confirm.assert_not_called()
            self.assertEqual(form.coords,(None,None))
            self.assertIn('定位',form.status.get())
            form.cancel()


if __name__=='__main__':unittest.main()
