"""Search-only geography scenarios. No phone entry, form submission or Sender."""
import json
import os
import re
import time
from urllib.parse import urlsplit

import allure
import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeout, expect

from configuration import load_form_config
from models import normalize_house, normalize_text, street_matches
from page import AddressSearchForm
from versioning import AB_LANDING_ATTEMPTS, ONLINE_BEELINE_HOST, detect_next_version, landing_pages
from geography.transport import GeographyNetwork, contains_place
from geography.region_scope import validate_visible


class GeographyForm(AddressSearchForm):
    def bind(self):
        self.open()
        super()._input("street")
        assert self.active_form is not None, "Не найдена активная адресная форма"
        assert self.active_form.locator(self.form_config["street"]).count(), "Поле вне активной формы"

    def _input(self, field):
        inputs = self.active_form.locator(self.form_config[field]).filter(visible=True)
        expect(inputs).to_have_count(1)
        expect(inputs).to_be_editable()
        self.active_input = inputs
        return inputs

    def check_source(self, source):
        expected, actual = urlsplit(self.case.url), urlsplit(self.page.url)
        assert (actual.hostname, actual.path.rstrip("/")) == (expected.hostname, expected.path.rstrip("/")), (
            "Открыта другая региональная страница")
        region = self._first_visible(self.page.locator(
            "[data-testid='region-name'], .current-region, .region-name, header .button-select-city"))
        if region is not None:
            text = region.inner_text()
            assert contains_place(text, source), f"Ожидался {source}, показан {text}"
            return text
        # An unqualified home page must also confirm the region in its content.
        slug = {"Москва": "moskva", "Санкт-Петербург": "sankt-peterburg"}.get(source)
        if slug and (actual.path.strip("/") == slug or actual.hostname == f"{slug}.{self.case.site}"):
            return actual.netloc + actual.path
        texts = self.page.locator("h1, .header__city, .header__city-block-item").filter(visible=True).all_inner_texts()
        texts.append(self.page.title())
        if source == "Москва":
            for text in texts:
                if re.search(r"\bМоскв[ае]\b", text, re.I):
                    return text[:150]
        raise AssertionError("Исходный регион не подтверждён")

    def city(self, city):
        field = self._first_visible_editable(self.active_form.locator(
            "input[data-city-input], input#city-input, input[placeholder='Город']"))
        if field is None:
            return False
        field.fill(city)
        if self.active_form.locator("[data-city-select] [data-city-input]").count():
            options = self.active_form.locator("[data-city-list] > button[data-city-title]")
            matches = options.filter(visible=True, has_text=re.compile(rf"^\s*{re.escape(city)}\s*$", re.I))
        else:
            options = self.active_form.locator("[data-city-results] > *, .city_list a, .region_item, [role=option]")
            matches = options.filter(visible=True, has_text=re.compile(rf"(?<![\w-]){re.escape(city)}(?![\w-])", re.I))
        expect(matches).to_have_count(1)
        matches.click()
        expect(field).to_have_value(re.compile(re.escape(city), re.I))
        return True

    def _roots(self, name):
        for attr in ("aria-controls", "aria-owns"):
            ids = (self.active_input.get_attribute(attr) or "").split()
            if ids:
                return self.page.locator(", ".join(f"[id={json.dumps(i)}]" for i in ids))
        return self.active_form.locator(self.form_config["suggestions"][name])

    def _watch(self, name):
        # Reject stale lists, absent locators and busy controls even for an empty HTTP 200.
        selector = self.form_config["suggestions"][name]
        self.active_input.evaluate("""(input, selector) => {
            const ids = (input.getAttribute('aria-controls') || input.getAttribute('aria-owns') || '')
                        .split(/\\s+/).filter(Boolean);
            const root = ids.length ? document : input.closest('form') || input.parentElement;
            const matches = node => node.nodeType === 1 && (ids.length ?
                ids.includes(node.id) : node.matches(selector));
            const state = input.geoState = {at: -1, responses: new Map()};
            state.resources = new PerformanceObserver(list => {
                for (const entry of list.getEntries())
                    state.responses.set(entry.name, entry.responseEnd);
            });
            state.resources.observe({entryTypes:['resource']});
            state.observer = new MutationObserver(records => {
                for (const r of records) {
                    let n = r.target;
                    while (n && !matches(n)) n = n.parentElement;
                    if (n || [...r.addedNodes, ...r.removedNodes].some(matches)) {
                        state.at = performance.now();
                    }
                }
            });
            state.observer.observe(root, {childList:true, subtree:true, characterData:true,
                                          attributes:true, attributeFilter:['aria-busy','hidden','style','class']});
        }""", selector)

    def suggestions(self, field, network, street_id=None, timeout=15):
        query = self.case.street_query if field == "street" else self.case.house_query
        control = self._input(field)
        name = field + "_list"
        self._watch(name)
        try:
            offset = len(network.requests)
            self._fill_query(control, field, query)
            kind = field + "s"
            rows = network.wait(offset, kind, query, street_id, timeout=timeout)
            event = network.responses[kind]
            assert normalize_text(control.input_value()) == normalize_text(query), "Ввод изменился"
            roots = self._roots(name)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if (roots.count() == 1
                        and control.evaluate("""(el, url) => el.geoState &&
                            el.geoState.at >= el.geoState.responses.get(url) &&
                            performance.now() - el.geoState.at > 250 &&
                            el.getAttribute('aria-busy') !== 'true'""", event.url)
                        and roots.get_attribute("aria-busy") != "true"
                        and not re.search(r"поиск (улиц|домов)|загрузка", roots.inner_text(), re.I)):
                    break
                self.page.wait_for_timeout(50)
            else:
                raise TimeoutError(f"{name}: обновление подсказок не подтверждено")
            latest = next(r for r in reversed(network.requests[offset:]) if r.kind == kind and r.method == "GET")
            assert latest is event, f"{name}: после ответа начался другой поиск"
            if network.case.allowed_regions:
                # Inspect visible disabled rows and plain siblings too, before
                # narrowing the list to clickable items for the selected address.
                visible = roots.locator(":scope > *").filter(visible=True)
                validate_visible(visible.all_inner_texts(), network.allowed_labels[kind], kind,
                                 network.evidence[kind])
            items = roots.locator("[role=option], .address-item, li").filter(visible=True)
            if not items.count():
                items = roots.locator(":scope > *").filter(visible=True)
            return rows, [(item, item.inner_text().strip()) for item in items.all() if item.is_enabled()
                          and item.get_attribute("aria-disabled") != "true"]
        finally:
            if control.count() == 1:
                control.evaluate("""input => {
                    input.geoState?.observer.disconnect();
                    input.geoState?.resources.disconnect();
                    delete input.geoState;
                }""")


