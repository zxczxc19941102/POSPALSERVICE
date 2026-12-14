"""Copy the current account origin and cookies without network access."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

from mobile_verification import MobileVerification, WORKER_FLAG, _ProcessJob, worker_startupinfo
from profile_binding import BINDING_SAVED, FIELDS


def binding_snapshot(client: Any, field: str = 'bound_mobile') -> dict:
    """No extra GET: the live official document validates its own DOM and login."""
    from mobile_verification import checked_origin, session_cookies
    if field not in FIELDS:
        raise ValueError('不支持的绑定资料类型')
    client._raise_if_cancelled()
    return {'origin': checked_origin(client.account_origin), 'mode': 'binding',
            'edit_type': FIELDS[field], 'cookies': session_cookies(client), 'user_agent': client.UA}


def session_stamp(context: dict) -> str:
    """An in-memory digest compares session identity without retaining a second cookie copy."""
    cookies = sorted(context['cookies'], key=lambda item: (item['domain'], item['path'], item['name']))
    return hashlib.sha256(json.dumps([context['origin'], cookies, context['user_agent']], sort_keys=True).encode()).hexdigest()


class WarmBindingVerification(MobileVerification):
    """A single hidden page; one activation, no timer retries, ten minute idle cap."""
    def __init__(self, bounds: tuple[int, int, int, int], owner: int) -> None:
        super().__init__(bounds, owner)
        self.ready = threading.Event()
        self.opened = threading.Event()
        self.visible = threading.Event()
        self.finished = threading.Event()
        self.started = threading.Event()
        self._stamp = ''
        self._created = time.monotonic()
        self._claimed = False
        self._result = 'error'
        self._thread: threading.Thread | None = None

    def reusable(self, context: dict) -> bool:
        with self._lock:
            return (not self._cancelled and not self._claimed and not self.finished.is_set()
                    and time.monotonic() - self._created < 600 and self._stamp == session_stamp(context))

    def preload(self, context: dict) -> None:
        """Start once; the sole preparation thread never touches Tk or shows a window."""
        with self._lock:
            if self._thread is not None or self._cancelled:
                return
            self._stamp = session_stamp(context)
            self._created = time.monotonic()
            self._thread = threading.Thread(target=self._prepare, args=(context,),
                                            name='pospal-binding-preload', daemon=True)
            self._thread.start()

    def _preload_payload(self, context: dict) -> dict:
        """Keep preparation separate from the user's activation request."""
        return dict(context, preload=True, bounds=self.bounds, owner=self.owner)

    def _activation_payload(self, context: dict) -> dict:
        """Original verification protocol, retained for existing callers."""
        return {'activate': context['edit_type'], 'bounds': self.bounds}

    def _prepare(self, context: dict) -> None:
        command = [sys.executable]
        if not getattr(sys, 'frozen', False):
            command += ['-B', str(Path(__file__).with_name('main.py'))]
        command += [WORKER_FLAG]
        process = None
        try:
            with self._lock:
                if self._cancelled:
                    return
            # Never hold the cancellation lock across process creation or pipe IO.
            # Tk's stop/close path must not wait for a slow Windows loader.
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'NORMAL_PRIORITY_CLASS', 0),
                cwd=str(Path(__file__).parent), startupinfo=worker_startupinfo())
            job = _ProcessJob(process)
            with self._lock:
                self._process, self._job = process, job
                cancelled = self._cancelled
            if cancelled:
                job.close()
                return
            payload = self._preload_payload(context)
            process.stdin.write(json.dumps(payload) + '\n')
            process.stdin.flush()
            self.started.set()
            # Only small non-sensitive events are returned; cookie values never echo.
            while True:
                line = process.stdout.readline(1025)
                if not line:
                    break
                event = json.loads(line)
                if event.get('status') == 'preloaded':
                    self.ready.set()
                elif event.get('status') == 'opened':
                    self.visible.set()
                elif event.get('status') == 'active_ready':
                    self.opened.set()
                else:
                    self._result = event.get('status', 'error')
                    break
        except (OSError, ValueError, TypeError):
            self._result = 'error'
        finally:
            self.started.set()
            self.finished.set()
            self.cancel()
            if process is not None:
                if process.poll() is None:
                    try:
                        process.terminate()
                    except OSError:
                        pass
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                for stream in (process.stdin, process.stdout):
                    if stream:
                        stream.close()
            with self._lock:
                self._process = None

    def run(self, context: dict) -> str:
        """Activate once; any failed activation must release the hidden engine too."""
        try:
            return self._activate(context)
        finally:
            self.cancel()

    def _activate(self, context: dict) -> str:
        self.preload(context)
        if not self.started.wait(10):
            self.cancel()
            raise ValueError('验证引擎未就绪，请重试')
        with self._lock:
            if self._claimed:
                raise ValueError('验证窗口已打开，请勿重复操作')
            if self._stamp != session_stamp(context):
                raise ValueError('账号会话已变化，请重新打开验证窗口')
            process = self._process
            if self._cancelled or self.finished.is_set() or process is None or process.poll() is not None:
                raise ValueError('预加载窗口已失效，请重新打开')
            self._claimed = True
        try:
            process.stdin.write(json.dumps(self._activation_payload(context)) + '\n')
            process.stdin.flush()
        except (OSError, ValueError):
            raise ValueError('\u9a8c\u8bc1\u7a97\u53e3\u5df2\u5931\u6548\uff0c\u8bf7\u91cd\u65b0\u6253\u5f00') from None
        if not self.finished.wait(920):
            self.cancel()
            raise ValueError('验证等待超时；若已提交保存，请刷新核对')
        status = self._result
        if status == 'saved':
            return BINDING_SAVED
        if status == 'cancelled':
            return '绑定窗口已关闭；若已提交保存，请刷新核对后台结果'
        if status == 'uncertain':
            raise ValueError('后台保存结果不确定，请刷新核对，不要重复提交')
        if status == 'expired':
            raise ValueError('登录已失效，请重新登录后验证')
        raise ValueError('后台验证页面未能就绪，请重新打开或检查网络')


class WarmProfileVerification(WarmBindingVerification):
    """Reuse one account-bound official page without blocking activation on page load."""

    def _preload_payload(self, context: dict) -> dict:
        return dict(context, mode='profile', native_direct=True, warm_direct=True,
                    preload=True, path='/Setting/Info', bounds=self.bounds, owner=self.owner)

    def _activation_payload(self, context: dict) -> dict:
        opening = {'mode': context['mode']} if 'mode' in context else {}
        if context.get('mode') == 'binding' and 'edit_type' in context:
            opening['edit_type'] = context['edit_type']
        if context.get('mode') == 'profile':
            opening['path'] = context.get('path', '/Setting/Info')
        return {'open': opening, 'bounds': self.bounds, 'owner': self.owner}
