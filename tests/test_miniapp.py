"""Offline fixtures test the observed SPA contract, not real server credentials."""
from copy import deepcopy
import threading
import unittest
from unittest.mock import patch

import main
from miniapp import MiniAppReader, MiniAppReadError, PaymentConfig, MiniAppSnapshot, release_row


SECRET = "OFFLINE-FIXTURE-SECRET-DO-NOT-LOG"
ASSET = "https://staticcdn.pospal.cn/customize/v-fixture/static/js/"
BASE = "https://fixture-82.pospal.cn"


class Response:
    def __init__(self, data=None, text="", status=200, headers=None):
        self._data = data
        self.content = text.encode("utf-8")
        self.status_code = status
        self.headers = headers or {}

    def json(self):
        if self._data is None:
            raise ValueError("not JSON")
        return self._data


class FixtureBackend:
    """A bounded deterministic transport for the routes observed in the SPA."""

    def __init__(self):
        self.calls = []
        self.rows = [{"id": 0, "miniAppId": "wx-offline-fixture", "userId": "store-offline-fixture", "appType": 1, "miniSecret": SECRET}]
        self.editable = True
        self.publish = True
        self.result = None
        self.domain = "fixture-82"
        self.redirect = ""
        self.fail_asset = False

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/Eshop/Wxminiapp"):
            return Response(text='<input id="hf_userId" value="123"><input id="hf_domain" value="fallback-82"><input id="hf_oem" value="">')
        if url.endswith("/EShop/LoadDecorationToken"):
            return Response({"successed": True, "token": "OFFLINE-SSO-TOKEN", "domain": self.domain})
        if "/wkb/account/sso/" in url:
            return Response(status=302, headers={"Location": self.redirect}) if self.redirect else Response()
        if url == BASE + "/wkbv2":
            return Response(text='<script src="' + ASSET + 'app.js"></script>')
        if url == ASSET + "app.js":
            return Response(text="Promise.all([e.e(1215),e.e(6890)]).then(e.bind(e,31596))")
        if url == ASSET + "6890.js":
            return Response(text='path:"pay",component:function(){return e.e(9636).then(e.bind(e,39636))},name:"Pay";' +
                            'name:"MiniAppReleaseIndex",component:function(){return e.e(3907).then(e.bind(e,13907))}')
        if url == ASSET + "9636.js":
            return Response(status=404) if self.fail_asset else Response(text=(
                't._v("编辑");handleOpenDialog;dialogForm.miniSecret;' if self.editable else "") +
                'url:"/wkb/MiniAppConfigV2/GetConfigs"')
        if url == ASSET + "3907.js":
            return Response(text='url:"/wkb/Publish/ReleaseMiniApp";autoAddWxTemplate;appid:e.miniAppId;url:"/wkb/Publish/Detail";storeToken:t.userId' if self.publish else "")
        if url.endswith("/wkb/MiniAppConfigV2/GetConfigs"):
            return self.result or Response({"successed": True, "result": deepcopy(self.rows)})
        if url.endswith("/wkb/Publish/Detail"):
            return Response({"successed": True, "result": {"openAuth": {"authorized": True},
                            "privacySettingState": "\u5df2\u8bbe\u7f6e",
                            "authorizerInterfaces": {"interface_list": [{"api_desc": "\u7528\u6237\u4fe1\u606f", "status": 5},
                                {"api_desc": "\u4f4d\u7f6e\u4fe1\u606f", "status": 3, "fail_reason": "\u5f85\u5ba1\u6838"}]}}})
        raise AssertionError("Unexpected fixture request")


