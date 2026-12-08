"""Offline permission contracts; synthetic employees contain no real account data."""
from __future__ import annotations
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from cashier_permissions import (CashierPermissionService, PermissionError, REVERSED, _semantic,
                                 parse_permissions, uid)
from management import ManagementReader

B = "1382324675028873891"
R = "1356752338915953766"
HTML = '''<script>var hasSeparateMingPanCashierAuth=false;var hasEditProfitAuth=true;</script>
<input id="hd_hasEnterpriseProductRequestDiscountAmountLimitAuth" value="0">
<div id="authSettingDiv"><div class="topNav">
<div class="navItem" data-type="client">收银端</div><div class="navItem" data-type="mobileWork">移动作业</div>
<div class="navItem" data-type="cloud">云端权限</div><div class="navItem" data-type="supply">供应链权限</div>
<div class="navItem" data-type="myShop">我的店铺</div><div class="navItem" data-type="productData">商品数据</div></div>
<div id="clientAuth" class="authDiv" data-type="client"><div class="subNav">
<div class="navItem" data-subtype="all">全部</div><div class="navItem" data-subtype="client_cg">常规</div></div>
<div class="subMenuArea" data-subtype="client_cg"><li class="groupAuth">常规权限<input type="checkbox"></li>
<li><input type="checkbox" class="option" value="cashAuth" data-text="允许收银"></li>
<li><input type="checkbox" class="option" id="auth_inputAmount" value="1382324675028873891" data-text="盲交"></li>
<li><input type="checkbox" class="option" id="auth_showHandoverDetail" value="details" data-text="交接班显示明细"></li>
<li><input type="checkbox" class="option unselect_for_all" id="omitted" value="1356752338915953766" data-text="允许免税"></li>
<li><input type="checkbox" class="option" id="auth_stockTaking" value="stock" data-text="盘点"></li>
<li style="display:none"><input type="checkbox" class="option" id="auth_showStock" value="show-stock" data-text="明盘"></li>
<li><input type="checkbox" class="option" id="auth_editProductAuth" value="edit" data-text="编辑商品"></li>
<li><input type="checkbox" class="option" id="auth_viewProductAuth" value="view" data-text="仅查看商品"></li>
<li><input type="checkbox" class="option" id="auth_deleteProductAuth" value="delete" data-text="删除商品"></li>
<li><input type="checkbox" class="option" id="cb_limitRoundingMaxAmount" value="limit" data-text="限制单笔抹零"></li>
<li><input type="checkbox" class="option memberDepositAuth" id="member" value="member" data-text="会员权限"></li>
<li><input type="checkbox" class="option" id="auth_stockTakingHistory" value="history" data-webvalue="687" data-text="盘点记录"></li>
<li class="html_del"><input type="checkbox" class="option" value="hidden" data-text="隐藏权限"></li>
<li><input type="checkbox" class="option" value="denied" data-text="被隐藏权限"></li>
<li><input type="checkbox" class="option" value="locked" disabled data-text="锁定权限"></li>
<li><input type="checkbox" class="option" value="100,101" data-text="组合权限"></li></div>
<div data-subtype="client_jg"><input id="edit_lowestDiscount" type="text"><input id="edit_lowestDiscountPrice" type="text">
<input id="edit_limitRoundingMaxAmount" type="text"><input id="edit_cancelTicketDaysLimit" type="text"></div></div>
<div class="authDiv" id="mobileWorkAuthDiv" data-type="mobileWork"><div class="subMenuArea"><li><input class="option" type="checkbox" value="mobile" data-text="移动作业功能"></li></div></div></div>'''
WEB = '''<div class="webMenu"><li class="parentMenu" data="sale">销售</li></div><div id="webAuth"><ul data="sale">
<div class="subMenuArea"><li class="groupAuth">报表<input type="checkbox"></li><li><input class="webAuth" type="checkbox" value="687">盘点记录</li><li><input class="webAuth" type="checkbox" value="900">销售报表</li></div></ul></div>'''
MYSHOP = '''<div class="myshop-tab-nav"><div class="navItem" data="400000">我的</div></div><div class="subMenuArea" data-parent-auth="400000"><li class="groupAuth">我的权限</li><li><input class="myshop-common-auth option" type="checkbox" value="m1" data-data-type="0">允许查看报表</li><li><input class="myshop-common-auth option" type="checkbox" value="m2" data-data-type="2">自定义功能</li></div>'''
CFG = {"successed": True, "showList": ["hidden"], "hideList": ["denied"]}