def _search(form, case, network, forbidden, evidence):
    addr = case.address
    evidence["stage"] = "city"
    network.city_selected = not forbidden and not case.allowed_regions and form.city(addr.expected_locality_name)
    evidence["stage"] = "street"
    rows, options = form.suggestions("street", network)
    named, target = network.street_candidates(rows)
    same_name = [(option, label) for option, label in options if street_matches(addr.street_query, label)]
    if not forbidden and target and network.subtitle(target[0]):
        # WordPress can still return streets from other towns after choosing a city.
        street = target[0]
        name, _, kind = street["full"].rpartition(" ")
        expected = {normalize_text(f"{variant} {network.subtitle(street)}")
                    for variant in (street["full"], f"{kind} {name}")}
        matches = [(o, s) for o, s in same_name if normalize_text(s) in expected]
        if (network.city_selected and not matches and len(same_name) == 1
                and normalize_text(same_name[0][1]) == normalize_text(street["full"])):
            # Some forms render the street alone. Its ID is checked after selection.
            matches = same_name
    else:
        matches = [(o, s) for o, s in same_name if network.city_selected or contains_place(s, addr.expected_locality_name)]
    if forbidden and not matches and not same_name:
        if target:
            evidence["hidden_api_record"] = "street"
        return "street_unavailable"
    if forbidden and not matches:
        # A same-name street may belong to a different locality. Follow it to the house list.
        matches = same_name
    assert len(matches) == 1, f"Подходящих улиц в UI: {len(matches)}"
    street_option, street_label = matches[0]
    evidence["street_ui"] = street_label
    if not forbidden or contains_place(street_label, addr.expected_locality_name):
        assert target, "Нет улицы нужного региона в API"
        addr = network.validation_address(target[0])
        _, street = network.validate_street(addr)
        assert street == target[0]
    else:
        linked = [r for r in named if any(contains_place(street_label, r[k])
                  for k in ("locality_name", "locality", "subtitle") if r.get(k))]
        candidates = linked or named
        assert len(candidates) == 1, "Неоднозначное соответствие одноимённой улицы в API"
        street = candidates[0]
        if target and street != target[0]:
            evidence["hidden_api_record"] = "street"
            target = []
        network.street = street
    street_option.click()
    assert street_matches(addr.street_query, form._input("street").input_value()), "Улица не выбрана"
    evidence["stage"] = "house"
    houses, options = form.suggestions("house", network, street["street_id"])
    street_id = form.get_frontend_street_id()
    evidence["street_id_ui"] = street_id
    assert street_id and street_id == str(street["street_id"]), "Не прочитан или неверен street_id формы"
    matches = [(o, s) for o, s in options if normalize_house(s) == normalize_house(addr.expected_house)]
    api = [row for row in houses if normalize_house(row["full"]) == normalize_house(addr.expected_house)]
    assert len(api) <= 1, "Неоднозначный дом в API"
    if forbidden:
        assert not form.get_frontend_house_id(), "Дом уже выбран без подтверждения пользователя"
        if target and api and not matches:
            evidence["hidden_api_record"] = "house"
        assert not (target and matches), "Запрещённый дом доступен для выбора"
        return "house_unavailable" if target else "other_locality"
    assert len(matches) == len(api) == 1, "Дом должен однозначно определяться в UI и API"
    _, house = network.validate_house(addr)
    assert str(house["street_id"]) == street_id
    for key in ("region_id", "locality_id"):
        if key in house or key == "locality_id" and street.get(key):
            assert str(house.get(key)) == str(street.get(key)), f"Не совпадает {key} улицы и дома"
    option, evidence["house_ui"] = matches[0]
    option.click()
    evidence["stage"] = "selection"
    assert normalize_house(form._input("house").input_value()) == normalize_house(addr.expected_house)
    house_id = form.get_frontend_house_id()
    evidence["house_id_ui"] = house_id
    assert house_id and house_id == str(house.get("house_id", house["id"])), "Не прочитан или неверен house_id формы"
    assert form.get_frontend_street_id() == street_id, "После выбора дома изменился street_id"
    return "selected"