class MiniAppReaderTests(unittest.TestCase):
    def setUp(self):
        self.backend = FixtureBackend()
        self.reader = MiniAppReader(self.backend, lambda: None)

    def load(self):
        return self.reader.load("https://beta82.pospal.cn")

    def test_dynamic_host_sso_and_real_field_mapping(self):
        snapshot = self.load()
        self.assertEqual(snapshot.origin, BASE)
        self.assertEqual(snapshot.payments[0].config_id, "0")
        self.assertEqual(snapshot.payments[0].app_id, "wx-offline-fixture")
        self.assertEqual(snapshot.payments[0].app_secret, SECRET)
        self.assertTrue(snapshot.editable)
        self.assertEqual(snapshot.release_endpoint, "/wkb/Publish/ReleaseMiniApp")
        request = self.backend.calls[-1]
        self.assertEqual(request[2]["headers"]["WKBVERSION"], "v-fixture")
        posts = [url for method, url, _kwargs in self.backend.calls if method == "POST"]
        self.assertEqual(posts, ["https://beta82.pospal.cn/EShop/LoadDecorationToken", BASE + "/wkb/MiniAppConfigV2/GetConfigs"])

    def test_refresh_releases_reuses_verified_origin_and_only_reads_configs(self):
        first = self.load()
        self.backend.rows[0]["latestAuditStatus"] = {"auditid": 7, "status": 2}
        rows = self.reader.refresh_releases()
        self.assertEqual(rows[0]["status"], "\u5ba1\u6838\u4e2d")
        self.assertEqual(sum(url.endswith("/wkb/MiniAppConfigV2/GetConfigs") for _, url, _ in self.backend.calls), 2)
        self.assertFalse(any(method != "POST" and "/wkb/" in url for method, url, _ in self.backend.calls[-1:]))

    def test_release_detail_uses_verified_official_payload_and_account_row_key(self):
        self.load()
        detail = self.reader.release_detail("wx-offline-fixture", "store-offline-fixture")
        self.assertEqual(detail["authorization"], "\u5df2\u6388\u6743")
        self.assertEqual(detail["privacy"], "\u5df2\u8bbe\u7f6e")
        self.assertEqual(detail["interfaces"], "\u7528\u6237\u4fe1\u606f\uff1a\u5df2\u5f00\u901a\n\u4f4d\u7f6e\u4fe1\u606f\uff1a\u7533\u8bf7\u4e2d\uff08\u5f85\u5ba1\u6838\uff09")
        request = next(call for call in self.backend.calls if call[1].endswith("/wkb/Publish/Detail"))
        self.assertEqual(request[2]["data"], {"appid": "wx-offline-fixture", "storeToken": "store-offline-fixture"})
        with self.assertRaises(MiniAppReadError):
            self.reader.release_detail("wx-other-app", "store-offline-fixture")

    def test_no_edit_renderer_never_extracts_a_secret(self):
        self.backend.editable = False
        snapshot = self.load()
        self.assertFalse(snapshot.editable)
        self.assertEqual(snapshot.payments[0].app_secret, "")

    def test_empty_payments_and_releases_are_real_empty_lists(self):
        self.backend.rows = []
        snapshot = self.load()
        self.assertEqual(snapshot.payments, [])
        self.assertEqual(snapshot.releases, [])

    def test_release_row_uses_official_user_id_as_detail_route_token(self):
        row = release_row({"miniAppId": "wx-offline-fixture", "userId": 6172145})
        self.assertEqual(row["store_token"], "6172145")

    def test_unrecognized_release_action_is_left_blank(self):
        self.backend.publish = False
        self.assertEqual(self.load().release_endpoint, "")

    def test_all_config_rows_are_returned_without_first_page_truncation(self):
        self.backend.rows *= 530
        snapshot = self.load()
        self.assertEqual(len(snapshot.payments), 530)
        self.assertEqual(len(snapshot.releases), 530)
        self.assertEqual(sum(url.endswith("/GetConfigs") for _, url, _ in self.backend.calls), 1)

    def test_public_frontend_contract_cached_without_caching_private_rows(self):
        first = self.load()
        assets = sum(url.startswith(ASSET) for _, url, _ in self.backend.calls)
        self.backend.rows = []
        second = self.load()
        self.assertEqual(sum(url.startswith(ASSET) for _, url, _ in self.backend.calls), assets)
        self.assertEqual(len(first.payments), 1)
        self.assertEqual(second.payments, [])

    def test_malformed_config_response_is_not_reported_as_empty(self):
        for value in (None, {}, [None], "error"):
            with self.subTest(value=value):
                self.backend.result = Response({"successed": True, "result": value})
                with self.assertRaises(MiniAppReadError):
                    self.load()

    def test_backend_errors_never_echo_server_private_text(self):
        self.backend.result = Response({"successed": False, "message": SECRET})
        with self.assertRaises(MiniAppReadError) as caught:
            self.load()
        self.assertNotIn(SECRET, str(caught.exception))

    def test_non_json_login_response_fails_without_retries(self):
        self.backend.result = Response(text="login page")
        with self.assertRaises(MiniAppReadError):
            self.load()
        self.assertEqual(sum(url.endswith("/GetConfigs") for _, url, _ in self.backend.calls), 1)

    def test_untrusted_dynamic_domains_rejected_before_sso(self):
        for domain in ("evil.example", "fixture-82.pospal.cn.evil.example", "../evil", "", "user@host"):
            if not domain:
                continue  # The page's observed hf_domain is a valid fallback.
            with self.subTest(domain=domain):
                self.backend.domain = domain
                with self.assertRaises(MiniAppReadError):
                    self.load()
        self.assertFalse(any("/wkb/account/sso/" in url for _, url, _ in self.backend.calls))

    def test_sso_redirect_cannot_leave_account_host(self):
        self.backend.redirect = "https://evil.example/steal"
        with self.assertRaises(MiniAppReadError):
            self.load()
        self.assertFalse(any("evil.example" in url for _, url, _ in self.backend.calls))

    def test_asset_errors_do_not_fall_back_to_unverified_secrets(self):
        self.backend.fail_asset = True
        with self.assertRaises(MiniAppReadError):
            self.load()
        self.assertFalse(any(url.endswith("/GetConfigs") for _, url, _ in self.backend.calls))

    def test_repr_of_snapshot_and_payment_never_contains_secret(self):
        snapshot = self.load()
        self.assertNotIn(SECRET, repr(snapshot))
        self.assertNotIn(SECRET, repr(snapshot.payments))

    def test_cancellation_propagates_without_later_requests(self):
        checks = []

        def cancelled():
            checks.append(1)
            if len(checks) == 3:
                raise main.OperationCancelled()

        self.reader.check_cancelled = cancelled
        with self.assertRaises(main.OperationCancelled):
            self.load()
        self.assertFalse(any(url.endswith("/GetConfigs") for _, url, _ in self.backend.calls))

    def test_client_sanitizes_transport_exception_with_private_url(self):
        client = main.PospalClient()
        self.addCleanup(client.abort)
        with patch.object(client, "_request", side_effect=RuntimeError(SECRET)):
            with self.assertRaises(main.PospalError) as caught:
                client.get_miniapp_configuration()
        self.assertNotIn(SECRET, str(caught.exception))


