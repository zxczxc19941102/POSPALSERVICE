"""Cancellation and warm-window protocol regressions for slow process/pipe IO."""
from __future__ import annotations
import ast
import json
import os
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock, patch
import main
from binding_preload import WarmProfileVerification, session_stamp
from mobile_verification import MobileVerification, native_binding_script, worker_startupinfo

ORIGIN = 'https://beta64.pospal.cn'


def context() -> dict:
    return dict(origin=ORIGIN, mode='binding', edit_type='email', user_agent='offline',
                cookies=[dict(domain='.pospal.cn', path='/', name='auth', value='UNIT',
                              secure=True, http_only=True)])


class WindowLatencyTests(unittest.TestCase):
    def test_slow_process_creation_never_holds_the_main_thread_cancellation_lock(self) -> None:
        for cls in (MobileVerification, WarmProfileVerification):
            with self.subTest(worker=cls.__name__):
                started, release = threading.Event(), threading.Event()
                process = Mock()
                process.poll.return_value = 0
                process.stdout.readline.return_value = ''
                process.communicate.return_value = ('{"status":"cancelled"}', None)
                errors: list[BaseException] = []
                def slow_start(*_args, **_kwargs):
                    started.set()
                    release.wait(2)
                    return process
                worker = cls((0, 0, 800, 600), 0)
                def run() -> None:
                    try:
                        worker.run(context())
                    except ValueError:
                        pass  # Cancellation may invalidate a not-yet-started warm engine.
                    except BaseException as exc:
                        errors.append(exc)
                with patch('mobile_verification.subprocess.Popen', side_effect=slow_start), \
                        patch('mobile_verification._ProcessJob'), patch('binding_preload._ProcessJob'):
                    thread = threading.Thread(target=run, daemon=True)
                    thread.start()
                    self.assertTrue(started.wait(1))
                    before = time.monotonic()
                    worker.cancel()
                    elapsed = time.monotonic() - before
                    release.set()
                    thread.join(3)
                    self.assertLess(elapsed, .1, 'Stop blocked on process creation')
                    self.assertFalse(thread.is_alive())
                    if isinstance(worker, WarmProfileVerification):
                        worker._thread.join(3)
                self.assertFalse(errors)

    def test_native_show_receipt_does_not_end_the_window_protocol(self) -> None:
        process = Mock()
        process.poll.return_value = None
        process.stdout.readline.side_effect = [json.dumps({'status': status}) + '\n'
                                              for status in ('preloaded', 'opened', 'cancelled')]
        worker = WarmProfileVerification((0, 0, 800, 600), 0)
        with patch('binding_preload.subprocess.Popen', return_value=process), \
                patch('binding_preload._ProcessJob'):
            worker._prepare(context())
        self.assertTrue(worker.ready.is_set())
        self.assertTrue(worker.visible.is_set())
        self.assertEqual(worker._result, 'cancelled')
        self.assertEqual(process.stdout.readline.call_count, 3)

    def test_silent_test_children_have_an_explicit_private_desktop(self) -> None:
        with patch.dict(os.environ, {'POSPAL_TEST_DESKTOP': 'PospalTests_fixture', 'POSPAL_TEST_STATION': 'Service_fixture'}):
            self.assertEqual(worker_startupinfo().lpDesktop, 'Service_fixture\\PospalTests_fixture')
        with patch.dict(os.environ, {'POSPAL_TEST_DESKTOP': ''}):
            self.assertIsNone(worker_startupinfo())

    def test_loading_warm_page_is_reusable_without_waiting_for_ready(self) -> None:
        worker = WarmProfileVerification((0, 0, 800, 600), 0)
        worker._stamp = session_stamp(context())
        self.assertFalse(worker.ready.is_set())
        self.assertTrue(worker.reusable(context()))
        address_context = dict(context(), mode='profile', path='/Setting/Info?defaultAction=openAddress')
        payload = worker._activation_payload(address_context)
        self.assertEqual(payload['open'], {'mode': 'profile', 'path': '/Setting/Info?defaultAction=openAddress'})
        self.assertNotIn('cookies', payload)
        preload = worker._preload_payload(context())
        self.assertTrue(preload['native_direct'])
        self.assertTrue(preload['warm_direct'])
        self.assertEqual(preload['mode'], 'profile')
        self.assertEqual(preload['path'], '/Setting/Info')

    def test_native_binding_has_no_cover_or_polling_or_reimplemented_ajax(self) -> None:
        for target in ('email', 'mobileNO'):
            script = native_binding_script(target)
            for forbidden in ('appendChild', 'createElement', 'pospal.ajax', 'setInterval', 'captcha.verify'):
                self.assertNotIn(forbidden, script)
            self.assertIn('editWithValidate.firstStep(target)', script)
            self.assertIn('setTimeout', script)
        with self.assertRaises(ValueError):
            native_binding_script('unsupported')

    def test_browser_dispatch_precedes_tk_and_business_module_imports(self) -> None:
        source = Path(main.__file__).read_text(encoding='utf-8')
        tree = ast.parse(source)
        dispatch = next(node.lineno for node in tree.body if isinstance(node, ast.If)
                        and '--mobile-verification' in ast.get_source_segment(source, node))
        tk_import = next(node.lineno for node in tree.body if isinstance(node, ast.Import)
                         and any(a.name == 'tkinter' for a in node.names))
        self.assertLess(dispatch, tk_import)


