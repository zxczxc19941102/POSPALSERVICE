"""Read-only promotion endpoint and parsing regression tests."""
import json
import unittest
from unittest.mock import Mock

import requests

import main


def response(payload: object, status: int = 200) -> requests.Response:
    """Construct an isolated requests response without network access."""
    result = requests.Response()
    result.status_code = status
    result.headers["Content-Type"] = "application/json; charset=utf-8"
    result._content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return result


class PromotionParserTests(unittest.TestCase):
    """Verify list markup parsing keeps stable IDs and visible fields."""

    def test_parse_promotion_rows(self) -> None:
        content = (
            '<table><tbody><tr data="123"><td class="name">\u6d3b\u52a8</td>'
            '<td class="promotionTypeName">\u6ee1\u51cf</td>'
            '<td class="useRange">\u5b9e\u4f53\u5e97</td><td class="startDatetime">2026-01-01</td>'
            '<td class="endDatetime">2026-01-31</td>'
            '<td class="status"><span>\u672a\u8fc7\u671f</span></td></tr></tbody></table>'
        )
        rows = main.parse_promotion_rows(content)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rule_id"], "123")
        self.assertEqual(rows[0]["name"], "\u6d3b\u52a8")
        self.assertEqual(rows[0]["status"], "\u672a\u8fc7\u671f")

    def test_list_uses_summary_count_and_fetches_every_page(self) -> None:
        client = main.PospalClient()
        client.account_origin = "https://beta64.pospal.cn"
        client.INFO_URL = client.account_origin + "/Setting/Info"
        page = requests.Response()
        page.status_code = 200
        page._content = b'<input id="hf_storeId" value="42">'
        summary = response({"successed": True, "totalRecord": 101})
        page_one = response({"successed": True, "contentView": self._row(1)})
        page_two = response({"successed": True, "contentView": self._row(2)})
        client._request = Mock(side_effect=[page, summary, page_one, page_two])
        progress: list[dict] = []

        rows = client.get_promotions(progress.append)

        self.assertEqual([row["rule_id"] for row in rows], ["1", "2"])
        self.assertEqual([item["page"] for item in progress], [1, 2])
        calls = client._request.call_args_list
        self.assertEqual(calls[1].args[1], client.account_origin + "/Promotion/LoadPromotionSummary")
        self.assertEqual(calls[2].kwargs["data"]["pageIndex"], "1")
        self.assertEqual(calls[3].kwargs["data"]["pageIndex"], "2")
        client.session.close()

    def test_info_keeps_dynamic_area_and_full_backend_address(self) -> None:
        client = main.PospalClient()
        client.account_origin = "https://beta64.pospal.cn"
        client._request = Mock(side_effect=[self._html_response(
            '<div>\u7528\u6237\u540d\uff1a<b>demo</b></div><div>\u6ce8\u518c\u65f6\u95f4\uff1a<b>2026-01-01</b></div>'
            '<input id="storeIndustry" value="\u96f6\u552e\u884c\u4e1a">'
            '<input id="hf_storeAreaId" value="64">'
            '<input id="hf_store_industry_number" value="102">'
            '<div>\u8d26\u6237\u670d\u52a1<ul><li><h1>\u4e13\u4e1a\u7248</h1><span>\u6709\u6548\u671f\u81f3\uff1a2026-12-31</span></li></ul></div>'
        ), self._trial_page_response()])
        info = client.get_info()
        self.assertEqual(info["area_id"], "64")
        self.assertEqual(info["account_address"], "https://beta64.pospal.cn")
        client.session.close()

    def test_detail_uses_observed_read_endpoint_and_validates_id(self) -> None:
        client = main.PospalClient()
        client.account_origin = "https://beta74.pospal.cn"
        client._request = Mock(return_value=response({
            "successed": True, "promotionRule": {"name": "campaign"}, "productRules": {}
        }))
        result = client.get_promotion_detail("765")
        self.assertEqual(result["promotionRule"]["name"], "campaign")
        self.assertEqual(client._request.call_args.args[1],
                         client.account_origin + "/Promotion/FindPromotion")
        self.assertEqual(client._request.call_args.kwargs["data"], {"ruleId": "765"})
        with self.assertRaises(ValueError):
            client.get_promotion_detail("765/modify")
        client.session.close()

    @staticmethod
    def _html_response(html: str) -> requests.Response:
        result = requests.Response()
        result.status_code = 200
        result.headers["Content-Type"] = "text/html; charset=utf-8"
        result._content = html.encode("utf-8")
        return result

    @staticmethod
    def _trial_page_response() -> requests.Response:
        return PromotionParserTests._html_response(
            '<script src="/Scripts/website.system.professional.js"></script>'
            '<input id="hf_storeAccount" value="demo"><div id="btnUpgrade">\u514d\u8d39\u8bd5\u752830\u5929</div>')

    @staticmethod
    def _row(rule_id: int) -> str:
        return (f'<tr data="{rule_id}"><td class="name">Campaign {rule_id}</td>'
                '<td class="promotionTypeName">\u4fc3\u9500</td></tr>')


if __name__ == "__main__":
    unittest.main()
