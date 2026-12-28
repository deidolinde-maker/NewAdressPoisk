from __future__ import annotations

import time
from urllib.parse import parse_qs, urlsplit

if __package__:
    from . import wp_routing
    from .versioning import ONLINE_BEELINE_HOST
    from .models import AddressSearchCase, normalize_house, normalize_text, street_matches
else:
    import wp_routing
    from versioning import ONLINE_BEELINE_HOST
    from models import AddressSearchCase, normalize_house, normalize_text, street_matches


DEFAULT_SUGGESTION_TIMEOUT_MS = 15_000
BEELINE_HOUSE_SUGGESTION_TIMEOUT_MS = 30_000
SLOW_STREET_SUGGESTION_TIMEOUT_MS = 30_000
SLOW_STREET_SUGGESTION_SITES = {"beeline-internet.online", "mts-home-gpon.ru", "internet-mts-home.online"}
REGION_PROMPT_SITES = {"beeline-ru.pro", "beelline-internet.ru"}
REGION_PROMPTS = {
    "": "вы находитесь в москве?",
    "/moskva": "вы находитесь в москве?",
    "/sankt-peterburg": "вы находитесь в санкт-петербурге?",
}


class AddressSearchForm:
    """Independent UI flow using only standalone form-selector configuration."""

    def __init__(self, page, case: AddressSearchCase, form_config: dict, *, recover_wp=False) -> None:
        self.page = page
        self.case = case
        self.form_config = form_config
        # Opt in after the version gate in search and geography only.
        self._wp_routing = (wp_routing.snapshot(page)
                            if recover_wp and case.site == ONLINE_BEELINE_HOST else None)
        self.active_form = None
        self.active_input = None
        self.manages_region_prompt = False

    @staticmethod
    def _first_visible(locator):
        for index in range(locator.count()):
            candidate = locator.nth(index)
            try:
                if candidate.is_visible():
                    return candidate
            except Exception:
                continue
        return None

    @staticmethod
    def _first_visible_editable(locator):
        for index in range(locator.count()):
            candidate = locator.nth(index)
            try:
                if not candidate.is_visible():
                    continue
                editable = candidate.evaluate(
                    """el => {
                        const tag = el.tagName.toLowerCase();
                        return ['input', 'textarea', 'select'].includes(tag) || el.isContentEditable;
                    }"""
                )
                if editable:
                    return candidate
            except Exception:
                continue
        return None

    def _wait_for_editable(self, locator, timeout_ms: int = 10000) -> None:
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            if self._first_visible_editable(locator) is not None:
                return
            self.page.wait_for_timeout(100)
        raise AssertionError("Address form opened, but no visible editable street input appeared")

    def _dismiss_region_prompt(self, dialog) -> None:
        # Use the source landing, not the locality of the adjacent address.
        source = urlsplit(self.case.url)
        current = urlsplit(self.page.url)
        if (current.hostname or "").removeprefix("www.") != self.case.site:
            raise AssertionError("Unexpected host for region confirmation")
        button = dialog.locator("#yesButton:visible")
        button.wait_for(state="visible", timeout=5000)
        classes = (button.get_attribute("class") or "").split()
        label = normalize_text(button.inner_text())
        if "popup__close" not in classes or label == "да":
            question = REGION_PROMPTS.get(source.path.rstrip("/"))
            if (not question or question not in normalize_text(dialog.inner_text())
                    or label != "да"):
                raise AssertionError(f"Unexpected region prompt for {self.case.url}")
        button.click(timeout=5000)
        dialog.wait_for(state="hidden", timeout=5000)

    def open(self) -> None:
        current = urlsplit(self.page.url)
        target = urlsplit(self.case.url)
        current_host = (current.hostname or "").lower().removeprefix("www.")
        target_host = (target.hostname or "").lower().removeprefix("www.")
        same_landing = (
            current_host == target_host
            and current.path.rstrip("/") == target.path.rstrip("/")
        )
        if not same_landing:
            self.page.goto(self.case.url, wait_until="domcontentloaded")
        if self.case.site in REGION_PROMPT_SITES and not self.manages_region_prompt:
            dialog = self.page.locator("#popup-select-region:visible")
            if dialog.is_visible():
                self._dismiss_region_prompt(dialog)
            # The overlay may also arrive after the street suggestions render.
            self.page.add_locator_handler(dialog, self._dismiss_region_prompt)
            self.manages_region_prompt = True
        region_accept_selector = self.form_config.get("region_accept")
        if region_accept_selector:
            region_accept = self._first_visible(self.page.locator(region_accept_selector))
            if region_accept is not None:
                region_accept.click()
        street_locator = self.page.locator(self.form_config["street"])
        street = self._first_visible_editable(street_locator)
        if street is not None:
            return
        trigger_selector = self.form_config.get("open")
        if not trigger_selector:
            raise AssertionError(f"No visible address form and no opener configured for {self.case.form}")
        trigger = self._first_visible(self.page.locator(trigger_selector))
        if trigger is None:
            raise AssertionError(f"Address form opener is not visible: {trigger_selector}")
        trigger.click()
        self._wait_for_editable(street_locator)
        self._assert_form_container()

    def _assert_form_container(self) -> None:
        container_selector = self.form_config.get("container")
        if not container_selector:
            return
        container = self._first_visible(self.page.locator(container_selector))
        if container is None:
            raise AssertionError(f"Configured {self.case.form} form container is not visible: {container_selector}")

    def _input(self, field: str):
        selector = self.form_config[field]
        container_selector = self.form_config.get("container")
        container = self._first_visible(self.page.locator(container_selector)) if container_selector else None
        element = self._first_visible_editable(container.locator(selector)) if container is not None else None
        if element is None:
            element = self._first_visible_editable(self.page.locator(selector))
        if element is None:
            raise AssertionError(f"Visible editable {field} input not found for {self.case.form}: {selector}")
        form = element.locator("xpath=ancestor::form[1]")
        if form.count():
            self.active_form = form
        elif container is not None:
            self.active_form = container
        self.active_input = element
        return element

    def _within_active_form(self, selector: str):
        if self.active_form is not None:
            scoped = self.active_form.locator(selector)
            if scoped.count():
                return scoped
        return self.page.locator(selector)

    def _suggestion_roots(self, list_name: str):
        selector = self.form_config["suggestions"][list_name]
        roots = []
        if self.active_input is not None:
            for attribute in ("aria-controls", "aria-owns"):
                try:
                    controlled_ids = (self.active_input.get_attribute(attribute) or "").split()
                except Exception:
                    controlled_ids = []
                for controlled_id in controlled_ids:
                    escaped_id = controlled_id.replace("\\", "\\\\").replace('"', '\\"')
                    roots.append(self.page.locator(f'[id="{escaped_id}"]'))
        if self.active_form is not None:
            roots.append(self.active_form.locator(selector))
        roots.append(self.page.locator(selector))
        return roots

    def _wait_for_suggestion_list(self, list_name: str, timeout_ms: int | None = None) -> None:
        if timeout_ms is None:
            timeout_ms = (
                BEELINE_HOUSE_SUGGESTION_TIMEOUT_MS
                if self.case.site == "beeline-internet.online" and list_name == "house_list"
                else SLOW_STREET_SUGGESTION_TIMEOUT_MS
                if self.case.site in SLOW_STREET_SUGGESTION_SITES and list_name == "street_list"
                else DEFAULT_SUGGESTION_TIMEOUT_MS
            )
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            if self._suggestion_rows(list_name):
                return
            self.page.wait_for_timeout(100)
        raise AssertionError(f"No visible {list_name} suggestions appeared within {timeout_ms} ms")

    def get_frontend_house_id(self) -> str | None:
        """Read the selected house value for the later verifier stage.

        The search stage records this value only; it never compares it with a fixture ID.
        """
        house_input = self._input("house")
        value = house_input.evaluate(
            """el => {
                const form = el.closest('form') || el.closest("[data-form-placement='home-primary']");
                if (!form) return null;
                for (const selector of [
                    "input[name='house_id']",
                    "input[name='address_id']",
                    "input[name='IHouse']",
                    "input#house",
                ]) {
                    const selectedHouse = form.querySelector(selector);
                    if (selectedHouse?.value) return selectedHouse.value;
                }
                return null;
            }"""
        )
        return str(value) if value else None

    def get_frontend_street_id(self) -> str | None:
        """Read the selected street value without using it as a search assertion."""
        house_input = self._input("house")
        value = house_input.evaluate(
            """el => {
                const form = el.closest('form') || el.closest("[data-form-placement='home-primary']");
                if (!form) return null;
                for (const selector of [
                    "input[name='IStreet']",
                    "input[name='street_id']",
                    "input#id_street",
                ]) {
                    const selectedStreet = form.querySelector(selector);
                    if (selectedStreet?.value) return selectedStreet.value;
                }
                return null;
            }"""
        )
        return str(value) if value else None

    def _suggestion_rows(self, list_name: str):
        suggestions = self.form_config["suggestions"]
        specific_item_selectors = suggestions.get(f"{list_name}_items")
        item_selectors = list(specific_item_selectors or suggestions["items"])
        if self.case.site == "beeline-internet.online" and list_name == "house_list":
            # Beeline renders house options as direct children of #house-list;
            # those rows have no role/class selector in the current theme.
            item_selectors.append(":scope > *")
        for roots in self._suggestion_roots(list_name):
            for root_index in range(roots.count()):
                root = roots.nth(root_index)
                try:
                    if not root.is_visible():
                        continue
                except Exception:
                    continue
                for selector in item_selectors:
                    rows = root.locator(selector)
                    visible = [rows.nth(i) for i in range(rows.count()) if rows.nth(i).is_visible()]
                    if visible:
                        return visible
                # Addresska 2 lists on some WordPress New landings render options as
                # unlabelled direct DIV children. These roots are already scoped to the
                # active form or its aria-controls list, so direct children are safe rows.
                direct_rows = root.locator(":scope > *")
                visible_direct_rows = []
                for index in range(direct_rows.count()):
                    candidate = direct_rows.nth(index)
                    try:
                        if not candidate.is_visible():
                            continue
                        label = " ".join((candidate.inner_text() or "").split()).casefold().replace("…", "...")
                        if label in {"поиск улиц...", "поиск домов...", "загрузка..."}:
                            continue
                        visible_direct_rows.append(candidate)
                    except Exception:
                        continue
                if visible_direct_rows:
                    return visible_direct_rows
        # Some MTS Next builds render the test-id rows in a portal outside the form.
        # The aria-controls/aria-owns roots above are preferred; this is a narrow fallback.
        if self.active_input is not None and specific_item_selectors:
            for selector in item_selectors:
                rows = self.page.locator(selector)
                visible = [rows.nth(i) for i in range(rows.count()) if rows.nth(i).is_visible()]
                if visible:
                    return visible
        return []

    def _select_suggestion(self, *, list_name: str, expected: str, normalize) -> str:
        rows = self._suggestion_rows(list_name)
        candidates = []
        expected_normalized = normalize(expected)
        for row in rows:
            label = " ".join((row.inner_text() or "").split())
            candidate_normalized = normalize(label)
            if list_name == "house_list":
                matches_expected = expected_normalized == candidate_normalized
                matches_street_query = False
            else:
                matches_expected = street_matches(expected, label)
                matches_street_query = street_matches(self.case.street_query, label)
            if label and (matches_expected or matches_street_query):
                candidates.append((row, label))
        if not candidates:
            labels = [" ".join((row.inner_text() or "").split()) for row in rows]
            raise AssertionError(f"No {list_name} suggestion matched {expected!r}; visible={labels}")
        # A matching locality in the street row is preferred when the landing renders it.
        if list_name == "street_list":
            with_locality = [
                item for item in candidates
                if self.case.expected_locality_name
                and normalize(self.case.expected_locality_name) in normalize(item[1])
            ]
            if with_locality:
                candidates = with_locality
            elif self.case.expected_locality_name and len(candidates) > 1:
                raise AssertionError(
                    f"Street suggestions matched {expected!r}, but none matched expected locality "
                    f"{self.case.expected_locality_name!r}: {[label for _, label in candidates]}"
                )
        if len(candidates) != 1:
            raise AssertionError(
                f"Suggestion {expected!r} is ambiguous in {list_name}: {[label for _, label in candidates]}"
            )
        row, label = candidates[0]
        row.click()
        return label

    def _fill_query(self, control, field: str, query: str) -> None:
        if self.case.site != ONLINE_BEELINE_HOST:
            control.fill(query)
            return

        # Only the WordPress lookup may be retried, never a lead or a bad V2 payload.
        def matches(response):
            url = urlsplit(response.url)
            if (response.request.method != "GET" or url.scheme != "https" or url.netloc != ONLINE_BEELINE_HOST
                    or url.path != "/wp-admin/admin-ajax.php"):
                return False
            params = parse_qs(url.query)
            return params.get("action") == [f"cf7_proxy_{field}s"] and params.get("query") == [query]

        limit = 3
        for attempt in range(1, 6):
            if attempt > 1:
                self.page.wait_for_timeout(min(500 * (attempt - 1), 1500))
                control.fill("")
            with self.page.expect_response(matches, timeout=15000) as event:
                control.fill(query)
            response = event.value
            status = response.status
            if (status == 404 and self._wp_routing is not None
                    and wp_routing.recover(self.page, self._wp_routing, response)):
                limit = 5
            print(f"[online-beeline.ru] {field} lookup {attempt}/{limit} HTTP {status}")
            if status == 200:
                return
            if status != 404 or attempt >= limit:
                raise ConnectionError(f"online-beeline.ru {field} lookup HTTP {status} after {attempt} attempt(s)")

    def search(self) -> tuple[str, str]:
        self.open()
        street_input = self._input("street")
        self._fill_query(street_input, "street", self.case.street_query)
        self._wait_for_suggestion_list("street_list")
        selected_street = self._select_suggestion(
            list_name="street_list", expected=self.case.expected_street, normalize=normalize_text
        )

        house_input = self._input("house")
        self._fill_query(house_input, "house", self.case.house_query)
        self._wait_for_suggestion_list("house_list")
        selected_house = self._select_suggestion(
            list_name="house_list", expected=self.case.expected_house, normalize=normalize_house
        )
        return selected_street, selected_house

