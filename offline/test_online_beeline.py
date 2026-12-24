"""Local Chromium fixtures for the A/B gate and WordPress address transport."""
from unittest.mock import Mock

import pytest

from configuration import load_cases, load_form_config
from geography.helpers import _landing
from network import AddressSearchNetwork
from page import AddressSearchForm
import versioning


CASE = next(c for c in load_cases() if c.site == "online-beeline.ru")
NEXT = """<main><form><input aria-label="Улица"><input aria-label="Дом">
    <input type="tel"></form></main>"""
WP = """<form>
    <input class="checkaddress_address_street" name="AddresStreet">
    <input class="checkaddress_address_house" name="AddresHouse">
    <input class="checkaddress_address_phone" name="Phone" type="tel">
    <button class="checkaddress_address_button_send">Проверить</button>
    </form>"""


def serve(page, html, status=200):
    page.route("**/*", lambda route: route.fulfill(
        status=status, content_type="text/html; charset=utf-8", body=html))


@pytest.mark.parametrize("geo", [True, False])
def test_next_without_markers_then_wordpress(page, new_context, geo):
    serve(page, NEXT)
    contexts = []

    def fresh():
        ctx = new_context()
        # Page routes take precedence over geography's read-only context route.
        html = WP + f"<div hidden>{NEXT}</div>" + (
            "<script>localStorage.setItem('landing-yandex-events:v1','stale')</script>")
        ctx.on("page", lambda fresh_page: serve(fresh_page, html))
        contexts.append(ctx)
        return ctx

    if geo:
        evidence = {}
        selected, version = _landing(page, CASE, fresh, evidence)
        assert [v["version"] for v in evidence["versions"]] == ["Next", "WordPress"]
    else:
        selected, version = versioning.select_search_landing(page, CASE, fresh)
    assert selected.context is contexts[0] and len(contexts) == 1
    assert version["decision"] == "continue"
    assert version["detected_version"] == "WordPress"
    assert version["next_storage_marker_present"]
    assert version["locator_mode"] == "checkaddress"
    assert selected.url == CASE.url


def test_next_limit_exposes_real_skip(monkeypatch):
    probe = Mock(return_value=dict(decision="skip", detected_version="Next"))
    monkeypatch.setattr(versioning, "detect_next_version", probe)
    make = Mock()
    _, version = versioning.select_search_landing(Mock(), CASE, make)
    assert version["decision"] == "skip"
    assert probe.call_count == 8 and make.call_count == 7


def test_other_domains_keep_original_skip(monkeypatch):
    case = next(c for c in load_cases() if c.site == "beeline-internet.online")
    probe = Mock(return_value=dict(decision="skip", detected_version="Next"))
    monkeypatch.setattr(versioning, "detect_next_version", probe)
    make = Mock()
    versioning.select_search_landing(Mock(), case, make)
    make.assert_not_called()


@pytest.mark.parametrize("html,status,exc", [(WP + NEXT, 200, AssertionError), (WP, 502, ConnectionError)])
def test_ambiguous_or_failed_landing_is_not_a_skip(page, html, status, exc):
    serve(page, html, status)
    with pytest.raises(exc):
        versioning.detect_next_version(page, CASE)


@pytest.mark.parametrize("codes", [[404, 200], [404, 404, 404], [503]])
def test_only_retry_404_inside_address_lookup(page, codes):
    observed = []
    html = WP + """<script>
        document.querySelector('input').oninput = e => {
            if (e.target.value) fetch('/wp-admin/admin-ajax.php?action=cf7_proxy_streets&query=' +
                encodeURIComponent(e.target.value));
        };
    </script>"""

    def handle(route):
        req = route.request
        assert req.method == "GET"
        if req.resource_type == "document":
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        code = codes[len(observed)]
        observed.append(code)
        route.fulfill(status=code, json={"data": []})

    page.context.route("**/*", handle)
    page.goto(CASE.url)
    net = AddressSearchNetwork(page)
    net.start()
    try:
        form = AddressSearchForm(page, CASE, load_form_config("checkaddress"))
        control = form._input("street")
        if codes[-1] == 200:
            form._fill_query(control, "street", CASE.street_query)
            assert net.requests[-1].response_json() == {"data": []}
        else:
            with pytest.raises(ConnectionError, match=f"HTTP {codes[-1]}"):
                form._fill_query(control, "street", CASE.street_query)
        assert observed == codes == [r.status for r in net.requests]
        assert all(r.response_text is None for r in net.requests if r.status == 404)
        assert page.locator("input[type=tel]").input_value() == ""
    finally:
        net.stop()


@pytest.mark.parametrize("recover_wp,failures,expected", [(True, 1, 2), (True, 3, 4), (True, 5, 5), (False, 3, 3)])
def test_routed_wp_lookup(page, recover_wp, failures, expected, monkeypatch):
    html = WP + """<script>
        document.querySelector('input').oninput = e => {
            if (e.target.value) fetch('/wp-admin/admin-ajax.php?action=cf7_proxy_streets&query=' +
                encodeURIComponent(e.target.value));
        };
    </script>"""
    observed = []

    def route_request(route):
        req = route.request
        assert req.method == "GET"
        if req.resource_type == "document":
            return route.fulfill(content_type="text/html; charset=utf-8", body=html)
        observed.append("ab_assignment=wp" in (req.header_value("cookie") or ""))
        if len(observed) <= failures:
            return route.fulfill(status=404, content_type="text/html", headers={"x-powered-by": "Next.js"})
        route.fulfill(json={"data": []})

    page.context.route("**/*", route_request)
    page.goto(CASE.url)
    page.context.add_cookies([dict(name="ab_assignment", value="wp", url=CASE.url)])
    form = AddressSearchForm(page, CASE, load_form_config("checkaddress"), recover_wp=recover_wp)
    page.context.clear_cookies(name="ab_assignment")
    page.context.add_cookies([dict(name="unrelated", value="current", url=CASE.url)])
    monkeypatch.setattr(page, "wait_for_timeout", lambda _: None)
    control = form._input("street")
    if failures == expected:
        with pytest.raises(ConnectionError, match="HTTP 404"):
            form._fill_query(control, "street", CASE.street_query)
    else:
        form._fill_query(control, "street", CASE.street_query)
    assert observed == [False] + [recover_wp] * (expected - 1)
    assert any(c["name"] == "unrelated" and c["value"] == "current" for c in page.context.cookies())
