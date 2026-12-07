from __future__ import annotations

import pytest

from sender.flow import Addresska2Sender


class FakeRequest:
    method = "POST"
    url = "https://landing.test/submit/"
    headers = {"content-type": "application/x-www-form-urlencoded"}
    post_data = "phone=9999999999&address_id=758465"


class FakeField:
    def __init__(self):
        self.value = ""

    @property
    def first(self):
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
        self.value = value

    def press_sequentially(self, value, delay=0):
        self.value += value

    def input_value(self):
        return self.value


class FakeForm:
    def __init__(self, page):
        self.page = page
        self.phone = FakeField()
        self.submit_button = FakeButton(page)

    def locator(self, selector):
        return self.phone if "phone" in selector else self.submit_button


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


def build_sender(accept_submission=True, timeout_ms=50):
    page = FakePage(accept_submission)
    form = FakeForm(page)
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
    assert form.submit_button.clicks == 1


def test_unconfirmed_submit_fails_without_retrying():
    sender, _page, form = build_sender(accept_submission=False, timeout_ms=5)

    with pytest.raises(AssertionError, match="Submission was not confirmed"):
        sender.submit()

    assert form.submit_button.clicks == 1