class WindowPoolUiTests(unittest.TestCase):
    def setUp(self) -> None:
        with patch.object(main, 'load_config', return_value={}):
            self.app = main.App(silent_smoke=True)
        self.frame = self.app.main_frame
        self.frame._logged_in = True
        self.frame.info = {'username': 'offline'}
        self.client = Mock(account_origin=ORIGIN, UA='offline')
        self.app._client = self.client
        self.cookie_patch = patch('backend_ui.session_cookies', return_value=context()['cookies'])
        self.cookie_patch.start()

    def tearDown(self) -> None:
        self.frame._cancel_mobile_verification()
        for job in self.app.tk.call('after', 'info'):
            self.app.after_cancel(job)
        self.app._on_close()
        self.cookie_patch.stop()

    def test_preload_is_single_owned_page_and_click_claims_it_before_ready(self) -> None:
        with patch('backend_ui.WarmProfileVerification') as factory, \
                patch('backend_ui.MobileVerification') as cold:
            self.frame._warm_profile_browser()
            self.frame._warm_profile_browser()
            factory.assert_called_once()
            browser = factory.return_value
            browser.preload.assert_called_once()
            self.assertEqual(browser.preload.call_args.args[0]['mode'], 'profile')
            browser.reusable.return_value = True
            self.assertIs(self.frame._take_profile_browser(context(), (1, 2, 800, 600), 123), browser)
            self.assertIsNone(self.frame._profile_preloaded)
            self.assertEqual(browser.bounds, (1, 2, 800, 600))
            cold.assert_not_called()
            self.client._request.assert_not_called()

    def test_session_mismatch_discards_warm_engine_and_uses_new_owned_window(self) -> None:
        browser = Mock()
        browser.reusable.return_value = False
        self.frame._profile_preloaded = browser
        with patch('backend_ui.MobileVerification') as cold:
            self.assertIs(self.frame._take_profile_browser(context(), (0, 0, 800, 600), 0), cold.return_value)
        browser.cancel.assert_called_once()
        self.assertIsNone(self.frame._profile_preloaded)

    def test_stop_closes_idle_preload_and_active_window_without_starting_more_work(self) -> None:
        idle, active = Mock(), Mock()
        self.frame._profile_preloaded, self.frame._profile_browser = idle, active
        self.frame._cancel_mobile_verification()
        idle.cancel.assert_called_once()
        active.cancel.assert_called_once()
        self.assertIsNone(self.frame._profile_preloaded)
        self.assertIsNone(self.frame._profile_browser)
        self.frame._global_stopped = True
        with patch('backend_ui.WarmProfileVerification') as factory:
            self.frame._warm_profile_browser()
        factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