class MiniAppReleaseMappingTests(unittest.TestCase):
    def row(self, state=0, uploaded="2026-12-02 10:00:00", submitted="2026-12-02 11:00:00", published="2026-12-02 12:00:00"):
        return {"miniAppId": "wx-offline-fixture", "appType": 1, "latestAuditStatus": {"status": state, "auditid": 10},
                "lastUpLoadRecord": {"createdDatetime": uploaded},
                "lastSubmitRecord": {"createdDatetime": submitted, "miniAppTemplateVersion": "1.2"},
                "lastPublishRecord": {"createdDatetime": published, "miniAppTemplateVersion": "1.1"},
                "openAuth": {"wxNickName": "离线测试小程序"}}

    def test_published_status_and_columns_match_frontend(self):
        row = release_row(self.row())
        self.assertEqual(row["status"], "发布成功")
        self.assertEqual(row["operations"], "配置 / 预览版本")
        self.assertEqual(row["submit_version"], "-")
        self.assertEqual(row["online_version"], "1.1")
        self.assertEqual(row["name"], "离线测试小程序")

    def test_approved_not_published_exposes_publish_action(self):
        row = release_row(self.row(published="2026-12-01 10:00:00"))
        self.assertEqual(row["status"], "审核通过")
        self.assertEqual(row["action"], "发布版本")
        self.assertEqual(row["submit_version"], "1.2")

    def test_new_upload_exposes_submit_not_publish_action(self):
        row = release_row(self.row(uploaded="2026-12-03 10:00:00", published="2026-12-01 10:00:00"))
        self.assertEqual(row["status"], "待提交 / 审核通过")
        self.assertEqual(row["action"], "提交审核")

    def test_audit_failure_tooltip_matches_observed_backend_fields(self):
        source = self.row(state=1)
        source["lastSubmitRecord"] = {"createdDatetime": "2026-12-21 13:52:27",
                                      "miniAppTemplateVersion": "1.0.874.9"}
        source["latestAuditStatus"].update({"auditid": 13,
                                               "reason": "\u62d2\u7edd\u539f\u56e0\uff1a\u4fe1\u606f\u4e0d\u7b26<br>(1)\u8bf7\u68c0\u67e5\u5c0f\u7a0b\u5e8f\u7c7b\u76ee"})
        row = release_row(source)
        self.assertEqual(row["status"], "\u5ba1\u6838\u5931\u8d25")
        self.assertEqual(row["audit_tooltip"],
                         "\u63d0\u4ea4\u7248\u672c\uff1a1.0.874.9\n\u63d0\u5ba1\u65f6\u95f4\uff1a2026-12-21 13:52:27\n"
                         "\u5ba1\u6838ID\uff1a13\n\u5ba1\u6838\u72b6\u6001\uff1a\u5ba1\u6838\u5931\u8d25\n"
                         "\u62d2\u7edd\u539f\u56e0\uff1a\u62d2\u7edd\u539f\u56e0\uff1a\u4fe1\u606f\u4e0d\u7b26<br>(1)\u8bf7\u68c0\u67e5\u5c0f\u7a0b\u5e8f\u7c7b\u76ee")
    def test_audit_in_progress_tooltip_uses_metadata_and_withdrawal_guidance(self):
        in_progress = release_row(self.row(state=2))
        self.assertIn("\u5ba1\u6838\u72b6\u6001\uff1a\u5ba1\u6838\u4e2d", in_progress["audit_tooltip"])
        self.assertIn("\u64a4\u56de\u5ba1\u6838\u8bf4\u660e\uff1a", in_progress["audit_tooltip"])
        self.assertIn("\u4e0d\u8d85\u8fc75\u6b21", in_progress["audit_tooltip"])
        self.assertIn("\u4e0d\u8d85\u8fc710\u6b21", in_progress["audit_tooltip"])
        self.assertNotIn("\u62d2\u7edd\u539f\u56e0", in_progress["audit_tooltip"])

    def test_new_upload_with_in_progress_secondary_status_retains_audit_tooltip(self):
        row = release_row(self.row(state=2, uploaded="2026-12-03 10:00:00",
                                   published="2026-12-01 10:00:00"))
        self.assertEqual(row["status"], "待提交 / 审核中")
        self.assertIn("审核状态：审核中", row["audit_tooltip"])
        self.assertEqual(row["action"], "提交审核")

    def test_no_tooltip_for_other_states_or_unauthorized_response(self):
        for state in (0, 3, 4, 999):
            with self.subTest(state=state):
                self.assertEqual(release_row(self.row(state=state))["audit_tooltip"], "")
        source = self.row(state=1)
        source["latestAuditStatus"]["reason"] = "未授权"
        self.assertEqual(release_row(source)["audit_tooltip"], "")
        self.assertEqual(release_row({})["audit_tooltip"], "")

    def test_other_audit_states_and_unauthorized(self):
        for code, expected in ((1, "审核失败"), (2, "审核中"), (3, "已撤回"), (4, "审核延后")):
            with self.subTest(code=code):
                self.assertEqual(release_row(self.row(state=code))["status"], expected)
        data = self.row(1)
        data["latestAuditStatus"]["reason"] = "未授权"
        self.assertEqual(release_row(data)["status"], "未授权")

    def test_missing_records_are_safe_and_unknown_status_is_not_invented(self):
        row = release_row({"openAuth": [], "appType": 0})
        self.assertEqual(row["status"], "-")
        self.assertEqual(row["name"], "-")
        self.assertEqual(row["app_type"], "0")
        row = release_row({"latestAuditStatus": {"status": 999}})
        self.assertEqual(row["status"], "999")


if __name__ == "__main__":
    unittest.main()
