"""Real WebView probe. All HTTP responses are local fixtures on a private desktop."""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import sys
import threading
import time
from typing import Any


def main() -> int:
    """Check native event-loop and editable input while assets are still loading."""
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
    from mobile_verification import run_worker
    scenario = sys.argv[1]
    activation: queue.Queue = queue.Queue(maxsize=1)
    times: dict[str, Any] = {}
    closed = threading.Event()
    keep: list[Any] = []
    gaps: list[float] = []
    context = dict(origin='https://beta64.pospal.cn', mode='profile', path='/Setting/Info',
                   cookies=[], native_direct=True, warm_direct=True, preload=True,
                   bounds=(0, 0, 800, 660), owner=0)
    real_create = webview.create_window

    def request_open() -> None:
        times['clicked'] = time.monotonic()
        activation.put({'open': {'mode': 'binding', 'edit_type': 'email'}, 'bounds': context['bounds']})

    def create(*args: Any, **kwargs: Any) -> Any:
        window = real_create(*args, **kwargs)
        installed = False
        def observe() -> None:
            nonlocal installed
            if installed:
                times['page_loaded'] = time.monotonic()
                return
            installed = True
            from System import Action, Array, Byte
            from System.IO import MemoryStream
            from System.Windows.Forms import Timer
            def install() -> None:
                core = window.native.webview.CoreWebView2
                def response(args: Any, body: bytes, mime: str) -> None:
                    args.Response = core.Environment.CreateWebResourceResponse(
                        MemoryStream(Array[Byte](body)), 200, 'OK', 'Content-Type: ' + mime)
                def resource(_sender: Any, args: Any) -> None:
                    if str(args.Request.Uri).endswith('/slow.svg'):
                        deferral = args.GetDeferral()
                        def later() -> None:
                            time.sleep(1.2)
                            def finish() -> None:
                                response(args, b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'image/svg+xml')
                                deferral.Complete()
                            if not closed.is_set():
                                window.native.BeginInvoke(Action(finish))
                        threading.Thread(target=later, daemon=True).start()
                    else:
                        html = b'''<!doctype html><input id="probe"><div id="dialog"></div><script>
                        window.errors=[];window.onerror=(m)=>errors.push(m);
                        window.editWithValidate={$el:true,orignalEditType:null,firstStep(t){
                        this.orignalEditType=t;document.getElementById('dialog').textContent=t;}};
                        </script><img src="https://beta64.pospal.cn/slow.svg">'''
                        response(args, html, 'text/html; charset=utf-8')
                        if scenario == 'early' and 'clicked' not in times:
                            request_open()
                def visible(_sender: Any, _args: Any) -> None:
                    if window.native.Visible and 'clicked' in times:
                        times.setdefault('visible', time.monotonic())
                        # Hidden WinForms timers can be throttled; start the visible
                        # response interval here, not at the last hidden timer tick.
                        last[0] = time.monotonic()
                last = [time.monotonic()]
                def tick(_sender: Any, _args: Any) -> None:
                    now = time.monotonic()
                    if 'visible' in times and 'closing' not in times:
                        gaps.append(now - last[0])
                        if now - last[0] > .1:
                            times.setdefault('long_gaps', []).append([round(now-times['clicked'],3), round(now-last[0],3)])
                    last[0] = now
                timer = Timer()
                timer.Interval = 20
                timer.Tick += tick
                timer.Start()
                core.WebResourceRequested += resource
                window.native.VisibleChanged += visible
                keep.extend([timer, tick, resource, visible])
            window.native.Invoke(Action(install))
        def check() -> None:
            deadline = time.monotonic() + 15
            while 'visible' not in times and not closed.wait(.01) and time.monotonic() < deadline:
                pass
            time.sleep(1.5)
            try:
                started = time.monotonic()
                times['input'] = window.evaluate_js('''(() => {
                const el=document.getElementById('probe');el.value='typed';
                el.dispatchEvent(new Event('input', {bubbles:true}));
                return {value:el.value,target:editWithValidate.orignalEditType,
                overlay:!!window.__pospalDesktopBinding,errors:window.errors};})()''')
                times['input_seconds'] = time.monotonic() - started
            except Exception as exc:
                times['error'] = type(exc).__name__
            times['closing'] = time.monotonic()
            window.destroy()
        window.events.loaded += observe
        window.events.closed += closed.set
        threading.Thread(target=check, daemon=True).start()
        return window
    def ready(_event: dict) -> None:
        if scenario == 'warm' and _event.get('status') == 'preloaded':
            request_open()
    webview.create_window = create
    result = run_worker(context, activation=activation, on_preloaded=ready)
    times['status'] = result['status']
    times['activation_seconds'] = times.get('visible', 100) - times.get('clicked', 0)
    times['max_native_gap'] = max(gaps, default=100)
    times['early'] = times.get('visible', 100) < times.get('page_loaded', 0)
    times['gap_samples'] = len(gaps)
    print(json.dumps(times), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
