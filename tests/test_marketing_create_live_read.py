"""Opt-in requests-only account checks; never call a save/issue/delete endpoint."""
from __future__ import annotations
import os
import unittest

from main import PospalClient
from marketing_create import CREATE_KINDS, MarketingCreateService


@unittest.skipUnless(os.environ.get('POSPAL_LIVE_USER') and os.environ.get('POSPAL_LIVE_PASSWORD'),
                     'Live create read-only discovery is opt-in')
class CreateLiveDiscovery(unittest.TestCase):
    def test_actual_entries_and_option_shapes_without_submitting(self) -> None:
        client=PospalClient()
        requests=[]
        original=client._request
        reads={'/Category/LoadCategoryDDLJson','/PassProduct/LoadPassProductCategorys',
               '/account/SignIn'}
        def only_read(method, url, **kwargs):
            from urllib.parse import urlsplit
            path=urlsplit(url).path
            if method.upper() not in ('GET','HEAD') and path not in reads:
                raise AssertionError('Live probe tried a non-read contract')
            requests.append((method.upper(),path))
            return original(method,url,**kwargs)
        client._request=only_read
        try:
            client.login(os.environ['POSPAL_LIVE_USER'],os.environ['POSPAL_LIVE_PASSWORD'])
            for kind in CREATE_KINDS:
                with self.subTest(kind=kind):
                    service=MarketingCreateService(client,kind)
                    draft=service.load()
                    self.assertTrue(draft.label)
                    self.assertTrue(draft.official_summary)
                    self.assertEqual(service.state,'idle')
                    if kind in ('pass','prepaid','shopping'):
                        options=service.read_options('category' if kind=='pass' else 'categories')
                        self.assertTrue(all(x.get('text') and x.get('value') for x in options))
                        print('Live create discovery %s: entry verified; %d native fields; selector read OK; no write'%(kind,len(draft.fields)))
                    else:
                        self.assertTrue(draft.fields)
                        print('Live create discovery %s: entry verified; verified basic native fields loaded; unsupported rule options remain blocked; no write'%kind)
            self.assertFalse(any('/save' in path.lower() or '/delete' in path.lower() for _,path in requests))
        finally:
            client.session.close()


if __name__=='__main__':unittest.main()
