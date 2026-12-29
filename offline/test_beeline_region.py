"""Exercise the two region dialogs without contacting the landings."""
from dataclasses import replace
from pathlib import Path

import pytest

from configuration import load_cases, load_form_config
from geography.helpers import GeographyForm
from page import AddressSearchForm
from sender.flow import Addresska2Sender, load_sender_config


CLOSE = "beeline-ru.pro"
CONFIRM = "beelline-internet.ru"
SENDER_CONFIG = Path(__file__).resolve().parents[1] / "sender/config/sender.json"


def landing(page, site, *, path="", city="Москве", hidden=False, form_type=AddressSearchForm):
    case = next(c for c in load_cases() if c.site == CLOSE)
    case = replace(case, site=site)
    case = replace(case, url=f"https://{site}/{path}")
    question = "Уточните ваш город" if site == CLOSE else f"Вы находитесь в {city}?"
    button = '<button class="popup__close" id="yesButton">×</button>' if site == CLOSE else (
        '<button id="yesButton">Да</button><button>Нет</button>')
    html = f"""
        <div id="popup-select-region" style="position:fixed;inset:0;z-index:100" {'hidden' if hidden else ''}>
            {question} {button}
        </div>
        <form>
            <input class="{case.form}_address_street" name="AddresStreet">
            <input class="{case.form}_address_phone" type="tel" name="Phone">
            <button type="button" class="autocomplete-item" onclick="this.textContent='selected'">Улица</button>
        </form>
        <script>
            document.querySelector('#yesButton').onclick = e => e.target.parentElement.hidden = true
        </script>"""
    page.route("**/*", lambda route: route.fulfill(content_type="text/html; charset=utf-8", body=html))
    return form_type(page, case, load_form_config(case.form))


@pytest.mark.parametrize("site", [CLOSE, CONFIRM])
def test_popup_at_open_and_after_suggestions(page, site):
    form = landing(page, site)
    form.open()
    dialog = page.locator("#popup-select-region")
    assert dialog.is_hidden()
    dialog.evaluate("el => el.hidden = false")
    item = page.locator(".autocomplete-item")
    item.click(timeout=3000)
    assert dialog.is_hidden() and item.inner_text() == "selected"


def test_adjacent_uses_source_city(page):
    form = landing(page, CONFIRM, path="sankt-peterburg/", city="Санкт-Петербурге", form_type=GeographyForm)
    form.bind()
    assert page.locator("#popup-select-region").is_hidden()


def test_wrong_city_is_never_confirmed(page):
    form = landing(page, CONFIRM, city="Санкт-Петербурге")
    with pytest.raises(AssertionError, match="Unexpected region prompt"):
        form.open()
    assert page.locator("#popup-select-region").is_visible()


@pytest.mark.parametrize("site", [CLOSE, CONFIRM])
def test_sender_handles_late_popup_before_phone(page, site):
    form = landing(page, site, hidden=True)
    form.open()
    form._input("street")
    dialog = page.locator("#popup-select-region")
    dialog.evaluate("el => el.hidden = false")
    config = load_sender_config(SENDER_CONFIG, form_mode=form.case.form)
    Addresska2Sender(page, form, config)._fill_phone()
    assert dialog.is_hidden()
    assert page.locator('input[type="tel"]').input_value() == config["phone"]
