"""Opt-in real-account read-only editor probe. Credentials arrive only via env."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit


def main() -> int:
    """Open one existing editor with all write requests blocked at WebView2."""
    from run_tests_silent import _api, DESKTOP_ACCESS, suppress_native_error_dialogs, require_noninteractive_webview_station
    suppress_native_error_dialogs()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mobile_verification import connect_test_desktop
    connect_test_desktop()
    require_noninteractive_webview_station()
    name=os.environ.get('POSPAL_TEST_DESKTOP','')
    if not name.startswith('PospalTests_'):
        raise RuntimeError('Isolated desktop required')
    api=_api();desktop=api.OpenDesktopW(name,0,False,DESKTOP_ACCESS)
    if not desktop or not api.SetThreadDesktop(desktop):
        raise RuntimeError('Unable to attach isolated desktop')
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import webview
    from main import PospalClient
    from marketing import PAGES
    from marketing_query import MarketingQuery, MarketingReader
    from marketing_actions import prepare_action, INSPECT_READ_PATHS
    from mobile_verification import run_worker, session_cookies
    kind=sys.argv[1]
    client=PospalClient();client.login(os.environ['POSPAL_LIVE_USER'],os.environ['POSPAL_LIVE_PASSWORD'])
    reader=MarketingReader(client);query=MarketingQuery();page=reader.query(kind,query)
    row=next((r for r in page.rows if any(a.label=='\u7f16\u8f91' for a in r.actions)),None)
    if row is None:
        print(json.dumps({'no_edit_record':True}));return 0
    action=next(a for a in row.actions if a.label=='\u7f16\u8f91')
    operation=prepare_action(reader,kind,query,1,50,action)
    context={'mode':'marketing','origin':client.account_origin,'path':PAGES[kind][1],
             'cookies':session_cookies(client),'user_agent':client.UA,'bounds':(0,0,980,720),
             'owner':0,'marketing_action':operation}
    client.session.close()
    selectors={'pass':'edit_description','prepaid':'edit_name','shopping':'edit_name',
               'gift':'txt_giftPackageName','privilege':'privilegeCardName'}
    original=webview.create_window;output={'write_attempts':[],'error_count':0};stop=threading.Event()
    installed=False
    def create(*args:Any,**kwargs:Any)->Any:
        window=original(*args,**kwargs)
        def loaded()->None:
            nonlocal installed
            if installed:return
            installed=True
            from System import Action
            def install()->None:
                core=window.native.webview.CoreWebView2
                core.AddScriptToExecuteOnDocumentCreatedAsync("window.__probeErrorCount=0;window.addEventListener('error',()=>window.__probeErrorCount++);")
                def resource(_s:Any,args:Any)->None:
                    path=urlsplit(str(args.Request.Uri)).path
                    if str(args.Request.Method) not in {'GET','HEAD'} and path not in INSPECT_READ_PATHS:
                        # The production inspect-only filter blocks this request.
                        if re.search(r'/(?:Save|Delete|Create|Update|Cancel|Import|Upload|Produce|Sync|Batch)',path,re.I):
                            output['write_attempts'].append(path)
                        else:
                            output['blocked_auxiliary_posts']=output.get('blocked_auxiliary_posts',0)+1
                core.WebResourceRequested+=resource
            window.native.Invoke(Action(install))
            def probe()->None:
                deadline=time.monotonic()+35
                try:
                    while not stop.is_set() and time.monotonic()<deadline:
                        try:
                            state=window.evaluate_js("(() => {const p=document.getElementById(%s);return {editor:!!p&&!!p.value&&!!p.getClientRects().length,field_exists:!!p,value_present:!!p&&!!p.value,visible:!!p&&!!p.getClientRects().length,errors:window.__probeErrorCount||0,opened:!!window.__pospalMarketingAction&&window.__pospalMarketingAction.status==='opened'};})()" % json.dumps(selectors[kind]))
                        except Exception:
                            time.sleep(.1)
                            continue
                        output['last_state']=state
                        if state and state.get('editor'):
                            output['editor_loaded']=True
                            output['error_count']=state['errors']
                            break
                        time.sleep(.1)
                    output.setdefault('editor_loaded',False)
                except Exception as exc:
                    output['error_type']=type(exc).__name__
                finally:
                    window.destroy()
            threading.Thread(target=probe,daemon=True).start()
        window.events.loaded+=loaded
        window.events.closed+=stop.set
        return window
    webview.create_window=create
    run_worker(context,inspect_only=True)
    print(json.dumps(output),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
