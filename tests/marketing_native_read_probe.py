"""Opt-in real read-only native marketing probe; no Tk/browser or business writes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    """Verify real detail contracts without printing names, tokens or credentials."""
    from main import PospalClient
    from marketing_actions import INSPECT_READ_PATHS
    from marketing_query import MarketingQuery, MarketingReader
    from marketing_native import NativeMarketingService, NativeError
    from pass_editor import PassEditorService
    client = PospalClient()
    client.login(os.environ['POSPAL_LIVE_USER'], os.environ['POSPAL_LIVE_PASSWORD'])
    original = client._request
    allowed = INSPECT_READ_PATHS | {'/Promotion/ProduceCoupon', '/GiftPackage/ProduceCode'}
    def readonly(method: str, url: str, **kwargs):
        if method.upper() not in {'GET', 'HEAD'} and urlsplit(url).path not in allowed:
            raise AssertionError('Probe blocked a write request')
        return original(method, url, **kwargs)
    client._request = readonly
    try:
        for kind, control in [('pass', 'btnEditPassProduct'), ('coupon', 'btnProduceCode'),
                ('prepaid', 'btnCreateCard'), ('privilege', 'btnEditRule'), ('gift', 'btnEdit')]:
            reader, query = MarketingReader(client), MarketingQuery()
            page = reader.query(kind, query)
            actions = [a for row in page.rows for a in row.actions if a.control == control]
            if not actions:
                print(json.dumps({'kind': kind, 'records': page.total, 'no_entry': True})); continue
            action = actions[0]
            if kind == 'pass':
                draft = PassEditorService(client).load(query, action)
                result = {'kind': kind, 'records': page.total,
                          'name_present': bool(draft.detail.get('description')), 'type_present': 'passProductType' in draft.detail}
            else:
                service = NativeMarketingService(client, kind, query, action)
                if kind in ('prepaid', 'coupon'):
                    ctx = service.code_context()
                    template_verified = False
                    if kind == 'prepaid':
                        with tempfile.TemporaryDirectory(prefix='pospal-template-') as directory:
                            service.download_card_template(str(Path(directory) / 'template.xls'))
                            template_verified = True
                    result = {'kind': kind, 'records': page.total, 'template_verified': template_verified, 'limit': ctx['limit'], 'summary': bool(ctx.get('summary')),
                              'payments': len(ctx.get('payments', [])), 'cashiers': len(ctx.get('cashiers', []))}
                else:
                    draft = service.load_edit()
                    service.payload(draft, {})
                    result = {'kind': kind, 'records': page.total, 'native_fields': len(draft.fields), 'save_payload_built': True}
            print(json.dumps(result))
        page = MarketingReader(client).query('gift', MarketingQuery())
        action = next((a for row in page.rows for a in row.actions if a.control == 'shareCouponQrCode'), None)
        if action:
            try:
                NativeMarketingService(client, 'gift', MarketingQuery(), action).activity()
                print(json.dumps({'kind': 'activity', 'valid': True}))
            except NativeError:
                print(json.dumps({'kind': 'activity', 'valid': False, 'server_rejected': True}))
    finally:
        client.session.close()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Exception messages can include URL/query secrets; log only the safe type.
        print(json.dumps({'probe_failed': type(exc).__name__}))
        raise SystemExit(1)
