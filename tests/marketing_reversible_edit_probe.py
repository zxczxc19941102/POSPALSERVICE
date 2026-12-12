"""Opt-in reversible edits on existing test records; never generate cards or delete."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from uuid import uuid4
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    """Keep baselines in memory and restore only the chosen scalar after readback."""
    if os.environ.get('POSPAL_ALLOW_REVERSIBLE_LIVE_EDIT') != '1':
        raise RuntimeError('Explicit reversible-edit opt-in is required')
    from main import PospalClient
    from marketing_actions import INSPECT_READ_PATHS
    from marketing_query import MarketingQuery, MarketingReader
    from marketing_native import NativeMarketingService
    from pass_editor import PassEditorService

    client = PospalClient()
    client.login(os.environ['POSPAL_LIVE_USER'], os.environ['POSPAL_LIVE_PASSWORD'])
    original = client._request
    allowed_writes = {'/PassProduct/SavePassProduct', '/GiftPackage/SaveGiftPackage', '/CustomerPrivilegeCard/SaveRule'}
    def bounded(method: str, url: str, **kwargs):
        if method.upper() not in {'GET', 'HEAD'} and urlsplit(url).path not in INSPECT_READ_PATHS | allowed_writes:
            raise AssertionError('Non-reversible operation blocked')
        return original(method, url, **kwargs)
    client._request = bounded
    failed = False
    try:
        for kind, control, key in [('pass', 'btnEditPassProduct', 'instructions'),
                                   ('privilege', 'btnEditRule', 'Description'), ('gift', 'btnEdit', 'name')]:
            query = MarketingQuery()
            page = MarketingReader(client).query(kind, query)
            action = next(a for row in page.rows for a in row.actions if a.control == control)
            def new_service():
                return PassEditorService(client) if kind == 'pass' else NativeMarketingService(client, kind, query, action)
            def read(service):
                return service.load(query, action) if kind == 'pass' else service.load_edit()
            def record(draft):
                return draft.detail if kind == 'pass' else draft.record
            def save(service, draft, value):
                return service.save(draft, {key: value}, lambda _: None) if kind == 'pass' else service.save_edit(draft, {key: value})
            service = new_service()
            draft = read(service)
            before = record(draft).get(key)
            def normalized(value):
                return str(value or '').strip()
            changed = (normalized(before) + ' [probe-' + uuid4().hex[:6] + ']').strip()
            applied = False
            error = None
            restored = False
            try:
                save(service, draft, changed)
                applied = normalized(record(read(new_service())).get(key)) == changed
            except Exception as exc:
                error = type(exc).__name__
            finally:
                # A failed response can still mean the server committed. Always reread.
                recovery = new_service()
                current = read(recovery)
                value = record(current).get(key)
                if normalized(value) == normalized(before):
                    restored = True
                elif normalized(value) == changed:
                    if before is None:
                        # Native field editing normalizes absent text to an empty string.
                        baseline = ''
                    else:
                        baseline = before
                    save(recovery, current, baseline)
                    restored = normalized(record(read(new_service())).get(key)) == normalized(before)
                else:
                    # Do not overwrite a concurrent human change to the same field.
                    raise RuntimeError('Concurrent field change: automatic restore blocked')
            print(json.dumps({'kind': kind, 'write_readback': applied, 'restored': restored, 'error_type': error}))
            failed |= not applied or not restored
            if not restored:
                break
    finally:
        client.session.close()
    return 1 if failed else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'probe_failed': type(exc).__name__}))
        raise SystemExit(1)
