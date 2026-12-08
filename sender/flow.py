from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


class Addresska2Sender:
    """Fill the active checkaddress form and confirm that its lead was accepted."""

    def __init__(self, page, address_form, config: dict[str, Any]) -> None:
        self.page = page
        self.address_form = address_form
        self.config = config
        self.requests: list[dict[str, Any]] = []
        self.feedback: list[dict[str, Any]] = []
        self._feedback_responses: list[tuple[dict[str, Any], Any]] = []

    def start_recording(self) -> None:
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)

    def stop_recording(self) -> None:
        self.page.remove_listener("request", self._on_request)
        self.page.remove_listener("response", self._on_response)

    def _on_request(self, request) -> None:
        if request.method != "POST" or not self._is_current_site_request(request.url):
            return
        body = request.post_data
        if body is None:
            try:
                buffer = request.post_data_buffer
                body = buffer.decode("utf-8", errors="replace") if buffer else None
            except Exception:
                body = None
        parsed = {
            "method": request.method,
            "url": request.url,
            "content_type": request.headers.get("content-type", ""),
            "body": body,
        }
        self.requests.append(parsed)

    def _is_current_site_request(self, request_url: str) -> bool:
        current_host = (urlsplit(self.page.url or "").hostname or "").lower().removeprefix("www.")
        request_host = (urlsplit(request_url).hostname or "").lower().removeprefix("www.")
        return bool(current_host and request_host == current_host)

    def _on_response(self, response) -> None:
        url = response.url.lower()
        if "/wp-json/contact-form-7/" not in url or "/feedback" not in url:
            return
        record: dict[str, Any] = {"url": response.url, "status_code": response.status}
        self.feedback.append(record)
        self._feedback_responses.append((record, response))

    def _refresh_feedback_bodies(self) -> None:
        for record, response in self._feedback_responses:
            if "body" in record:
                continue
            try:
                raw = response.body()
                text = raw.decode("utf-8", errors="replace")
                try:
                    record["body"] = json.loads(text)
                except (json.JSONDecodeError, TypeError):
                    record["body"] = text
            except Exception:
                record["body"] = None

    @staticmethod
    def _digits(value: str) -> str:
        return "".join(character for character in value if character.isdigit())

    @classmethod
    def _mts_subscriber_digits(cls, value: str) -> str:
        digits = cls._digits(value)
        # MTS keeps +7 in the masked value; compare the subscriber part only.
        if digits.startswith("7"):
            return digits[1:]
        return digits

    def _active_form(self):
        if self.address_form.active_form is not None:
            return self.address_form.active_form
        raise AssertionError("Could not locate the active address form after street and house selection")

    def _fill_phone(self) -> None:
        self._confirm_expected_region()
        form = self._active_form()
        phone = form.locator(self.config["phone_selector"]).first
        if phone.count() == 0 or not phone.is_visible():
            raise AssertionError(f"Phone field is not visible: {self.config['phone_selector']}")
        expected_digits = self._digits(self.config["phone"])
        if len(expected_digits) != 10 or not expected_digits.startswith("9"):
            raise AssertionError("Configured test phone must contain exactly 10 digits and start with 9")

        phone.scroll_into_view_if_needed()
        site = str(getattr(getattr(self.address_form, "case", None), "site", "")).lower()
        if "mts" in site:
            phone.click(force=True)
            phone.press_sequentially(expected_digits, delay=100)
            actual_value = phone.input_value()
            actual_digits = self._digits(actual_value)
            subscriber_digits = self._mts_subscriber_digits(actual_value)

            # Some MTS masks retain +7 and accept only nine subscriber digits on
            # the first pass. Complete only that known partial-mask result.
            if (
                actual_digits.startswith("7")
                and 0 < len(subscriber_digits) < len(expected_digits)
                and set(subscriber_digits) == {expected_digits[0]}
            ):
                missing_digits = expected_digits[len(subscriber_digits):]
                phone.press("End")
                phone.press_sequentially(missing_digits, delay=100)
                actual_value = phone.input_value()
                actual_digits = self._digits(actual_value)
                subscriber_digits = self._mts_subscriber_digits(actual_value)

            if subscriber_digits != expected_digits:
                raise AssertionError(
                    "MTS phone input mismatch: expected 10 subscriber digits starting with 9; "
                    f"actual subscriber digit count {len(subscriber_digits)}, "
                    f"actual value digit count {len(actual_digits)}, prefix {actual_digits[:3]}"
                )
            print("[sender] MTS test phone entered (10 subscriber digits; +7 country code handled by mask)")
            return

        # Preserve the original input behavior for non-MTS masks. Their fields
        # may include a country prefix that should remain part of the value.
        phone.click(force=True)
        phone.press_sequentially(self.config["phone"], delay=50)
        actual_digits = self._digits(phone.input_value())
        if not actual_digits.endswith(expected_digits):
            raise AssertionError(
                "Phone input mismatch: expected last digits "
                f"{expected_digits[-4:]}, actual length {len(actual_digits)}, "
                f"actual prefix {actual_digits[:3]}, actual last 10 {actual_digits[-10:]}"
            )
        print(f"[sender] Test phone entered ({len(actual_digits)} digits)")

    def _confirm_expected_region(self) -> None:
        selectors = self.config.get("region_confirm_selectors", [])
        if not selectors:
            return
        page_locator = getattr(self.page, "locator", None)
        if page_locator is None:
            return
        for selector in selectors:
            buttons = page_locator(selector)
            for index in range(buttons.count()):
                button = buttons.nth(index)
                try:
                    if not button.is_visible():
                        continue
                    label = " ".join((button.inner_text() or "").split()).lower()
                    if label not in {"да", "yes"}:
                        continue
                    button.click()
                    self.page.wait_for_timeout(200)
                    print("[sender] Confirmed the visible Moscow region prompt")
                    return
                except Exception:
                    continue

    def _success_reason(self) -> str | None:
        self._refresh_feedback_bodies()
        current_url = (self.page.url or "").lower()
        if any(marker in current_url for marker in self.config["success_url_markers"]):
            return f"success_url:{self.page.url}"
        for feedback in reversed(self.feedback):
            body = feedback.get("body")
            status = body.get("status") if isinstance(body, dict) else None
            if not status and isinstance(body, dict) and isinstance(body.get("data"), dict):
                status = body["data"].get("status")
            if status == self.config["success_cf7_status"]:
                return f"cf7_status:{status}"
        return None

    def submit(self) -> dict[str, Any]:
        self._fill_phone()
        form = self._active_form()
        submit = form.locator(self.config["submit_selector"]).first
        if submit.count() == 0 or not submit.is_visible() or not submit.is_enabled():
            raise AssertionError(f"Submit button is not available: {self.config['submit_selector']}")

        before_requests = len(self.requests)
        submit.scroll_into_view_if_needed()
        print(f"[sender] Clicking submit on {self.page.url}")
        submit_started_at = datetime.now(timezone.utc).isoformat()
        submit.click()
        deadline = time.monotonic() + self.config["submit_timeout_ms"] / 1000
        success_reason = self._success_reason()
        while success_reason is None and time.monotonic() < deadline:
            self.page.wait_for_timeout(250)
            success_reason = self._success_reason()
        if success_reason is None:
            raise AssertionError(
                f"Submission was not confirmed within {self.config['submit_timeout_ms']} ms; "
                f"current_url={self.page.url!r}, feedback={self.feedback!r}"
            )
        print(f"[sender] Submission confirmed: {success_reason}")
        if len(self.requests) == before_requests and not self.feedback:
            raise AssertionError("No POST request or Contact Form 7 feedback was observed after submit")

        return {
            "phone": self.config["phone"],
            "submit_started_at": submit_started_at,
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
            "success_reason": success_reason,
            "final_url": self.page.url,
            "submit_requests": self.requests[before_requests:],
            "contact_form_feedback": self.feedback,
        }


def load_sender_config(path: Path, form_mode: str | None = None) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    required = {"phone", "phone_selector", "submit_selector", "success_url_markers", "success_cf7_status", "submit_timeout_ms"}
    missing = required - payload.keys()
    if missing:
        raise ValueError(f"sender.json missing required fields: {', '.join(sorted(missing))}")
    if form_mode:
        profiles = payload.get("form_profiles", {})
        profile = profiles.get(form_mode) if isinstance(profiles, dict) else None
        if not isinstance(profile, dict):
            raise ValueError(f"sender.json has no form profile for locator mode {form_mode!r}")
        payload.update(profile)
    return payload
