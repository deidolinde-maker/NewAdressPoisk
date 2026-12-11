from __future__ import annotations

import json
import re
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
        request = response.request
        url = response.url.lower()
        if request.method == "POST" and self._is_current_site_request(response.url):
            matching_request = None
            for recorded_request in reversed(self.requests):
                if recorded_request["url"] == response.url and "response_status" not in recorded_request:
                    matching_request = recorded_request
                    recorded_request["response_status"] = response.status
                    recorded_request["response_content_type"] = response.headers.get("content-type", "")
                    break

            try:
                raw_response_body = response.body()
            except Exception:
                raw_response_body = b""
            if matching_request is not None:
                matching_request["response_body_length"] = len(raw_response_body)
                if raw_response_body and len(raw_response_body) <= 1_000:
                    preview = raw_response_body.decode("utf-8", errors="replace")
                    preview = re.sub(r"\d{7,}", "[number]", preview)
                    preview = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email]", preview)
                    preview = re.sub(r"<[^>]+>", " ", preview)
                    preview = " ".join(preview.split())
                    matching_request["response_body_preview"] = preview[:200]

            is_cf7_feedback = "/wp-json/contact-form-7/" in url and "/feedback" in url
            record: dict[str, Any] = {"url": response.url, "status_code": response.status}
            try:
                body = response.json()
            except Exception:
                try:
                    response_text = raw_response_body.decode("utf-8", errors="replace").strip()
                    # Some WordPress admin-ajax handlers prepend a PHP debug
                    # notice before the JSON object (`int(1) -->{...}`).
                    if "-->" in response_text:
                        response_text = response_text.rsplit("-->", 1)[1].strip()
                    body = json.loads(response_text)
                except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
                    body = None
            if isinstance(body, dict):
                if matching_request is not None:
                    matching_request["response_json_keys"] = sorted(str(key) for key in body.keys())[:20]
                    if isinstance(body.get("success"), bool):
                        matching_request["response_json_success"] = body["success"]
                status = body.get("status")
                if not status and isinstance(body.get("data"), dict):
                    status = body["data"].get("status")
                if isinstance(status, str):
                    record["body"] = {"status": status}
                    if matching_request is not None:
                        matching_request["response_json_status"] = status

            if is_cf7_feedback or record.get("body", {}).get("status") == self.config["success_cf7_status"]:
                self.feedback.append(record)
                if is_cf7_feedback and "body" not in record:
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

    @staticmethod
    def _first_visible(locator, *, enabled: bool = False):
        for index in range(locator.count()):
            candidate = locator.nth(index)
            try:
                if not candidate.is_visible():
                    continue
                if enabled and not candidate.is_enabled():
                    continue
                return candidate
            except Exception:
                continue
        return None

    def _fill_phone(self) -> None:
        self._confirm_expected_region()
        form = self._active_form()
        phone_selector = self.config["phone_selector"]
        phone = self._first_visible(form.locator(phone_selector))
        if phone is None:
            phone = self._first_visible(form.locator("input[type='tel'], input[name='Phone']"))
        if phone is None:
            raise AssertionError(
                f"Phone field is not visible in the active form: {phone_selector}; "
                "fallback=input[type='tel'], input[name='Phone']"
            )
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

        # Clear a mask's initial caret/prefix state before typing. Some classic
        # WordPress masks otherwise turn the first subscriber digit into a
        # second country-code digit (for example, 77... instead of +7 9...).
        phone.click(force=True)
        phone.fill("")
        phone.press_sequentially(self.config["phone"], delay=50)
        actual_digits = self._digits(phone.input_value())
        if (
            actual_digits.startswith("7")
            and len(actual_digits) - 1 < len(expected_digits)
            and actual_digits[1:] == expected_digits[: len(actual_digits) - 1]
        ):
            # Some non-MTS masks restore their +7 prefix after fill("") and
            # consume the first subscriber keystroke as part of that prefix.
            # Complete only when the entered digits are an exact prefix of the
            # configured test number, never by blindly appending a digit.
            missing_digits = expected_digits[len(actual_digits) - 1 :]
            phone.press("End")
            phone.press_sequentially(missing_digits, delay=50)
            actual_digits = self._digits(phone.input_value())
        accepted_number = (
            actual_digits == expected_digits
            or (actual_digits.startswith("7") and actual_digits[1:] == expected_digits)
        )
        if not accepted_number:
            raise AssertionError(
                "Phone input mismatch: expected 10 subscriber digits, optionally preceded by country code 7; "
                f"actual length {len(actual_digits)}, prefix {actual_digits[:3]}, last 10 {actual_digits[-10:]}"
            )
        print(f"[sender] Test phone entered ({len(actual_digits)} digits)")

    def _confirm_expected_region(self) -> None:
        selectors = self.config.get("region_confirm_selectors", [])
        page_locator = getattr(self.page, "locator", None)
        if page_locator is None:
            return
        # Beeline shows this overlay a short time after page load; the old
        # address tests wait for it before trying the address form.
        self.page.wait_for_timeout(600)
        for selector in selectors:
            buttons = page_locator(selector)
            for index in range(buttons.count()):
                button = buttons.nth(index)
                try:
                    if not button.is_visible():
                        continue
                    button.click(force=True)
                    self.page.wait_for_timeout(200)
                    print(f"[sender] Dismissed the visible region prompt via {selector}")
                    return
                except Exception:
                    continue

        # Some Beeline variants expose a close control instead of #yesButton.
        close_buttons = page_locator(
            ".popup-select-region__content-wrapper .popup__close"
        )
        for index in range(close_buttons.count()):
            close_button = close_buttons.nth(index)
            try:
                if not close_button.is_visible():
                    continue
                close_button.click(force=True)
                self.page.wait_for_timeout(400)
                print("[sender] Dismissed the visible region prompt via popup close control")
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

    def _submission_diagnostics(self) -> str:
        requests = []
        for request in self.requests:
            path = urlsplit(request["url"]).path or "/"
            status = request.get("response_status", "no response")
            body_summary = ""
            if "response_json_status" in request:
                body_summary += f", json_status={request['response_json_status']}"
            if "response_json_success" in request:
                body_summary += f", json_success={request['response_json_success']}"
            if "response_json_keys" in request:
                body_summary += f", json_keys={request['response_json_keys']}"
            if "response_body_preview" in request:
                body_summary += f", body={request['response_body_preview']!r}"
            elif "response_body_length" in request:
                body_summary += f", body_length={request['response_body_length']}"
            requests.append(f"{path} [{status}{body_summary}]")

        messages = []
        form = self._active_form()
        for selector in (
            ".wpcf7-response-output",
            ".wpcf7-not-valid-tip",
            "[role='alert']",
            ".error-message",
            ".form-error",
            ".form-success",
        ):
            locator = form.locator(selector)
            for index in range(locator.count()):
                item = locator.nth(index)
                try:
                    if not item.is_visible():
                        continue
                    text = " ".join((item.inner_text() or "").split())
                    if text and text not in messages:
                        messages.append(text[:180])
                except Exception:
                    continue
        return f"first_party_posts={requests or 'none'}, visible_feedback={messages or 'none'}"

    def submit(self) -> dict[str, Any]:
        self._fill_phone()
        form = self._active_form()
        submit_selector = self.config["submit_selector"]
        submit = self._first_visible(form.locator(submit_selector), enabled=True)
        if submit is None:
            # The active form is identified from the selected address inputs;
            # several WordPress skins use a valid submit control but a different
            # CSS class from the configured profile. Stay scoped to that form.
            submit = self._first_visible(
                form.locator("button[type='submit'], input[type='submit'], button:not([type])"),
                enabled=True,
            )
        if submit is None:
            raise AssertionError(
                f"Submit button is not available in the active form: {submit_selector}; "
                "fallback=button[type='submit'], input[type='submit'], button:not([type])"
            )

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
                f"current_url={self.page.url!r}, feedback={self.feedback!r}; "
                f"{self._submission_diagnostics()}"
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