def raw_employee() -> dict:
    return {"id": 12, "userId": 34, "uid": "9007199254740993001", "jobNumber": "0001", "name": "测试员工",
            "password": "synthetic-private-value", "tel": "00123", "enable": 1, "authFrontend": True, "authBackend": False,
            "clientLoginType": 0, "allowMyShopLoginAuth": 1, "limitProductAuth": 0, "manageStoreType": 1,
            "ManageStoreIds": [34, 35], "cashierExt": {"unknown": "keep", "cancelTicketDaysLimit": 3},
            "cashierAuths": [{"authUid": R}, {"authUid": "details"}, {"authUid": "unknown-grant"}, {"authUid": "member", "enable": 0}],
            "cashierWebAuths": [{"id": 1, "webMenuId": 999, "enable": 1}],
            "myShopCommonAuths": [{"authUid": "m1", "dataType": 0, "enable": 1}],
            "CashierProductAuths": [], "CashierEmployeeRoles": [], "GiftProducts": [], "OrderHiddenCategoryUids": [],
            "createdDatetime": "old", "updatedDatetime": "old"}


def document(raw: dict | None = None, locked: bool = False):
    return parse_permissions(HTML, raw or raw_employee(), {"cloud": WEB, "supply": WEB, "myShop": MYSHOP}, CFG, locked)


def service():
    client = SimpleNamespace(account_origin="https://beta82.pospal.cn", _raise_if_cancelled=Mock(), session=SimpleNamespace(headers={}))
    result = CashierPermissionService(client)
    result._raw = raw_employee(); result.document = document(result._raw)
    result.cashier_id, result.user_id = "12", "34"
    return result


