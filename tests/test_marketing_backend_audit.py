"""Opt-in official marketing read audit; all business writes are blocked."""
from __future__ import annotations
import json
import os
import unittest
from urllib.parse import urlsplit

@unittest.skipUnless(os.environ.get('POSPAL_MARKETING_AUDIT') == '1' and os.environ.get('POSPAL_LIVE_USER') and os.environ.get('POSPAL_LIVE_PASSWORD'), 'Official read audit is opt-in')
class BackendAudit(unittest.TestCase):
    def test_official_pages_and_date_contract(self):
        from main import PospalClient
        from marketing_actions import INSPECT_READ_PATHS
        from marketing_query import MarketingReader, MarketingQuery
        from marketing_create import CREATE_KINDS, MarketingCreateService
        from marketing_native import NativeMarketingService
        from pass_editor import PassEditorService
        c = PospalClient()
        original = c._request
        def readonly(method, url, **kwargs):
            if method.upper() not in ('GET', 'HEAD') and urlsplit(url).path not in INSPECT_READ_PATHS | {'/account/SignIn'}:
                raise AssertionError('Business write blocked by read audit')
            return original(method, url, **kwargs)
        c._request = readonly
        try:
            c.login(os.environ['POSPAL_LIVE_USER'], os.environ['POSPAL_LIVE_PASSWORD'])
            for kind in ('pass', 'coupon', 'prepaid', 'shopping', 'privilege', 'gift', 'custom_code'):
                with self.subTest(kind=kind):
                    reader = MarketingReader(c)
                    try:
                        page = reader.query(kind, MarketingQuery())
                    except Exception as exc:
                        print('Official query ' + kind + ': BLOCKED ' + type(exc).__name__)
                        raise AssertionError('Official query unavailable: ' + kind) from None
                    print('Official query ' + kind + ': columns=' + str(len(page.columns)) + '; rows parsed; read only')
                    for action in [a for row in page.rows for a in row.actions if a.control in {'btnEditPassProduct', 'btnEditPromotion', 'btnEditRule', 'btnEdit', 'updateGroup'}][:3]:
                        if kind == 'pass':
                            draft = PassEditorService(c).load(MarketingQuery(), action)
                            self.assertTrue(draft.detail)
                        else:
                            service = NativeMarketingService(c, kind, MarketingQuery(), action)
                            draft = service.load_edit()
                            self.assertTrue(draft.fields)
                            if not draft.write_block:
                                service.payload(draft, {})
                        print('Official edit ' + kind + ': detail read; ' + ('SAVE BLOCKED (incomplete contract)' if kind != 'pass' and draft.write_block else 'payload validated locally') + '; no save')
                    if kind not in CREATE_KINDS:
                        continue
                    draft = MarketingCreateService(c, kind).load()
                    self.assertTrue(draft.fields or draft.write_block)
                    print('Official create ' + kind + ': form read; ' + ('SAVE BLOCKED (unverified contract)' if draft.write_block else 'fields=' + str(len(draft.fields))) + '; no save')
                    if kind == 'coupon' and not draft.write_block:
                        dates = [f for f in draft.fields if f.kind == 'date']
                        self.assertEqual(len(dates), 4)
                        self.assertTrue(all(f.date_min and f.date_max for f in dates))
                        print('Official coupon picker: ' + dates[0].date_min + ' to ' + dates[0].date_max)
        finally:
            c.session.close()
