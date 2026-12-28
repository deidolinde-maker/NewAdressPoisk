"""Address lookup failures and timeout boundaries without external traffic."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import page as forms
from search_diagnostics import SearchDiagnostics


SITE = "internet-mts-home.online"
URL = f"https://{SITE}/wp-admin/admin-ajax.php?action=cf7_proxy_streets&query=test"


@pytest.mark.parametrize("site, field, seconds", [
    (SITE, "street_list", 30),
    (SITE, "house_list", 15),
    ("other.example", "street_list", 15),
])
def test_suggestion_deadline(monkeypatch, site, field, seconds):
    form = forms.AddressSearchForm(Mock(), SimpleNamespace(site=site), {})
    form._suggestion_rows = Mock(return_value=[])
    clock = Mock()
    clock.monotonic.side_effect = [0, seconds - 0.01, seconds]
    monkeypatch.setattr(forms, "time", clock)
    with pytest.raises(AssertionError, match=f"within {seconds * 1000} ms"):
        form._wait_for_suggestion_list(field)
    form._suggestion_rows.assert_called_once_with(field)


@pytest.mark.parametrize("outcome, state", [
    ("connectionreset", "requestfailed"),
    (503, "http_error"),
    (200, "completed"),
])
def test_browser_lookup(page, outcome, state):
    def handle(route):
        if route.request.resource_type == "document":
            return route.fulfill(content_type="text/html", body="<main></main>")
        if outcome == "connectionreset":
            return route.abort(outcome)
        route.fulfill(status=outcome, json={"data": []})

    page.route("**/*", handle)
    page.goto(f"https://{SITE}/")
    network = SearchDiagnostics(page)
    network.start()
    try:
        page.evaluate("url => fetch(url).then(r => r.text()).catch(() => null)", URL)
        page.evaluate("() => fetch('/unrelated').catch(() => null)")
    finally:
        network.stop()
    event, = network.events()
    assert event["state"] == state and event["elapsed_ms"] >= 0
    assert state in network.summary()
    if outcome == "connectionreset":
        assert "ERR_CONNECTION_RESET" in network.summary()
        assert event["status"] is None and event["headers_ms"] is None
    else:
        assert event["status"] == outcome and event["failure"] is None
        assert 0 <= event["headers_ms"] <= event["elapsed_ms"]
        assert network.requests[0].response_json() == {"data": []}
    page.evaluate("url => fetch(url).catch(() => null)", URL)
    assert len(network.events()) == 1


def test_identical_urls_keep_independent_outcomes():
    network = SearchDiagnostics(Mock())
    first, second = Mock(url=URL, method="GET"), Mock(url=URL, method="GET")
    network._on_request(first)
    network._on_request(second)
    assert all(e["state"] == "pending" for e in network.events())
    response = Mock(request=second, status=200)
    network._on_response(response)
    assert [e["state"] for e in network.events()] == ["pending", "receiving_body"]
    first.failure = "net::ERR_TIMED_OUT"
    network._on_failed(first)
    second.response.return_value = response
    response.text.return_value = "[]"
    network._on_finished(second)
    assert [e["state"] for e in network.events()] == ["requestfailed", "completed"]
    assert network.requests[1].response_json() == []
    assert "HTTP 200" in network.summary() and "TIMED_OUT" not in network.summary()