class PermissionModelTests(unittest.TestCase):
    def test_real_categories_groups_dynamic_subtabs_and_no_secrets(self):
        d = document()
        self.assertEqual(len(d.categories), 6)
        self.assertEqual(d.subtabs['myShop']['400000'], '我的')
        self.assertEqual(d.subtabs['cloud']['sale'], '销售')
        self.assertNotIn('synthetic-private-value', repr(d))
        self.assertNotIn('00123', repr(d))
        self.assertTrue(any(o.group == '常规权限' for o in d.options))

    def test_reverse_check_and_payload_direction(self):
        s = service(); d = deepcopy(s.document)
        self.assertFalse(d.selected[d.by_id('omitted').key])
        d.set_option(d.by_id('omitted').key, True)
        payload, _ = s.build_payload(d.snapshot())
        self.assertNotIn(R, {uid(x) for x in payload['cashierAuths']})
        self.assertIn('unknown-grant', {uid(x) for x in payload['cashierAuths']})

    def test_all_includes_official_omissions_and_has_one_mutual_mode(self):
        d = document()
        d.select_all([o for o in d.options if o.category == 'client'], True)
        self.assertTrue(d.selected[d.by_id('omitted').key])
        self.assertFalse(d.checked('auth_inputAmount')); self.assertTrue(d.checked('auth_showHandoverDetail'))
        self.assertTrue(d.checked('auth_editProductAuth')); self.assertFalse(d.checked('auth_viewProductAuth'))
        self.assertTrue(d.checked('auth_deleteProductAuth'))

    def test_select_all_preserves_preexisting_blind_mode(self):
        raw = raw_employee(); raw['cashierAuths'] = [{'authUid': B}]
        d = document(raw); d.select_all([o for o in d.options if o.category == 'client'], True)
        self.assertTrue(d.checked('auth_inputAmount')); self.assertFalse(d.checked('auth_showHandoverDetail'))

    def test_manually_choose_mutual_permission_cancels_other(self):
        d = document(); d.set_option(d.by_id('auth_inputAmount').key, True)
        self.assertFalse(d.checked('auth_showHandoverDetail'))
        d.set_option(d.by_id('auth_showHandoverDetail').key, True)
        self.assertFalse(d.checked('auth_inputAmount'))

    def test_children_enable_parent_and_cancel_parent_clears_child(self):
        d = document(); d.set_option(d.by_id('auth_showStock').key, True)
        self.assertTrue(d.checked('auth_stockTaking'))
        d.set_option(d.by_id('auth_stockTaking').key, False)
        self.assertFalse(d.checked('auth_showStock'))

    def test_separate_stock_permission_removes_dependency(self):
        d = parse_permissions(HTML.replace('hasSeparateMingPanCashierAuth=false','hasSeparateMingPanCashierAuth=true'), raw_employee(), {}, CFG)
        d.set_option(d.by_id('auth_showStock').key, True)
        self.assertFalse(d.checked('auth_stockTaking'))

    def test_all_categories_complete_and_cloud_duplicate_uses_shared_state(self):
        d = document()
        for category in ('cloud', 'supply', 'mobileWork', 'myShop'):
            leaves = [o for o in d.options if o.category == category]
            d.select_all(leaves, True)
            self.assertTrue(all(d.selected[o.key] for o in leaves))
        self.assertTrue(d.checked('auth_stockTakingHistory'))
        d.set_option('web:687', False)
        self.assertFalse(d.checked('auth_stockTakingHistory'))

    def test_visibility_config_and_real_disabled_are_respected(self):
        d = document(); labels = {o.label for o in d.options}
        self.assertIn('隐藏权限', labels); self.assertNotIn('被隐藏权限', labels)
        locked = next(o for o in d.options if o.ids == ('locked',))
        d.select_all(d.options, True); self.assertFalse(d.selected[locked.key])
        self.assertTrue(d.by_id('auth_showStock'))  # display:none is only a dependency/tab state.

    def test_locked_by_role_never_changes(self):
        d = document(locked=True); before = d.snapshot(); d.select_all(d.options, True)
        self.assertEqual(before, d.snapshot())
        d.selected['client:locked'] = True
        with self.assertRaises(PermissionError): d.validate()

    def test_explicit_enable_zero_is_retained_and_editable(self):
        s = service(); d = deepcopy(s.document); self.assertFalse(d.checked('member'))
        d.set_option(d.by_id('member').key, True)
        p, _ = s.build_payload(d.snapshot())
        self.assertEqual(next(x for x in p['cashierAuths'] if uid(x)=='member')['enable'], 1)

    def test_combined_uids_and_large_uid_are_never_floats(self):
        s = service(); d = deepcopy(s.document)
        o = next(o for o in d.options if o.ids == ('100','101'))
        d.set_option(o.key, True); p, _ = s.build_payload(d.snapshot())
        self.assertTrue({'100','101'} <= {uid(x) for x in p['cashierAuths']})
        self.assertEqual(uid({'authUid': 9007199254740993000, 'txtAuthUid':'9007199254740993001'}), '9007199254740993001')

    def test_no_change_is_semantically_identical_and_sensitive_values_private(self):
        s = service(); p, _ = s.build_payload(s.document.snapshot())
        self.assertEqual(_semantic(p), _semantic(s._raw))
        self.assertNotIn('password', repr(s.document))

    def test_numeric_parameters_preserve_unknown_ext_and_protected_fields(self):
        s = service(); d = deepcopy(s.document); d.values['lowestDiscount'] = '80'
        p, _ = s.build_payload(d.snapshot())
        self.assertEqual(p['cashierExt']['lowestDiscount'], '80'); self.assertEqual(p['cashierExt']['unknown'], 'keep')
        for key in ('password','tel','jobNumber','name','enable','ManageStoreIds'):
            self.assertEqual(p[key], s._raw[key])

    def test_numeric_validation_rounding_limits_and_days(self):
        d = document()
        for key, value in (('lowestDiscount','101'),('lowestDiscount','9.5'),('lowestDiscountPrice','-1'),('cancelTicketDaysLimit','0.5'),('lowestDiscount','NaN')):
            d.reset(); d.values[key] = value
            with self.assertRaises(PermissionError, msg=key):d.validate()
        d.reset(); d.set_option(d.by_id('cb_limitRoundingMaxAmount').key, True)
        with self.assertRaises(PermissionError): d.validate()
        d.values['limitRoundingMaxAmount'] = '0.50'; d.validate()

    def test_scopes_are_named_and_unknown_scope_is_not_silently_dropped(self):
        s = service(); s.document.choices['CashierProductAuths']=[('0','无'),('111','食品')]
        d = deepcopy(s.document); d.settings['limitProductAuth']='1'; d.ranges['CashierProductAuths']=['111']
        p, _ = s.build_payload(d.snapshot()); self.assertEqual(p['CashierProductAuths'],[{'categoryUid':'111'}])
        d.ranges['CashierProductAuths']=['not-returned']
        with self.assertRaises(PermissionError):s.build_payload(d.snapshot())

    def test_myshop_payload_type_zero_disabled_and_custom_type_two_omitted(self):
        s=service();d=deepcopy(s.document); d.set_option('myshop:0:m1',False)
        p,_=s.build_payload(d.snapshot())
        self.assertIn({'authUid':'m1','dataType':0,'enable':0},p['myShopCommonAuths'])
        self.assertFalse(any(x['dataType']==2 for x in p['myShopCommonAuths']))

    def test_no_pii_in_change_preview_and_snapshot(self):
        d=document();d.set_option(d.by_id('omitted').key,True)
        self.assertNotIn('synthetic-private-value',repr(d.snapshot())+repr(d.changes()))
        self.assertTrue(any('允许免税' in x for x in d.changes()))

    def test_reset_restores_every_category_and_parameter(self):
        d=document();before=d.snapshot();d.select_all(d.options,True);d.values['lowestDiscount']='80';d.reset()
        self.assertEqual(d.snapshot(),before)

    def test_wire_shape_requires_mapping_empty_arrays_and_no_read_only_navigation(self):
        s=service();p,d=s.build_payload(s.document.snapshot());wire=s.wire_payload(p,d)
        self.assertTrue(wire['CashierAuthUidTextMapping']);self.assertEqual(wire['AssignPaymentCodes'],[])
        self.assertEqual(wire['AssignPromotionRules'],[]);self.assertNotIn('CashierEmployeeRoles',wire)
        self.assertEqual(wire['password'],s._raw['password'])

    def test_broken_document_and_hidden_flag_block_before_save(self):
        with self.assertRaises(PermissionError):parse_permissions('<html/>',raw_employee(),{},CFG)
        s=service();bad=s.document.snapshot();bad['password']='leak'
        with self.assertRaises(PermissionError):s.build_payload(bad)


