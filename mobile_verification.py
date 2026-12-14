"""Official, user-operated SMS captcha in an isolated WebView2 process.

No captcha is solved or synthesized here. Only the official page can produce a
captchaVerifyParam, and only its real SMS response can complete the operation.
Credentials travel over anonymous pipes, never command lines or temporary files.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
from pathlib import Path
import re
import subprocess
import sys
import threading
from typing import Any
from urllib.parse import urlsplit

from profile_binding import BINDING_SAVED, allowed_navigation, allowed_write, binding_script

OLD_SMS = '/Setting/GetOldVerifyCodeForUpdateMobileNO'
NEW_SMS = '/Setting/GetVerifyCodeForUpdateMobileNO'
WORKER_FLAG = '--mobile-verification'
DIRECT_PROFILE_PATHS = frozenset({'/Setting/Info', '/Setting/Info?defaultAction=openAddress'})


def checked_origin(origin: str) -> str:
    """Reject lookalike hosts, userinfo, ports, queries and non-account paths."""
    if not re.fullmatch(r'https://beta[0-9]*\.pospal\.cn', origin, re.I):
        raise ValueError('无法确认当前账号后台地址，请重新登录')
    return origin.lower()


def session_cookies(client: Any) -> list[dict]:
    """Copy only cookies that requests would send to this exact account host."""
    host = urlsplit(checked_origin(client.account_origin)).hostname
    result = []
    for cookie in client.session.cookies:
        domain = cookie.domain.lstrip('.').lower()
        matches = host == domain or (cookie.domain_specified and host.endswith('.' + domain))
        if not matches or cookie.is_expired() or not domain.endswith('pospal.cn'):
            continue
        if domain != 'pospal.cn' and not re.fullmatch(r'beta[0-9]*\.pospal\.cn', domain):
            continue
        result.append({'name': cookie.name, 'value': cookie.value,
                       'domain': cookie.domain, 'path': cookie.path or '/',
                       'secure': cookie.secure, 'http_only': cookie.has_nonstandard_attr('HttpOnly')})
    return result


class _ProcessJob:
    """Kill this helper AND its WebView2 descendants on cancellation/parent exit."""

    def __init__(self, process: subprocess.Popen) -> None:
        from ctypes import wintypes as w

        class IO(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in
                        ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                         'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

        class BASIC(ctypes.Structure):
            _fields_ = [('ProcessTime', ctypes.c_longlong), ('JobTime', ctypes.c_longlong),
                        ('LimitFlags', w.DWORD), ('MinWorkingSet', ctypes.c_size_t),
                        ('MaxWorkingSet', ctypes.c_size_t), ('ActiveProcessLimit', w.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD),
                        ('SchedulingClass', w.DWORD)]

        class LIMIT(ctypes.Structure):
            _fields_ = [('Basic', BASIC), ('Io', IO), ('ProcessMemory', ctypes.c_size_t),
                        ('JobMemory', ctypes.c_size_t), ('PeakProcess', ctypes.c_size_t),
                        ('PeakJob', ctypes.c_size_t)]

        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        self.api.CreateJobObjectW.restype = w.HANDLE
        self.api.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        self.api.CloseHandle.argtypes = [w.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        limits = LIMIT()
        limits.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.handle or not self.api.SetInformationJobObject(
                self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise OSError('Unable to contain verification process')
        if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
            self.close()
            raise OSError('Unable to contain verification process')

    def close(self) -> None:
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


_test_desktop_handles: list[int] = []


def connect_test_desktop(*, allow_interactive_station: bool = False) -> None:
    """Attach test children before CLR starts; Popen does not marshal lpDesktop.

    No effect in normal application runs. The station's actual visibility is
    checked independently of environment names, and failure never falls back.
    Keep handles until process exit so later CLR threads stay on that station.
    """
    desktop = os.environ.get('POSPAL_TEST_DESKTOP', '')
    if not desktop:
        return
    station = os.environ.get('POSPAL_TEST_STATION', '')
    failure = 'Unsafe isolated test window station. No WebView was started.'
    if not desktop.startswith('PospalTests_') or not station or any(c in station+desktop for c in '\\/:\x00'):
        raise RuntimeError(failure)
    from ctypes import wintypes as w
    api = ctypes.WinDLL('user32', use_last_error=True)
    api.OpenWindowStationW.argtypes = [w.LPCWSTR, w.BOOL, w.DWORD]
    api.OpenWindowStationW.restype = w.HANDLE
    api.SetProcessWindowStation.argtypes = [w.HANDLE]
    api.SetProcessWindowStation.restype = w.BOOL
    api.OpenDesktopW.argtypes = [w.LPCWSTR, w.DWORD, w.BOOL, w.DWORD]
    api.OpenDesktopW.restype = w.HANDLE
    api.SetThreadDesktop.argtypes = [w.HANDLE]
    api.SetThreadDesktop.restype = w.BOOL
    api.GetUserObjectInformationW.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             w.DWORD, ctypes.POINTER(w.DWORD)]
    api.CloseWindowStation.argtypes = [w.HANDLE]
    api.CloseDesktop.argtypes = [w.HANDLE]
    station_handle = api.OpenWindowStationW(station, False, 0x000F037F)
    desktop_handle = None
    try:
        if not station_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        flags = (w.DWORD * 3)()
        needed = w.DWORD()
        if not api.GetUserObjectInformationW(station_handle, 1, flags, ctypes.sizeof(flags), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        if (station.lower() == 'winsta0' or flags[2] & 1) and not allow_interactive_station:
            raise RuntimeError(failure)
        if not api.SetProcessWindowStation(station_handle):
            raise ctypes.WinError(ctypes.get_last_error())
        desktop_handle = api.OpenDesktopW(desktop, 0, False, 0x000F01FF)
        if not desktop_handle or not api.SetThreadDesktop(desktop_handle):
            raise ctypes.WinError(ctypes.get_last_error())
        _test_desktop_handles.extend([station_handle, desktop_handle])
    except BaseException:
        if desktop_handle:
            api.CloseDesktop(desktop_handle)
        if station_handle:
            api.CloseWindowStation(station_handle)
        raise


def worker_startupinfo() -> Any:
    """Describe the test desktop; connect_test_desktop performs the real attach."""
    desktop = os.environ.get('POSPAL_TEST_DESKTOP', '')
    if sys.platform != 'win32' or not desktop.startswith('PospalTests_'):
        return None
    info = subprocess.STARTUPINFO()
    station = os.environ.get('POSPAL_TEST_STATION', 'winsta0')
    if not station or any(char in station for char in '\\/:\x00'):
        raise ValueError('Invalid isolated test window station')
    info.lpDesktop = station + '\\' + desktop
    return info


class MobileVerification:
    """One cancellable request. It is never automatically replayed after timeout."""

    def __init__(self, bounds: tuple[int, int, int, int], owner: int) -> None:
        self.bounds, self.owner = bounds, owner
        self._lock = threading.Lock()
        self._cancelled = False
        self._process: subprocess.Popen | None = None
        self._job: _ProcessJob | None = None

    def cancel(self) -> None:
        """Called on the Tk thread; terminate only our isolated process tree."""
        with self._lock:
            self._cancelled = True
            job, process = self._job, self._process
            self._job = None
        if job:
            job.close()
        if process and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass  # A concurrent close may have already exited the owned process.

    def run(self, context: dict) -> str:
        """Launch the authenticated native page off the Tk thread and await its close."""
        if sys.platform != 'win32':
            raise ValueError('Official account windows require Windows and Edge WebView2 Runtime')
        checked_origin(context.get('origin', ''))
        command = [sys.executable]
        if not getattr(sys, 'frozen', False):
            command += ['-B', str(Path(__file__).with_name('main.py'))]
        command.append(WORKER_FLAG)
        payload = dict(context, bounds=self.bounds, owner=self.owner)
        mode = context.get('mode')
        process = None
        try:
            with self._lock:
                if self._cancelled:
                    if mode == 'binding':
                        return '\u7ed1\u5b9a\u6d41\u7a0b\u5df2\u53d6\u6d88'
                    if mode == 'profile':
                        return '\u540e\u53f0\u8d44\u6599\u7a97\u53e3\u5df2\u5173\u95ed'
                    return '\u9a8c\u8bc1\u5df2\u53d6\u6d88'
            process = subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.NORMAL_PRIORITY_CLASS,
                startupinfo=worker_startupinfo())
            job = _ProcessJob(process)
            with self._lock:
                self._process, self._job = process, job
                cancelled = self._cancelled
            if cancelled:
                self.cancel()
                return '\u540e\u53f0\u7a97\u53e3\u5df2\u53d6\u6d88'
            timeout = 900 if mode == 'binding' else (21600 if mode in {'marketing', 'profile'} else 300)
            serialized = json.dumps(payload) + "\n"
            if len(serialized.encode("utf-8")) > 8 * 1024 * 1024:
                raise ValueError("后台操作数据过大，请缩小查询范围后重试")
            output, _ = self._process.communicate(serialized, timeout=timeout)
            if self._cancelled:
                if mode == 'binding':
                    return '\u7ed1\u5b9a\u6d41\u7a0b\u5df2\u53d6\u6d88\uff1b\u82e5\u521a\u521a\u63d0\u4ea4\u4fdd\u5b58\uff0c\u8bf7\u5237\u65b0\u6838\u5bf9\u540e\u53f0\u7ed3\u679c'
                if mode == 'marketing':
                    return '\u8425\u9500\u540e\u53f0\u7a97\u53e3\u5df2\u5173\u95ed'
                if mode == 'profile':
                    return '\u540e\u53f0\u8d44\u6599\u7a97\u53e3\u5df2\u5173\u95ed'
                return '\u9a8c\u8bc1\u5df2\u53d6\u6d88\uff1b\u82e5\u5df2\u7533\u8bf7\u77ed\u4fe1\uff0c\u8bf7\u6838\u5bf9\u624b\u673a\uff0c\u52ff\u91cd\u590d\u53d1\u9001'
            result = json.loads(output) if len(output) < 4096 else {}
            status = result.get('status')
            if status == 'saved' and mode == 'binding':
                return BINDING_SAVED
            if status == 'sms_sent':
                return '\u5b98\u65b9\u6ed1\u5757\u53ca\u540e\u53f0\u6821\u9a8c\u901a\u8fc7\uff0c\u77ed\u4fe1\u9a8c\u8bc1\u7801\u5df2\u53d1\u9001\uff0c\u8bf7\u586b\u5199\u9a8c\u8bc1\u7801\u7ee7\u7eed'
            if status == 'cancelled' and mode == 'marketing':
                return '\u8425\u9500\u540e\u53f0\u7a97\u53e3\u5df2\u5173\u95ed'
            if status == 'cancelled' and mode == 'profile':
                return '\u540e\u53f0\u8d44\u6599\u7a97\u53e3\u5df2\u5173\u95ed'
            if status == 'cancelled' and mode == 'binding':
                return '\u7ed1\u5b9a\u7a97\u53e3\u5df2\u5173\u95ed\uff1b\u82e5\u521a\u521a\u63d0\u4ea4\u8fc7\u4fdd\u5b58\uff0c\u8bf7\u5237\u65b0\u6838\u5bf9\u540e\u53f0\u7ed3\u679c'
            if status == 'cancelled':
                return '\u9a8c\u8bc1\u7a97\u53e3\u5df2\u5173\u95ed'
            if status == 'rejected':
                raise ValueError('\u540e\u53f0\u672a\u901a\u8fc7\u6ed1\u5757\u6821\u9a8c\u6216\u672a\u53d1\u9001\u77ed\u4fe1\uff0c\u8bf7\u6838\u5bf9\u8d26\u53f7\u9a8c\u8bc1\u4e0e\u53d1\u9001\u9650\u5236')
            if status == 'uncertain':
                raise ValueError('\u7ed1\u5b9a\u4fdd\u5b58\u7ed3\u679c\u4e0d\u786e\u5b9a\uff0c\u8bf7\u5237\u65b0\u6838\u5bf9\u540e\u53f0\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4' if mode == 'binding'
                                 else '\u77ed\u4fe1\u8bf7\u6c42\u7ed3\u679c\u4e0d\u786e\u5b9a\uff0c\u8bf7\u6838\u5bf9\u624b\u673a\uff0c\u4e0d\u8981\u7acb\u5373\u91cd\u590d\u7533\u8bf7')
            if status == 'expired':
                raise ValueError('\u9a8c\u8bc1\u9875\u9762\u767b\u5f55\u5df2\u5931\u6548\uff0c\u8bf7\u91cd\u65b0\u767b\u5f55\u8f6f\u4ef6\u540e\u518d\u8bd5')
            raise ValueError('\u9a8c\u8bc1\u7a97\u53e3\u672a\u5b8c\u6210\uff0c\u8bf7\u68c0\u67e5 WebView2 Runtime\u3001\u7f51\u7edc\u6216\u540e\u53f0\u9875\u9762\u662f\u5426\u53d8\u66f4')
        except subprocess.TimeoutExpired:
            raise ValueError('\u540e\u53f0\u7ed1\u5b9a\u7a97\u53e3\u5df2\u8d85\u65f6\u5173\u95ed\uff1b\u82e5\u5df2\u63d0\u4ea4\u4fdd\u5b58\uff0c\u8bf7\u5237\u65b0\u6838\u5bf9\u540e\u53f0\uff0c\u52ff\u91cd\u590d\u63d0\u4ea4' if mode == 'binding'
                             else '\u540e\u53f0\u7a97\u53e3\u5df2\u8d85\u65f6\u5173\u95ed') from None
        except (OSError, json.JSONDecodeError, TypeError):
            raise ValueError('\u65e0\u6cd5\u6253\u5f00\u540e\u53f0\u7a97\u53e3\uff0c\u8bf7\u786e\u8ba4\u5df2\u5b89\u88c5 Edge WebView2 Runtime') from None
        finally:
            self.cancel()
            if process is not None and self._process is None and process.poll() is None:
                # Containment creation can fail after Popen succeeds; don't orphan that helper.
                try:
                    process.terminate()
                except OSError:
                    pass
            if self._process:
                try:
                    self._process.communicate(timeout=3)
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    pass
            with self._lock:
                self._process = None


# This runs on the real, authenticated Setting/Info origin. The official
# buildCaptcha()/captcha implementation remains intact; no token leaves it.
CAPTCHA_SCRIPT = r'''(() => {
    if (window.__pospalDesktopSms) return;
    if (!window.pospal || typeof buildCaptcha !== 'function') throw Error('unsupported');
    buildCaptcha();
    if (!window.captcha || typeof captcha.show !== 'function') throw Error('unsupported');
    const settings = __SETTINGS__;
    const state = window.__pospalDesktopSms = {phase: 'waiting', used: false};
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            event.preventDefault(); event.stopImmediatePropagation(); state.phase = 'cancelled';
        }
    }, true);
    // Keep scripts and captcha's existing DOM intact; cover the unrelated admin UI.
    const cover = document.createElement('div');
    cover.style.cssText = 'position:fixed;inset:0;background:#f6f8fb;z-index:100;padding:28px;font:15px Microsoft YaHei,sans-serif;color:#25374c';
    cover.innerHTML = '<h2 style="font-size:19px">绑定手机 · 官方安全验证</h2>' +
        '<p>请手动完成官方滑块；后台确认后才会发送短信。</p>' +
        '<p>本窗口不会保存或更改绑定手机，完成后请返回软件填写验证码。</p>' +
        '<button id="pospalDesktopStart" style="margin-top:18px;padding:10px 24px;border:1px solid #6382a5;background:#eef3fa;color:#234d7c;cursor:pointer">开始官方滑块验证并申请短信</button>' +
        '<p id="pospalDesktopStatus" style="margin-top:20px"></p>';
    document.body.appendChild(cover);
    const button = cover.querySelector('button'), label = cover.querySelector('#pospalDesktopStatus');
    let submitted = false;
    button.onclick = event => {
        if (!event.isTrusted || state.used) return;
        label.textContent = '请在官方验证框中手动拖动滑块。';
        captcha.verifyCallback = () => {
            if (submitted || state.used || !captcha.captchaVerifyParam) return;
            submitted = true; state.used = true; state.phase = 'checking';
            button.disabled = true;
            label.textContent = '正在由后台校验并申请发送短信，请勿重复操作…';
            const data = {captchaVerifyParam: captcha.captchaVerifyParam};
            if (!settings.old) data.tel = settings.tel;
            pospal.ajax({url: settings.endpoint, data,
                success: result => {
                    if (result && typeof result === 'object' && result.successed === true) {
                        state.phase = 'sms_sent';
                        label.textContent = '后台校验通过，短信已发送，请返回软件填写验证码。';
                    } else {
                        state.phase = 'rejected';
                        label.textContent = '后台未确认验证或短信发送失败，请关闭本窗口核对后再试。';
                    }
                },
                error: () => {
                    state.phase = 'uncertain';
                    label.textContent = '请求未完成，短信可能已经发送；请核对手机，不要重复申请。';
                }
            });
        };
        captcha.show();
        captcha.refresh();
    };
})()'''


def captcha_script(context: dict) -> str:
    """Use JSON encoding rather than interpolating phone values into JavaScript."""
    old = context['old']
    if type(old) is not bool or (not old and not re.fullmatch(r'1[3-9]\d{9}', context['tel'])):
        raise ValueError('请填写正确的新手机号码')
    return CAPTCHA_SCRIPT.replace('__SETTINGS__', json.dumps(
        {'old': old, 'tel': '' if old else context['tel'], 'endpoint': OLD_SMS if old else NEW_SMS}))


def direct_profile_navigation_allowed(origin: str, url: str) -> bool:
    """Keep a direct profile browser on this authenticated HTTPS account origin."""
    account = urlsplit(checked_origin(origin))
    target = urlsplit(url)
    return target.scheme == 'https' and target.netloc == account.netloc


def checked_direct_profile_path(path: str | None) -> str:
    """Allow only the base account page or its official address-editor action."""
    selected = path or '/Setting/Info'
    if selected not in DIRECT_PROFILE_PATHS:
        raise ValueError('不支持的后台资料直链')
    return selected


def navigate_direct_profile(core: Any, origin: str, path: str) -> str:
    """Navigate an already-warmed WebView to one approved official profile action."""
    target = checked_origin(origin) + checked_direct_profile_path(path)
    current = urlsplit(str(core.Source))
    destination = urlsplit(target)
    if (current.scheme, current.netloc, current.path, current.query) != (destination.scheme,
            destination.netloc, destination.path, destination.query):
        core.Navigate(target)
    return target


def direct_profile_request_allowed(origin: str, url: str, method: str) -> bool:
    """Permit backend page actions only when they remain on this account origin."""
    verb = str(method).upper()
    return verb in {'GET', 'HEAD', 'OPTIONS'} or direct_profile_navigation_allowed(origin, url)


def native_binding_script(edit_type: str) -> str:
    """Ask the existing official dialog to open; no overlay, AJAX wrapper or polling."""
    if edit_type not in {'email', 'mobileNO'}:
        raise ValueError('Unsupported binding target')
    return """(() => {
        const target = %s;
        const open = () => {
            if (window.editWithValidate && editWithValidate.$el &&
                editWithValidate.orignalEditType !== target) editWithValidate.firstStep(target);
        };
        // Run after the official jQuery ready/init handlers, never block their UI thread.
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', () => setTimeout(open, 0), {once: true});
        } else setTimeout(open, 0);
    })()""" % json.dumps(edit_type)


def run_worker(context: dict, *, inspect_only: bool = False, activation: queue.Queue | None = None,
               on_preloaded: Any = None, on_closed: Any = None) -> dict:
    """Child-process entry; WebView2 runs on its own main thread, not Tk's."""
    connect_test_desktop()
    if context.get('mode') == 'profile':
        checked_direct_profile_path(context.get('path'))
    import time
    import webview
    import clr  # Load pythonnet before importing its managed System namespace.
    from System import Action

    origin = checked_origin(context['origin'])
    binding = context.get('mode') == 'binding'
    marketing = context.get('mode') == 'marketing'
    direct_profile = context.get('mode') == 'profile'
    marketing_action = context.get('marketing_action') if marketing else None
    marketing_script = None
    if marketing_action:
        from marketing_actions import action_script
        from marketing_query import ENDPOINTS, COUPON_SUMMARY
        from marketing import PAGES
        if context.get('path') != PAGES[marketing_action['kind']][1]:
            raise ValueError('Invalid marketing page')
        marketing_script = action_script(marketing_action)
        allowed_snapshots = {ENDPOINTS[marketing_action['kind']]}
        if marketing_action['kind'] == 'coupon':
            allowed_snapshots.add(COUPON_SUMMARY)
        if set(marketing_action.get('snapshots', {})) - allowed_snapshots:
            raise ValueError('Invalid marketing response snapshot')
    native_direct = bool(context.get('native_direct'))
    script = (None if native_direct else binding_script(context.get('edit_type'))) if binding else (None if marketing or direct_profile else captcha_script(context))
    state_name = '__pospalDesktopBinding' if binding else '__pospalDesktopSms'
    result = {'status': 'cancelled'}
    stopped = threading.Event()
    phase = {'seeded': False, 'ready': False, 'active': not context.get('preload'), 'opened': False}
    x, y, width, height = context['bounds']
    if binding:
        title = ('\u7ed1\u5b9a\u90ae\u7bb1' if context.get('edit_type') == 'email' else '\u7ed1\u5b9a\u624b\u673a') + ' \u00b7 \u94f6\u8c79\u540e\u53f0'
    elif direct_profile:
        title = '\u57fa\u672c\u8d44\u6599 \u00b7 \u94f6\u8c79\u540e\u53f0'
    elif marketing:
        title = str(context.get('title') or '\u8425\u9500\u7ba1\u7406') + ' \u00b7 \u94f6\u8c79\u540e\u53f0'
    else:
        title = '\u7ed1\u5b9a\u624b\u673a \u00b7 \u5b98\u65b9\u5b89\u5168\u9a8c\u8bc1'
    window = webview.create_window(title, html='<p>正在建立安全验证窗口…</p>',
                                  width=width, height=height, x=x, y=y, hidden=True)

    def seed_on_ui() -> None:
        from System.Windows.Forms import Keys
        native = window.native
        native.KeyPreview = True
        def key_down(sender: Any, args: Any) -> None:
            if args.KeyCode == Keys.Escape:
                args.Handled = True
                args.SuppressKeyPress = True
                native.Close()
        native.KeyDown += key_down
        core = native.webview.CoreWebView2
        if native_direct:
            browser = native.browser
            if not len(window.events.request_sent):
                core.WebResourceRequested -= browser.on_web_resource_request
            if not len(window.events.response_received):
                core.WebResourceResponseReceived -= browser.on_web_resource_response
        if marketing_script:
            core.AddScriptToExecuteOnDocumentCreatedAsync(marketing_script)
            def marketing_message(_sender: Any, args: Any) -> None:
                if urlsplit(str(args.Source)).netloc != urlsplit(origin).netloc:
                    return
                try:
                    message = json.loads(str(args.WebMessageAsJson))
                except (TypeError, ValueError):
                    return
                if isinstance(message, dict) and message.get('pospalMarketingAction') == 'opened':
                    phase['action_opened'] = True
            core.WebMessageReceived += marketing_message
        manager = core.CookieManager
        for data in context['cookies']:
            cookie = manager.CreateCookie(data['name'], data['value'], data['domain'], data['path'])
            cookie.IsHttpOnly = bool(data['http_only'])
            cookie.IsSecure = bool(data['secure'])
            manager.AddOrUpdateCookie(cookie)

        def navigating(sender: Any, args: Any) -> None:
            # Authentication redirects are reported, never followed with a native bridge.
            url = str(args.Uri)
            parsed_url = urlsplit(url)
            permitted = (allowed_navigation(origin, url, context['edit_type']) if binding else
                         (direct_profile_navigation_allowed(origin, url) if direct_profile else
                          (parsed_url.scheme == 'https' and parsed_url.netloc == urlsplit(origin).netloc
                           if marketing else url == origin + '/Setting/Info')))
            if not permitted:
                args.Cancel = True
                result['status'] = 'expired'
                stopped.set()

        def resource(sender: Any, args: Any) -> None:
            parsed = urlsplit(str(args.Request.Uri))
            host = parsed.hostname or ''
            method = str(args.Request.Method).upper()
            same_account = parsed.scheme == 'https' and parsed.netloc == urlsplit(origin).netloc
            if (marketing_action and same_account and not phase.get('action_opened')
                    and parsed.path in marketing_action.get('snapshots', {}) and method == 'POST'):
                # In-memory preflight response: render the exact filtered page so
                # the official handler can never act on another row/page/store.
                from System.IO import MemoryStream
                from System.Text import Encoding
                stream = MemoryStream(Encoding.UTF8.GetBytes(marketing_action['snapshots'][parsed.path]))
                args.Response = core.Environment.CreateWebResourceResponse(
                    stream, 200, 'OK', 'Content-Type: application/json; charset=utf-8')
                return
            if direct_profile and not direct_profile_request_allowed(origin, str(args.Request.Uri), method):
                args.Response = core.Environment.CreateWebResourceResponse(None, 403, 'Blocked', '')
                return
            if (host == 'pospal.cn' or host.endswith('.pospal.cn')) and method not in {'GET', 'HEAD'}:
                # Binding mode permits only the observed identity/SMS/target-save routes.
                permitted = (allowed_write(origin, str(args.Request.Uri), method, context['edit_type'])
                             if binding else (same_account if marketing or direct_profile
                                              else parsed.netloc == urlsplit(origin).netloc and parsed.path == (OLD_SMS if context['old'] else NEW_SMS)))
                if (binding or context.get('warm_direct')) and not phase['active']:
                    permitted = False
                if inspect_only and parsed.path != '/Setting/CanVerifyByWX':
                    from marketing_actions import INSPECT_READ_PATHS
                    permitted = bool(marketing_action and same_account and parsed.path in INSPECT_READ_PATHS)
                if not permitted:
                    args.Response = core.Environment.CreateWebResourceResponse(None, 403, 'Blocked', '')

        from Microsoft.Web.WebView2.Core import CoreWebView2WebResourceContext
        core.AddWebResourceRequestedFilter('*', CoreWebView2WebResourceContext.All)
        if native_direct:
            def dom_ready(_sender: Any, _args: Any) -> None:
                # A click during navigation can execute JS on the outgoing blank
                # document. Re-open only once the official document exists.
                if (phase['active'] and context.get('mode') == 'binding'
                        and allowed_navigation(origin, str(core.Source), context['edit_type'])):
                    core.ExecuteScriptAsync(native_binding_script(context['edit_type']))
            core.DOMContentLoaded += dom_ready
        core.NavigationStarting += navigating
        core.WebResourceRequested += resource
        owner = int(context.get('owner', 0))
        if owner:
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            user.SetWindowLongPtrW.restype = ctypes.c_void_p
            user.SetWindowLongPtrW(int(native.Handle.ToInt64()), -8, owner)

    def loaded() -> None:
        try:
            if not phase['seeded']:
                phase['seeded'] = True
                window.native.Invoke(Action(seed_on_ui))
                # Show the child shell before starting the account-page navigation.
                # Slow page assets no longer leave the user staring at a separate spinner.
                if not context.get('preload') and not inspect_only:
                    window.show()
                window.load_url(origin + str(context.get('path') or '/Setting/Info'))
                return
            current_url = window.get_current_url() or ''
            parsed_url = urlsplit(current_url)
            permitted = (allowed_navigation(origin, current_url, context['edit_type']) if binding else
                         (direct_profile_navigation_allowed(origin, current_url) if direct_profile else
                          (parsed_url.scheme == 'https' and parsed_url.netloc == urlsplit(origin).netloc
                           if marketing else current_url == origin + '/Setting/Info')))
            if not permitted:
                result['status'] = 'expired'
                stopped.set()
                return
            if context.get('warm_direct') and not phase['active']:
                # The real page is cached, but no binding/identity/SMS action is triggered.
                phase['ready'] = True
                if on_preloaded:
                    on_preloaded({'status': 'preloaded'})
            elif context.get('preload') and not phase['active']:
                # This only initializes the official widget and downloads its assets.
                # No firstStep, password, OTP, SMS or save action is performed here.
                preloaded = window.evaluate_js("""(() => {
                    if (!window.jQuery || !window.editWithValidate || !document.getElementById('validateAuthDiv')
                        || !document.getElementById('updateWithValidateDiv') || typeof buildCaptcha !== 'function') return false;
                    buildCaptcha();
                    return !!window.captcha && typeof captcha.show === 'function';
                })()""")
                if not preloaded:
                    raise ValueError('Official verification page changed')
                phase['ready'] = True
                if on_preloaded:
                    on_preloaded({'status': 'preloaded'})
            elif native_direct:
                phase['ready'] = True
                if binding:
                    # ExecuteScriptAsync returns immediately: do not wait for JS from WinForms.
                    window.native.Invoke(Action(lambda: window.native.webview.CoreWebView2.ExecuteScriptAsync(
                        native_binding_script(context['edit_type']))))
                if inspect_only:
                    result['status'] = 'ready'
                    stopped.set()
                else:
                    window.show()
            elif direct_profile or marketing:
                # Render only the account's real page; don't recreate its editor locally.
                # forms, validation and per-account permissions remain authoritative.
                phase['ready'] = True
                window.show()
            else:
                window.evaluate_js(script)
                phase['ready'] = True
                if inspect_only:
                    result['status'] = 'ready'
                    stopped.set()
                else:
                    window.show()
        except Exception:
            result['status'] = 'error'
            stopped.set()

    def activate_direct(request: dict) -> None:
        nonlocal binding, direct_profile
        opening = request.get('open', {})
        mode = opening.get('mode')
        edit_type = opening.get('edit_type')
        if mode not in {'profile', 'binding'} or (mode == 'binding' and edit_type not in {'email', 'mobileNO'}):
            result['status'] = 'error'
            stopped.set()
            return
        binding, direct_profile = mode == 'binding', mode == 'profile'
        context['mode'] = mode
        context['edit_type'] = edit_type
        if direct_profile:
            try:
                context['path'] = checked_direct_profile_path(opening.get('path'))
            except ValueError:
                result['status'] = 'error'
                stopped.set()
                return
        phase['active'] = True

        def reveal() -> None:
            from System.Drawing import Point, Size
            native = window.native
            bounds = request.get('bounds', context['bounds'])
            native.Location = Point(int(bounds[0]), int(bounds[1]))
            native.Size = Size(int(bounds[2]), int(bounds[3]))
            native.Text = ('\u7ed1\u5b9a\u90ae\u7bb1' if edit_type == 'email' else
                           '\u7ed1\u5b9a\u624b\u673a') if binding else '\u57fa\u672c\u8d44\u6599'
            native.Show()
            native.Activate()
            # Opening never waits for slow assets or an official validation request.
            if direct_profile:
                navigate_direct_profile(native.webview.CoreWebView2, origin, context['path'])
            if phase['ready'] and binding:
                native.webview.CoreWebView2.ExecuteScriptAsync(native_binding_script(edit_type))
        window.native.Invoke(Action(reveal))
        if on_preloaded:
            on_preloaded({'status': 'opened'})

    def monitor() -> None:
        idle_deadline = time.monotonic() + (600 if context.get('preload') else (900 if binding else (21600 if marketing or direct_profile else 285)))
        while not stopped.wait(.04 if context.get('preload') and not phase['active'] else .15):
            if not phase['active']:
                if time.monotonic() > idle_deadline:
                    break
                if not phase['seeded'] or activation is None:
                    continue
                if not context.get('warm_direct') and not phase['ready']:
                    continue
                try:
                    request = activation.get_nowait()
                except queue.Empty:
                    continue
                if context.get('warm_direct'):
                    try:
                        activate_direct(request)
                    except Exception:
                        result['status'] = 'error'
                        break
                    idle_deadline = time.monotonic() + 900
                    continue
                if request.get('activate') not in {'email', 'mobileNO'}:
                    result['status'] = 'error'
                    break
                context['edit_type'] = request['activate']
                phase['active'] = True
                idle_deadline = time.monotonic() + 900
                try:
                    window.evaluate_js(binding_script(context['edit_type']))
                    if not inspect_only:
                        def reveal() -> None:
                            from System.Drawing import Point, Size
                            bounds = request.get('bounds', context['bounds'])
                            native = window.native
                            native.Location = Point(int(bounds[0]), int(bounds[1]))
                            native.Size = Size(int(bounds[2]), int(bounds[3]))
                            native.Text = ('绑定邮箱' if context['edit_type'] == 'email' else '绑定手机') + ' · 后台原生流程'
                            native.Show()
                            native.Activate()
                        window.native.Invoke(Action(reveal))
                except Exception:
                    result['status'] = 'error'
                    break
            if time.monotonic() > idle_deadline:
                result['status'] = 'error'
                break
            if marketing or direct_profile or native_direct:
                continue
            if phase['ready'] and phase['active']:
                try:
                    status = window.evaluate_js(f'window.{state_name} && window.{state_name}.phase')
                    if binding and not phase['opened']:
                        if window.evaluate_js("!!window.jQuery('#validateAuthDiv:visible').length"):
                            phase['opened'] = True
                            if on_preloaded:
                                on_preloaded({'status': 'active_ready'})
                            if inspect_only:
                                result['status'] = 'ready'
                                break
                    if status in {'sms_sent', 'saved', 'expired', 'cancelled'}:
                        result['status'] = status
                        break
                    if status == 'uncertain' and binding:
                        result['status'] = status
                        break
                    if status in {'rejected', 'uncertain'}:
                        stopped.wait(1)
                        result['status'] = status
                        break
                except Exception:
                    result['status'] = 'error'
                    break
        stopped.set()
        try:
            window.destroy()
        except Exception:
            pass

    window.events.loaded += loaded
    def closed() -> None:
        stopped.set()
        if native_direct and on_closed:
            # Return the result before WinForms starts potentially slow profile cleanup.
            # pywebview dispatches this callback off its native UI thread.
            on_closed(dict(result))

    window.events.closed += closed
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
    webview.start(monitor, gui='edgechromium', debug=False, private_mode=True,
                  user_agent=context.get('user_agent', ''))
    return result


