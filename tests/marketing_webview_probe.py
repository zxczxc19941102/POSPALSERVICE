"""Real WebView2 marketing probe, local fixtures only, isolated Windows desktop."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any


def main() -> int:
    """Exercise production snapshot routing and operation script without a server."""
    from run_tests_silent import _api, DESKTOP_ACCESS, suppress_native_error_dialogs, require_noninteractive_webview_station
    suppress_native_error_dialogs()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mobile_verification import connect_test_desktop
    connect_test_desktop()
    require_noninteractive_webview_station()
    name = os.environ.get('POSPAL_TEST_DESKTOP', '')
    if not name.startswith('PospalTests_'):
        raise RuntimeError('An isolated test desktop is required')
    api = _api()
    desktop = api.OpenDesktopW(name, 0, False, DESKTOP_ACCESS)
    if not desktop or not api.SetThreadDesktop(desktop):
        raise RuntimeError('Unable to attach isolated test desktop')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import webview
    from marketing import PAGES
    from marketing_query import ENDPOINTS
    from mobile_verification import run_worker
    kind = sys.argv[1]
    control = {'pass':'btnEditPassProduct','coupon':'btnEditPromotion','prepaid':'btnCreateCard',
               'shopping':'btnEditRule','privilege':'btnDeleteRule','gift':'produceGiftPackageCode',
               'custom_code':'updateGroup'}[kind]
    identity = [('data','200')]
    row = '<tr data="100"><td><a class="CONTROL">wrong</a></td></tr><tr data="200"><td><a class="CONTROL">selected</a></td></tr>'
    if kind == 'privilege':
        identity = [('data-userid','123'),('data-uid','200')]
        row = row.replace('data="100"', 'data-userid="123" data-uid="100"').replace('data="200"', 'data-userid="123" data-uid="200"')
    if kind == 'custom_code':
        identity = [('data-groupuid','200'),('data-groupuserid','123')]
        row = '<div data-groupuid="100" data-groupuserid="123"><a class="CONTROL">wrong</a></div><div data-groupuid="200" data-groupuserid="123"><a class="CONTROL">selected</a></div>'
    row = row.replace('CONTROL',control)
    payload = {'successed':True, 'view':row}
    context = dict(origin='https://beta93.pospal.cn', mode='marketing', path=PAGES[kind][1], cookies=[],
                   bounds=(0,0,800,660), owner=0, title='Marketing test',
                   marketing_action={'kind':kind,'control':control,'identity':identity,'store':'123',
                                     'nonce':'fixture'+kind, 'snapshots':{ENDPOINTS[kind]:json.dumps(payload)}})
    html = r'''<!doctype html><meta charset="utf-8"><input id="probe"><table id="mainTable"></table>
    <script>
    window.errors=[];window.onerror=(m)=>errors.push(String(m));window.jQuery={};window.isParent=true;
    window.confirmations=0;window.confirm=()=>{confirmations++;return false;};
    window.userSelector={value:'456',getSelectedValue(){return this.value;},setSelectedValue(v){this.value=v;}};
    window.chosen=[];
    fetch('ENDPOINT',{method:'POST',body:'userId=456'}).then(r=>r.json()).then(data=>{
      document.getElementById('mainTable').innerHTML=data.view;
      document.querySelectorAll('.CONTROL').forEach(a=>a.addEventListener('click',()=>{
         chosen.push(a.textContent);
         if ('KIND' === 'privilege') confirm('delete?');
         document.body.dataset.editor='opened';
      }));
    }).catch(e=>errors.push(String(e)));
    </script>'''.replace('ENDPOINT',ENDPOINTS[kind]).replace('CONTROL',control).replace('KIND',kind)
    # custom grouping uses DIVs instead of invalid TABLE children.
    if kind == 'custom_code':
        html = html.replace('<table id="mainTable"></table>', '<div id="mainTable"></div>')
    real_create = webview.create_window
    closed = threading.Event()
    keep = []
    output: dict[str,Any] = {}
    gaps = []

    def create(*args: Any, **kwargs: Any) -> Any:
        window = real_create(*args, **kwargs)
        installed = False
        def loaded() -> None:
            nonlocal installed
            if installed:
                return
            installed = True
            from System import Action, Array, Byte
            from System.IO import MemoryStream
            from System.Windows.Forms import Timer
            def install() -> None:
                core = window.native.webview.CoreWebView2
                def resource(_sender: Any, args: Any) -> None:
                    url = str(args.Request.Uri)
                    if url.endswith(ENDPOINTS[kind]):
                        return  # production snapshot responder must supply this
                    if str(args.Request.Method) not in {'GET','HEAD'}:
                        output.setdefault('writes',[]).append(url)
                    body = html.encode('utf8') if url.endswith(context['path']) else b''
                    args.Response = core.Environment.CreateWebResourceResponse(
                        MemoryStream(Array[Byte](body)),200,'OK','Content-Type: text/html; charset=utf-8')
                last = [time.perf_counter()]
                def tick(_s: Any, _a: Any) -> None:
                    now = time.perf_counter()
                    if window.native.Visible:
                        gaps.append(now-last[0])
                    last[0] = now
                timer=Timer();timer.Interval=20;timer.Tick+=tick;timer.Start()
                core.WebResourceRequested += resource
                keep.extend([timer,tick,resource])
            window.native.Invoke(Action(install))
            def probe() -> None:
                try:
                    deadline = time.monotonic()+12
                    while time.monotonic()<deadline:
                        status=window.evaluate_js('window.__pospalMarketingAction && window.__pospalMarketingAction.status')
                        if status=='opened':
                            break
                        time.sleep(.05)
                    time.sleep(.4)
                    start=time.perf_counter()
                    output['input']=window.evaluate_js("(() => {const p=document.getElementById('probe');p.focus();p.value='typed';return {value:p.value,chosen,errors,status:window.__pospalMarketingAction.status,store:userSelector.getSelectedValue(),confirmations};})()")
                    output['input_seconds']=time.perf_counter()-start
                except Exception as exc:
                    output['error']=type(exc).__name__
                finally:
                    output['max_native_gap']=max(gaps,default=100)
                    output['gap_samples']=len(gaps)
                    window.destroy()
            threading.Thread(target=probe,daemon=True).start()
        window.events.loaded+=loaded
        window.events.closed+=closed.set
        return window
    webview.create_window=create
    run_worker(context)
    print(json.dumps(output),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
