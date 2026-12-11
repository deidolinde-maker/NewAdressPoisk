from __future__ import annotations

import pytest

from sender.flow import Addresska2Sender


class FakeRequest:
    method = "POST"
    url = "https://landing.test/submit/"
    headers = {"content-type": "application/x-www-form-urlencoded"}
    post_data = "phone=9999999999&address_id=758465"


class FakeJsonResponse:
    def __init__(self, request, body, status=200):
        self.request = request
        self.url = request.url
        self.status = status
        self.headers = {"content-type": "application/json"}
        self._body = body

    def json(self):
        return self._body

    def body(self):
        import json

        return json.dumps(self._body).encode("utf-8")


class FakePrefixedJsonResponse(FakeJsonResponse):
    def json(self):
        raise ValueError("debug prefix makes response non-JSON")

    def body(self):
        return b'int(1) -->{"contact_form_id":430,"status":"mail_sent"}'


class FakeField:
    def __init__(self):
        self.value = ""
        self.fill_calls = []
        self.press_calls = []

    @property
    def first(self):
        return self

    def nth(self, _index):
        return self

    def count(self):
        return 1

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def scroll_into_view_if_needed(self):
        pass

    def click(self, **_kwargs):
        pass

    def fill(self, value):
        self.fill_calls.append(value)
        self.value = value

    def press_sequentially(self, value, delay=0):
        self.value += value

    def press(self, value):
        self.press_calls.append(value)

    def input_value(self):
        return self.value


class FakeEmptyLocator:
    def count(self):
        return 0


class FakeCountryCodeMaskField(FakeField):
    """Simulate a mask that restores +7 and consumes the first typed digit."""

    def fill(self, value):
        super().fill(value)
        if value == "":
            self.value = "7"

    def press_sequentially(self, value, delay=0):
        if self.value == "7":
            self.value += value[:9]
        else:
            self.value += value


class FakeForm:
    def __init__(self, page, configured_submit_available=True):
        self.page = page
        self.phone = FakeField()
        self.submit_button = FakeButton(page)
        self.configured_submit_available = configured_submit_available

    def locator(self, selector):
        if "phone" in selector or "tel" in selector or "name='Phone'" in selector:
            return self.phone
        if selector == ".missing-submit" and not self.configured_submit_available:
            return FakeEmptyLocator()
        return self.submit_button


class FakeButton(FakeField):
    def __init__(self, page):
        super().__init__()
        self.page = page
        self.clicks = 0

    def click(self):
        self.clicks += 1
        request = FakeRequest()
        for callback in self.page.listeners.get("request", []):
            callback(request)
        if self.page.accept_submission:
            self.page.url = "https://landing.test/thanks"


class FakePage:
    def __init__(self, accept_submission=True):
        self.url = "https://landing.test/"
        self.accept_submission = accept_submission
        self.listeners = {}

    def on(self, event, callback):
        self.listeners.setdefault(event, []).append(callback)

    def remove_listener(self, event, callback):
        self.listeners[event].remove(callback)

    def wait_for_timeout(self, milliseconds):
        pass


def build_sender(accept_submission=True, timeout_ms=50, *, configured_submit_available=True):
    page = FakePage(accept_submission)
    form = FakeForm(page, configured_submit_available)
    address_form = type("AddressForm", (), {"active_form": form})()
    config = {
        "phone": "9999999999",
        "phone_selector": ".phone",
        "submit_selector": ".submit",
        "success_url_markers": ["/thanks"],
        "success_cf7_status": "mail_sent",
        "submit_timeout_ms": timeout_ms,
    }
    sender = Addresska2Sender(page, address_form, config)
    sender.start_recording()
    return sender, page, form


def test_submit_captures_payload_and_confirms_success_url():
    sender, _page, form = build_sender()

    result = sender.submit()

    assert result["phone"] == "9999999999"
    assert result["success_reason"] == "success_url:https://landing.test/thanks"
    assert result["submit_requests"][0]["body"] == FakeRequest.post_data
    assert form.phone.fill_calls == [""]
    assert form.submit_button.clicks == 1


def test_submit_uses_form_scoped_submit_type_fallback():
    page = FakePage()
    form = FakeForm(page, configured_submit_available=False)
    address_form = type("AddressForm", (), {"active_form": form})()
    config = {
        "phone": "9999999999",
        "phone_selector": ".phone",
        "submit_selector": ".missing-submit",
        "success_url_markers": ["/thanks"],
        "success_cf7_status": "mail_sent",
        "submit_timeout_ms": 50,
    }
    sender = Addresska2Sender(page, address_form, config)
    sender.start_recording()

    result = sender.submit()

    assert result["success_reason"] == "success_url:https://landing.test/thanks"
    assert form.submit_button.clicks == 1


def test_phone_entry_completes_only_missing_digit_after_country_code_mask():
    page = FakePage()
    form = FakeForm(page)
    form.phone = FakeCountryCodeMaskField()
    address_form = type("AddressForm", (), {"active_form": form})()
    config = {
        "phone": "9999999999",
        "phone_selector": ".phone",
        "submit_selector": ".submit",
        "success_url_markers": ["/thanks"],
        "success_cf7_status": "mail_sent",
        "submit_timeout_ms": 50,
    }
    sender = Addresska2Sender(page, address_form, config)

    sender._fill_phone()

    assert form.phone.input_value() == "79999999999"
    assert form.phone.press_calls == ["End"]
    assert form.submit_button.clicks == 0


def test_alternate_same_site_post_mail_sent_response_confirms_submission():
    sender, _page, _form = build_sender()
    request = FakeRequest()
    sender._on_request(request)
    sender._on_response(FakeJsonResponse(request, {"status": "mail_sent"}))

    assert sender._success_reason() == "cf7_status:mail_sent"
    assert sender.requests[0]["response_status"] == 200


def test_wordpress_ajax_debug_prefix_before_mail_sent_json_is_parsed():
    sender, _page, _form = build_sender()
    request = FakeRequest()
    sender._on_request(request)
    sender._on_response(FakePrefixedJsonResponse(request, {}, status=200))

    assert sender._success_reason() == "cf7_status:mail_sent"
    assert sender.feedback[0]["body"] == {"status": "mail_sent"}


def test_unconfirmed_submit_fails_without_retrying():
    sender, _page, form = build_sender(accept_submission=False, timeout_ms=5)

    with pytest.raises(AssertionError, match="Submission was not confirmed"):
        sender.submit()

    assert form.submit_button.clicks == 1