def worker_main() -> int:
    """Consume a bounded private pipe payload; print only a non-sensitive outcome."""
    def pipe(name: str, handle_id: int, mode: str) -> Any:
        stream = getattr(sys, name)
        if stream is not None:
            return stream.buffer
        # PyInstaller --windowed intentionally sets sys.stdin/stdout to None,
        # but the parent-supplied Windows standard handles remain anonymous pipes.
        import msvcrt
        from ctypes import wintypes as w
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetStdHandle.argtypes = [w.DWORD]
        kernel.GetStdHandle.restype = w.HANDLE
        handle = kernel.GetStdHandle(handle_id & 0xffffffff)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise OSError('Missing private pipe')
        return os.fdopen(msvcrt.open_osfhandle(handle, os.O_BINARY), mode)

    result = {'status': 'error'}
    try:
        input_pipe, output_pipe = pipe('stdin', -10, 'rb'), pipe('stdout', -11, 'wb')
        raw = input_pipe.readline(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError('Oversize context')
        context = json.loads(raw.decode('utf-8'))
        if context.get('preload'):
            activation = queue.Queue(maxsize=1)
            def read_activation() -> None:
                try:
                    line = input_pipe.readline(4097)
                    if not line or len(line) > 4096:
                        activation.put({'activate': 'cancel'})
                    else:
                        activation.put(json.loads(line.decode('utf-8')))
                except Exception:
                    activation.put({'activate': 'cancel'})
            def notify(event: dict) -> None:
                output_pipe.write(json.dumps(event).encode('utf-8') + b'\n')
                output_pipe.flush()
            threading.Thread(target=read_activation, name='pospal-binding-command', daemon=True).start()
            result = run_worker(context, activation=activation, on_preloaded=notify, on_closed=notify)
        else:
            result = run_worker(context)
    except Exception:
        pass
    try:
        output_pipe.write(json.dumps(result).encode('utf-8') + b'\n')
        output_pipe.flush()
    except (OSError, UnboundLocalError):
        pass
    return 0