class SaveLifecycleTests(unittest.TestCase):
    def test_conflict_rejects_before_any_write(self):
        s=service();current=deepcopy(s._raw);current['tel']='changed'
        s._read=Mock(return_value=current);s._post=Mock()
        with self.assertRaisesRegex(PermissionError,'其他操作修改'):s.save(s.document.snapshot())
        s._post.assert_not_called()

    def test_success_is_only_after_write_and_real_readback(self):
        s=service();s._read=Mock(return_value=deepcopy(s._raw));s._post=Mock(return_value={'successed':True})
        result=s.save(s.document.snapshot())
        self.assertIn('已重新读取并核对',result);self.assertEqual(s._read.call_count,2)
        self.assertEqual(sum(c.args[0]=='/Cashier/SaveCashier' for c in s._post.call_args_list),1)

    def test_changed_checkbox_roundtrip_uses_expected_merged_state(self):
        s=service();d=deepcopy(s.document);d.set_option(d.by_id('omitted').key,True)
        expected,_=s.build_payload(d.snapshot());s._read=Mock(side_effect=[deepcopy(s._raw),expected]);s._post=Mock(return_value={'successed':True})
        self.assertIn('写入成功',s.save(d.snapshot()))
        sent=json.loads(next(c.args[1]['cashierJson'] for c in s._post.call_args_list if c.args[0]=='/Cashier/SaveCashier'))
        self.assertNotIn(R,{uid(x) for x in sent['cashierAuths']})

    def test_timeout_and_stop_after_submit_require_reread_no_retry(self):
        s=service();s._read=Mock(return_value=deepcopy(s._raw))
        def post(path,data):
            if path.endswith('SaveCashier'):raise TimeoutError('private-value-token')
            return {'successed':True}
        s._post=Mock(side_effect=post)
        with self.assertRaises(PermissionError) as exc:s.save(s.document.snapshot())
        self.assertTrue(s.uncertain);self.assertNotIn('private-value-token',str(exc.exception))
        with self.assertRaisesRegex(PermissionError,'重新读取'):s.save(s.document.snapshot())
        self.assertEqual(sum(c.args[0]=='/Cashier/SaveCashier' for c in s._post.call_args_list),1)

    def test_readback_mismatch_is_not_claimed_as_success(self):
        s=service();after=deepcopy(s._raw);after['enable']=0
        s._read=Mock(side_effect=[deepcopy(s._raw),after]);s._post=Mock(return_value={'successed':True})
        with self.assertRaisesRegex(PermissionError,'未能完成核对'):s.save(s.document.snapshot())
        self.assertTrue(s.uncertain)

    def test_role_policy_and_account_changes_block_before_write(self):
        s=service();s.origin='https://beta99.pospal.cn'
        with self.assertRaises(PermissionError):s.save(s.document.snapshot())
        s=service();s.close()
        with self.assertRaises(PermissionError):s._check()
        self.assertIsNone(s._raw)

    def test_server_rejection_response_never_echoes_private_json(self):
        s=service();s.client._request=Mock(return_value=SimpleNamespace(status_code=200,content=json.dumps({'successed':False,'msg':'synthetic-private-value'}).encode()))
        with self.assertRaises(PermissionError) as exc:s._post('/Cashier/SaveCashier',{})
        self.assertNotIn('synthetic-private-value',str(exc.exception))

    def test_session_expiry_html_is_a_finite_safe_failure(self):
        s=service();s.client._request=Mock(return_value=SimpleNamespace(status_code=200,content=b'<html>signin</html>'))
        with self.assertRaises(PermissionError):s._post('/Cashier/FindCashierWithAuths',{})
        self.assertEqual(s.client._request.call_count,1)

    def test_feature_check_false_is_not_a_write_failure(self):
        s = service()
        s.client._request = Mock(return_value=SimpleNamespace(status_code=200, content=b'{"successed":false}'))
        self.assertFalse(s._post('/ChainStoreStockFlow/CheckIsChainStoreSupply', {}, feature_check=True)['successed'])
        with self.assertRaises(PermissionError):
            s._post('/Cashier/SaveCashier', {})

    def test_relation_row_ids_and_timestamps_do_not_change_role_meaning(self):
        before = raw_employee()
        before['CashierEmployeeRoles'] = [{'EmployeeRoleTxtUid':'9007199254740993001','userId':34,'id':1,'updatedDatetime':'old'}]
        after = deepcopy(before)
        after['CashierEmployeeRoles'][0].update(id=2, updatedDatetime='new')
        self.assertEqual(_semantic(before), _semantic(after))
        after['password'] = 'another-synthetic-private-value'
        self.assertNotEqual(_semantic(before), _semantic(after))
        after = deepcopy(before)
        after['CashierEmployeeRoles'][0]['EmployeeRoleTxtUid'] = 'different-role'
        self.assertNotEqual(_semantic(before), _semantic(after))

    def test_role_lock_change_is_checked_before_submit(self):
        s=service();s._read=Mock(return_value=deepcopy(s._raw));s._post=Mock(return_value={'userConfig':{'configValue':'1'}})
        with self.assertRaisesRegex(PermissionError,'仅角色权限'):s.save(s.document.snapshot())
        self.assertEqual(s._post.call_count,1)

    def test_cashier_list_keeps_server_identity_and_does_not_collect_password_cell(self):
        rows=ManagementReader(None)._cashiers({'view':'<table><tr data-id="12" data-userid="34" data-uid="999"><td>0001</td><td>测试</td><td>无</td><td>门店</td><td>synthetic-private-value</td><td>-</td><td>2026</td><td>启用</td></tr></table>'})
        self.assertEqual(rows[0]['_cashier_id'],'12');self.assertEqual(rows[0]['_user_id'],'34')
        self.assertNotIn('synthetic-private-value',repr(rows))


if __name__ == '__main__':unittest.main()