def _read_only(route):
    if route.request.method in {"GET", "HEAD", "OPTIONS"}:
        return route.continue_()
    return route.abort()


def _landing(page, addr, new_context, evidence):
    """Reopen only unsupported A/B variants, never a failed address check."""
    attempts = evidence["versions"] = []
    limit = AB_LANDING_ATTEMPTS if new_context and addr.site in {
        ONLINE_BEELINE_HOST, "beeline-internet.online", "mts-home.online", "mts-home-gpon.ru"
    } else 1
    for page in landing_pages(page, new_context, limit):
        if new_context:
            page.context.route("**/*", _read_only)
            page.context.add_init_script(
                "addEventListener('submit', e => {e.preventDefault();e.stopImmediatePropagation()}, true)"
            )
        version = detect_next_version(page, addr)
        # The shared runner predates this site's migration to landings-address/v1.
        # Probe the new form only in geography. Its actual GETs must pass validation.
        if (addr.site == "mts-home-online.ru" and version["detected_version"] == "wordpress_new"
                and version["wordpress_new_dom_marker_present"] and version["decision"] == "skip"):
            evidence["base_skip_reason"] = version["skip_reason"]
            version = dict(version, decision="continue", skip_reason=None, locator_mode="mts-wordpress-new")
        attempts.append(dict(version=version["detected_version"], decision=version["decision"],
                             reason=version["skip_reason"]))
        if version["decision"] != "skip":
            break
    return page, version


def check_geography(page, case, *, forbidden, new_context=None):
    addr = case.address
    title = f"{addr.site} · " + ("CL-017 · Регионы московской выдачи" if case.allowed_regions else
                                  f"{case.source_region} → {case.target_region} · {addr.expected_locality_name}")
    allure.dynamic.title(title)
    allure.dynamic.sub_suite(addr.site)
    allure.dynamic.parameter("site", addr.site)
    evidence = dict(case_id=addr.case_id, build=os.getenv("BUILD_NUMBER", "local"),
                    environment=os.getenv("TEST_ENV", "unspecified"), url=addr.url, form=addr.form,
                    source=case.source_region, target=case.target_region, stage="version",
                    expected=dict(selectable=not forbidden, street=addr.expected_street,
                                  locality=addr.expected_locality_name, house=addr.expected_house))
    if case.allowed_regions:
        evidence["expected"]["allowed_regions"] = list(case.allowed_regions.values())
    network = None
    form = None
    try:
        page, version = _landing(page, addr, new_context, evidence)
        mode = version["locator_mode"]
        allure.dynamic.parameter("geography_profile", mode)
        evidence.update(version=version["detected_version"], locator_mode=mode)
        if version["decision"] == "skip":
            evidence["actual"] = version["skip_reason"]
            pytest.skip(version["skip_reason"])
        evidence["stage"] = "source"
        network = GeographyNetwork(page, case, evidence)
        network.start()
        form = GeographyForm(page, addr, load_form_config(mode), recover_wp=True)
        form.bind()
        evidence["observed_source"] = form.check_source(case.source_region)
        evidence["actual"] = _search(form, case, network, forbidden, evidence)
        form.check_source(case.source_region)
    except Exception as exc:
        evidence["error_type"] = ("environment" if isinstance(exc, (ConnectionError, TimeoutError, PlaywrightTimeout))
                                  else "contract" if isinstance(exc, ValueError) else "behavior")
        evidence["actual"] = type(exc).__name__
        if form and form.active_form is not None:
            try:
                root = form.active_form
                png = root.screenshot(timeout=3000, mask=[root.locator("input[type=tel], input[name*=phone i]")])
                allure.attach(png, name="active-form", attachment_type=allure.attachment_type.PNG)
            except Exception:
                evidence["screenshot"] = "unavailable"
        raise
    finally:
        if network is not None:
            network.stop()
        allure.attach(json.dumps(evidence, ensure_ascii=False, indent=2), name="geography",
                      attachment_type=allure.attachment_type.JSON)
