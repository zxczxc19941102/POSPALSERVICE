"""Opt-in read-only discovery of the official taste-group editor contract.

The probe authenticates through the normal client, then permits only GETs to
Product/Tastes and same-origin JavaScript resources. It never submits a form.
"""
from __future__ import annotations

from html.parser import HTMLParser
import os
import re
from typing import Any
from urllib.parse import urljoin, urlsplit


class _ScriptCollector(HTMLParser):
    """Collect same-page script references without exposing page contents."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.src: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        values = dict(attrs)
        source = values.get("src")
        if source:
            self.src.append(source)


def _route_contexts(scripts: dict[str, str]) -> list[dict[str, str]]:
    """Return bounded static-code context for taste-group save routes only."""
    targets = ("SaveProductAttributePackage", "UpdateProductAttributePackageByName",
               "LoadProductPackage", "DeleteProductAttributePackage")
    contexts: list[dict[str, str]] = []
    for path, source in scripts.items():
        for target in targets:
            start = 0
            while (index := source.find(target, start)) >= 0:
                left, right = max(0, index - 420), min(len(source), index + len(target) + 900)
                snippet = source[left:right]
                # The bundle is static, but remove credential-like assignments defensively.
                snippet = re.sub(
                    r"(?i)(password|token|cookie|secret|authorization)(\s*[:=]\s*)(['\"])[^'\"]*\3",
                    r"\1\2\3[REDACTED]\3", snippet)
                snippet = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", snippet)
                contexts.append({"script": path, "symbol": target, "snippet": snippet})
                start = index + len(target)
                if len(contexts) >= 12:
                    return contexts
    return contexts


def _create_contexts(scripts: dict[str, str]) -> list[dict[str, str]]:
    """Return bounded source around official create-form construction markers."""
    contexts: list[dict[str, str]] = []
    for path, source in scripts.items():
        if path.lower().rstrip("/").endswith("website.product.tastes.js") is False:
            continue
        markers = ("buildPackage: function", "buildItemUI: function", "checkItems: function",
                   "btnAdd", "btnSave", "formValidator", "resetUI: function")
        lengths = {"buildPackage: function": 8200, "buildItemUI: function": 5200,
                   "checkItems: function": 4200}
        for marker in markers:
            index = source.find(marker)
            if index < 0:
                continue
            left = max(0, index - 260)
            right = min(len(source), index + lengths.get(marker, 1800))
            snippet = source[left:right]
            snippet = re.sub(
                r"(?i)(password|token|cookie|secret|authorization)(\s*[:=]\s*)(['\"])[^'\"]*\3",
                r"\1\2\3[REDACTED]\3", snippet)
            snippet = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*", r"\1[REDACTED]", snippet)
            contexts.append({"script": path, "marker": marker, "snippet": snippet})
        break
    return contexts


def _extract_contract(page_html: str, scripts: dict[str, str]) -> dict[str, Any]:
    """Return UI labels, field identifiers, routes, and bounded save-code context."""
    # Do not inspect or emit table data rendered into the authenticated page.
    corpus = "\n".join(scripts.values())
    quoted_matches = re.findall(r"\"([^\"<>]{1,100})\"|'([^'<>]{1,100})'", corpus)
    quoted = [double or single for double, single in quoted_matches]
    terms = ("\u53e3\u5473", "\u5fc5\u9009", "\u591a\u9009", "\u5355\u9009",
             "\u6392\u5e8f", "\u6298\u6263", "\u4fdd\u5b58", "\u6279\u91cf\u5173\u8054", "\u56fe\u7247")
    labels = sorted({value for value in quoted if any(term in value for term in terms)})
    field_ids = sorted(set(re.findall(
        r"(?:name|id)[^A-Za-z0-9_:-]{0,8}([A-Za-z_][A-Za-z0-9_:-]{0,79})|"
        r"(?:#|\[name[^A-Za-z0-9_:-]{0,8})([A-Za-z_][A-Za-z0-9_:-]{0,79})",
        corpus,
    )))
    fields = sorted({part for match in field_ids for part in match if part})
    routes = sorted(set(re.findall(
        r"[\"'](/(?:Product|Account)/[A-Za-z0-9_./-]*(?:Load|Save|Add|Update|Delete|Remove|Create|Edit|Check)[A-Za-z0-9_./-]*)[\"']",
        corpus,
        re.IGNORECASE,
    )))
    return {"labels": labels, "field_ids": fields, "action_routes": routes,
            "script_paths": sorted(scripts), "route_contexts": _route_contexts(scripts),
            "create_contexts": _create_contexts(scripts)}


def inspect_live_taste_page() -> dict[str, Any]:
    """Read the current account's official page and same-origin JS resources."""
    username = os.environ.get("POSPAL_LIVE_USER", "")
    password = os.environ.get("POSPAL_LIVE_PASSWORD", "")
    if not username or not password:
        raise RuntimeError("Live read-only probe is opt-in")

    from main import PospalClient

    client = PospalClient()
    try:
        client.login(username, password)
        origin = client.account_origin.rstrip("/")
        allowed_paths: set[str] = {"/Product/Tastes"}
        original_request = client._request

        def read_only_request(method: str, url: str, **kwargs: Any) -> Any:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.netloc.lower() != urlsplit(origin).netloc.lower():
                raise RuntimeError("Probe blocked a cross-origin request")
            if method.upper() != "GET" or parsed.path not in allowed_paths:
                raise RuntimeError("Probe blocked a non-allowlisted request")
            return original_request(method, url, **kwargs)

        client._request = read_only_request
        page_url = origin + "/Product/Tastes"
        response = client._request("GET", page_url, headers={"Referer": origin + "/Dashboard/Catering"})
        if response.status_code != 200 or "/account/signin" in str(response.url).lower():
            raise RuntimeError("Taste management page is unavailable or login expired")
        html = response.content.decode("utf-8-sig", "replace")
        collector = _ScriptCollector()
        collector.feed(html)
        script_paths: list[str] = []
        for source in collector.src:
            absolute = urljoin(page_url, source)
            parsed = urlsplit(absolute)
            if parsed.scheme == "https" and parsed.netloc.lower() == urlsplit(origin).netloc.lower():
                if parsed.path.lower().endswith(".js") and parsed.path not in script_paths:
                    script_paths.append(parsed.path)
        scripts: dict[str, str] = {}
        # The cap bounds runtime and memory if the page has an unusually large bundle list.
        for path in script_paths[:48]:
            allowed_paths.add(path)
            script_response = client._request("GET", origin + path)
            if script_response.status_code == 200:
                content = script_response.content
                if len(content) <= 2_000_000:
                    scripts[path] = content.decode("utf-8-sig", "replace")
        contract = _extract_contract(html, scripts)
        contract["page_loaded"] = True
        contract["scripts_read"] = len(scripts)
        return contract
    finally:
        client.session.close()


if __name__ == "__main__":
    import json
    print(json.dumps(inspect_live_taste_page(), ensure_ascii=False, indent=2))
