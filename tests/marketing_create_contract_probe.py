"""Isolated, opt-in official create builder inspection. Never invokes a save function."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sys
import threading
import time
from urllib.parse import urlsplit


def main() -> int:
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from mobile_verification import connect_test_desktop
    connect_test_desktop()
    from run_tests_silent import require_noninteractive_webview_station
    require_noninteractive_webview_station()
    kind=sys.argv[1]
    from main import PospalClient
    from marketing import PAGES
    from marketing_query import MarketingReader
    from marketing_actions import INSPECT_READ_PATHS
    from mobile_verification import session_cookies,run_worker
    import webview
    import clr
    from System import Action
    c=PospalClient();c.login(os.environ['POSPAL_LIVE_USER'],os.environ['POSPAL_LIVE_PASSWORD'])
    ctx=MarketingReader(c).context(kind)
    path=PAGES[kind][1] if kind!='privilege' else '/CustomerPrivilegeCard/RuleDetail?userId='+ctx.current_store+'&uid=0'
    context=dict(mode='marketing',origin=c.account_origin,cookies=session_cookies(c),
        user_agent=c.UA,path=path,title='Create contract read-only audit',bounds=(0,0,1000,800),owner=0)
    c.session.close()
    base=webview.create_window;result={'loaded':False,'writes_blocked':0}
    def create(*args,**kwargs):
        w=base(*args,**kwargs);stop=threading.Event();started=threading.Event()
        def intercept():
            core=w.native.webview.CoreWebView2
            def request(sender,args):
                parsed=urlsplit(str(args.Request.Uri));method=str(args.Request.Method).upper()
                if method not in ('GET','HEAD') and (parsed.netloc != urlsplit(c.account_origin).netloc or parsed.path not in INSPECT_READ_PATHS):
                    result['writes_blocked']+=1
                    result.setdefault('blocked_paths',[]).append(parsed.path)
                    args.Response=core.Environment.CreateWebResourceResponse(None,403,'Read-only audit','')
            core.WebResourceRequested+=request
            result['write_gate_ready']=True
        def loaded():
            w.native.Invoke(Action(intercept))
            if started.is_set():return
            started.set()
            def observe():
                try:
                    deadline=time.monotonic()+40
                    while not stop.is_set() and time.monotonic()<deadline:
                        try:
                            ready=w.evaluate_js("!!window.jQuery && !!document.getElementById('%s')"%('privilegeCardName' if kind=='privilege' else 'btnAdd'))
                            if ready:break
                        except Exception:pass
                        time.sleep(.1)
                    if kind!='privilege':w.evaluate_js("document.getElementById('btnAdd').click()")
                    time.sleep(1.2)
                    if kind=='coupon':
                        w.evaluate_js("editPromotionRule.getStoreCategorysAndProductTags(); null")
                        w.evaluate_js("jQuery.ajax({url:'/Category/LoadCategoryDDLJson',type:'POST',data:{userId:userSelector.getSelectedValue()},success:function(r){window.__auditRead={ok:r.successed===true,keys:Object.keys(r),login:typeof r.msg==='string'&&r.msg.toLowerCase().includes('login')};},error:function(x){window.__auditRead={status:x.status}}});null")
                        while time.monotonic()<deadline and not w.evaluate_js("Array.isArray(window.currentStoreCategoryOptions) && Array.isArray(window.currentStoreProductBrands) && Array.isArray(window.currentStoreProductTags)"):
                            time.sleep(.1)
                        result['ready_shape']=w.evaluate_js("({categories:typeof currentStoreCategoryOptions,tags:typeof currentStoreProductTags,brands:typeof currentStoreProductBrands,storePresent:!!userSelector.getSelectedValue(),response:window.__auditRead})")
                        w.evaluate_js("editPromotionRule.ddl_promotionCouponType.setSelectedValue('10');editPromotionRule.switchPromotionCouponType()")
                        time.sleep(.2)
                        script="""(()=>{jQuery('#txt_makeStartDate').val('2030-01-01');jQuery('#txt_makeEndDate').val('2030-12-31');jQuery('#txt_startDate').val('2030-01-01');jQuery('#txt_endDate').val('2030-12-31');jQuery('#txt_promotionCouponName').val('Fixture coupon');return JSON.stringify(editPromotionRule.buildPromotionRule());})()"""
                    elif kind=='privilege':
                        script="""(()=>{jQuery('#privilegeCardName').val('Fixture privilege');jQuery('#sellPrice').val('10');return JSON.stringify(customerPrivilegeCardDetail.buildSaveData());})()"""
                    elif kind in ('prepaid','shopping'):script='JSON.stringify(editRule.buildRule())'
                    else:script='JSON.stringify(editPassProduct.buildPassProduct())'
                    text=w.evaluate_js(script)
                    if isinstance(text,(str,dict)):
                        obj=json.loads(text) if isinstance(text,str) else text
                        rule = obj.get('rule', obj)
                        sentinel = rule.get('RuleUid') if kind == 'privilege' else rule.get('id')
                        if str(sentinel) != '0':
                            raise AssertionError('Official builder did not return create sentinel')
                        if kind == 'pass' and rule.get('commissionType') != 0:
                            raise AssertionError('Unexpected default commission contract')
                        result['create_sentinel_verified'] = True
                        def redact(x):
                            if isinstance(x,dict):return {k:('12' if k.casefold() in ('userid','createuserid') else [] if k.casefold() in ('assignuserids','assignmentuserids') else redact(v)) for k,v in x.items()}
                            if isinstance(x,list):return [redact(v) for v in x]
                            return x
                        root=Path(os.environ['TEMP'])/'pospal-create-audit';root.mkdir(exist_ok=True)
                        (root/(kind+'.builder.json')).write_text(json.dumps(redact(obj),ensure_ascii=False,indent=2),encoding='utf8')
                        result['loaded']=True
                except Exception as exc:
                    result['error_type']=type(exc).__name__
                finally:w.destroy()
            threading.Thread(target=observe,daemon=True).start()
        w.events.loaded+=loaded;w.events.closed+=stop.set
        return w
    webview.create_window=create
    run_worker(context,inspect_only=False)
    print(json.dumps(result),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
