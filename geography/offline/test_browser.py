"""Real Chromium, synthetic DOM. All requests intercepted in the browser context."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from geography.cases import load_geography
from geography.helpers import GeographyForm, check_geography
import versioning


HTML = """<!doctype html><meta charset=utf-8>
<header class=current-region></header>
<form>
<input class=connection_address_street data-street-input-test><div id=street-list></div>
<input class=connection_address_house disabled><div id=house-list></div>
<input name=IStreet type=hidden><input name=IHouse type=hidden><input type=tel>
</form>
<form><ul id=street-list><li>Тапиола ул Петрозаводск</li></ul></form>
<script>
let cfg = CONFIG;
document.querySelector('header').textContent = cfg.source;
const form = document.forms[0];
const [street,house,streetId,houseId] = form.elements;
if(cfg.cityList){
 const picker=document.createElement('div');
 picker.setAttribute('data-city-select','');
 picker.innerHTML='<input data-city-input placeholder="Найти город"><div data-city-list></div>';
 form.append(picker);
 const field=picker.querySelector('input');
 const list=picker.querySelector('[data-city-list]');
 field.oninput=()=>{
   const button=document.createElement('button');
   button.type='button';
   button.dataset.cityTitle=button.textContent=cfg.city;
   button.onclick=()=>{field.value=cfg.city;list.replaceChildren();cfg.selected=true};
   list.replaceChildren(button);
 };
}else if(cfg.city){
 const field=document.createElement('input');
 field.placeholder='Город';
 form.append(field);
 field.oninput=()=>{
   let el=document.createElement('div');
   el.className='region_item';el.textContent=cfg.city;
   el.onclick=()=>{field.value=cfg.city;el.remove()};
   form.append(el)
 }
}
for(const [input,kind] of [[street,'street'],[house,'house']]){
 input.oninput=async()=>{
  const list = form.querySelector('#'+kind+'-list');
  const suffix = kind+'s';
  let path = '/wp-json/cf7proxy/v1/'+suffix+'?';
  if(cfg.ajax) path='/wp-admin/admin-ajax.php?action=cf7_proxy_'+suffix+'&';
  if(cfg.wp) path='/wp-json/landings-address/v1/'+suffix+'?';
  list.textContent=cfg.stale ? '' : 'Загрузка...';
  const res=await fetch(path+'query='+encodeURIComponent(input.value)+(kind=='house'?'&street_id='+streetId.value:''));
  const body=await res.json();
  if(cfg.stale)return;
  setTimeout(()=>{
    list.replaceChildren();
    if(cfg.hidden===kind)return;
    for(let record of body.data || []){
      if(record.hidden) continue;
      let row=record.data || record;
      let el=document.createElement('div');
      el.textContent=row.full+' '+(kind==='street' && (!cfg.city || cfg.cityList) ? (record.subtitle || cfg.place):'');
      el.onclick=()=>{
        if(cfg.cityList && !cfg.selected)return;
        input.value=row.full;
        if(kind==='street'){house.disabled=false;streetId.value=row.street_id}
        else houseId.value=cfg.badId?'':row.id;
        list.replaceChildren()
      };
      list.appendChild(el)
    }
    if(cfg.extra===kind){
      const extra=document.createElement('div');
      extra.setAttribute('aria-disabled','true');
      extra.textContent=kind==='street'?'Ленина ул г Санкт-Петербург':'1 Санкт-Петербург';
      list.appendChild(extra)
    }
  },cfg.delay);
 };
}
</script>"""


def run(page, monkeypatch, case, *, forbidden=False, error=None, hidden=None,
        city=False, transport="rest", bad_id=False, source=None, other=False, delay=10,
        wp_labels=None):
    monkeypatch.setattr(versioning, "NEXT_VERSION_WAIT_MS", 250)
    addr = case.address
    place = "Другой город" if other else addr.expected_locality_name
    wp = transport == "wp"
    config = dict(source=source or case.source_region, place=place, city=place if city or wp_labels else "",
                  cityList=bool(wp_labels),
                  ajax=transport == "ajax", wp=wp, hidden=hidden, badId=bad_id, delay=delay, stale=error=="stale")
    config["extra"] = {"ui-street": "street", "ui-house": "house"}.get(error)
    street = dict(street_id=21, region_id=33, full=addr.expected_street,
                  locality=place, locality_name=place, locality_type="г", locality_id=22,
                  area="", area_type="", region_url="other" if other else addr.expected_region_url,
                  region_type="г")
    if place == case.target_region:
        street.update(locality=None, locality_name=None, locality_id=None)
    house = dict(id=45, street_id=21, region_id=33, full=addr.expected_house, house=addr.house_query,
                 block="", url="fixture", street_name=addr.street_query, street_type="ул",
                 locality_name=street["locality_name"], locality_id=street["locality_id"])
    if wp:
        street = dict(id="21", street_id="21", region_id="33", full=addr.expected_street,
                      subtitle=case.target_region + ", " + place)
        house = dict(id="45", house_id="45", street_id="21", full=addr.expected_house, house=addr.house_query)
    if error == "wrong_region":
        house["region_id"] = 34
    requests = []

    def intercept(route):
        req = route.request
        requests.append(req.method)
        if req.resource_type == "document":
            html = HTML.replace("CONFIG", json.dumps(config))
            if error == "missing_locator":
                html = html.replace("id=street-list", "id=other-list").replace("kind+'-list'", "'other-list'")
            route.fulfill(content_type="text/html; charset=utf-8", body=html)
            return
        if error == "invalid_json":
            route.fulfill(body="html")
            return
        key = "house" if "street_id" in parse_qs(urlsplit(req.url).query) else "street"
        row = street if key == "street" else house
        data = [row if wp else {"data": row}]
        if wp_labels and key == "street":
            # Only the last street owns the house returned by this fixture.
            data = [dict(street, id=str(i), street_id=str(i), subtitle=label)
                    for i, label in enumerate(wp_labels[:-1], start=1)]
            data.append(dict(street, subtitle=wp_labels[-1], hidden=error == "hide-target"))
        if case.allowed_regions and key == "street":
            data[0]["subtitle"] = "г Москва, район Внуково, дп Кокошкино"
            places = [("moskovskaya-oblast", "Московская область, г Химки"), ("balashiha", "г Балашиха")]
            if error == "foreign":
                places.append(("sankt-peterburg", "г Санкт-Петербург"))
            for i, (slug, label) in enumerate(places, 1):
                extra = dict(street, street_id=21+i, region_id=33+i, locality_name=None, locality=None)
                if wp:
                    extra.update(id=21+i, subtitle=label)
                    data.append(extra)
                else:
                    extra["region_url"] = slug
                    data.append(dict(data=extra, subtitle=label))
            if error == "foreign":
                data[-1]["hidden"] = True
        if error == f"empty-{key}":
            data = []
        if error == "duplicate":
            data *= 2
        if error == "malformed":
            data = [{"bad": True}]
        route.fulfill(status=503 if error == "http" else 200,
                      json={"success": error != "api", "data": data})

    page.context.route("**/*", intercept)
    try:
        check_geography(page, case, forbidden=forbidden)
    finally:
        assert requests and set(requests) == {"GET"}
        assert page.locator("input[type=tel]").input_value() == ""


DATA = {group: [c for c in cases if c.address.site == "mts-internet.online"]
        for group, cases in load_geography().items()}
FORBIDDEN = DATA["forbidden"][0]
SCOPE = DATA["scope"][0]


@pytest.mark.parametrize("site,source,heading,valid", [
    ("akado-ru.online", "Москва", "Акадо Москва Домашний интернет", True),
    ("online-beeline.ru", "Москва", "Подключить интернет в Москве", True),
    ("online-beeline.ru", "Москва", "Подключить интернет в России", False),
    ("online-beeline.ru", "Москва", "Интернет в Московской области", False),
    ("providerdom.ru", "Санкт-Петербург", "Санкт-Петербург", True),
])
def test_confirm_source_on_root_and_regional_subdomain(page, site, source, heading, valid):
    case = next(c for c in load_geography()["allowed"] if c.address.site == site and c.source_region == source)
    page.context.route("**/*", lambda route: route.fulfill(
        content_type="text/html; charset=utf-8", body=f"<title>{heading}</title>"))
    page.goto(case.address.url)
    form = GeographyForm(page, case.address, {})
    if valid:
        assert form.check_source(source)
    else:
        with pytest.raises(AssertionError, match="Исходный регион"):
            form.check_source(source)


def test_spb_redirect_to_moscow_is_not_coverage(page):
    case = next(c for c in load_geography()["allowed"] if c.address.site == "providerdom.ru"
                and c.source_region == "Санкт-Петербург")
    page.context.route("**/*", lambda route: route.fulfill(body="Москва"))
    page.goto("https://providerdom.ru/")
    with pytest.raises(AssertionError, match="другая региональная"):
        GeographyForm(page, case.address, {}).check_source(case.source_region)


@pytest.mark.parametrize("transport", ["rest", "ajax", "wp"])
def test_scope_accepts_three_regions(page, monkeypatch, transport):
    run(page, monkeypatch, SCOPE, transport=transport)


@pytest.mark.parametrize("transport", ["rest", "ajax", "wp"])
def test_scope_rejects_hidden_foreign_record(page, monkeypatch, transport):
    with pytest.raises(AssertionError, match="API, строка 4.*Санкт-Петербург"):
        run(page, monkeypatch, SCOPE, transport=transport, error="foreign")


@pytest.mark.parametrize("field", ["street", "house"])
def test_scope_rejects_ui_only_foreign_record(page, monkeypatch, field):
    with pytest.raises(AssertionError, match="UI .*Санкт-Петербург"):
        run(page, monkeypatch, SCOPE, error="ui-" + field)


def test_scope_rejects_empty_streets(page, monkeypatch):
    with pytest.raises(ValueError, match="пустой ответ"):
        run(page, monkeypatch, SCOPE, error="empty-street")


@pytest.mark.parametrize("case,transport,city", [
    (DATA["allowed"][0], "rest", False),
    (DATA["allowed"][1], "ajax", False),
    (DATA["allowed"][2], "wp", True),
])
def test_adjacent(page, monkeypatch, case, transport, city):
    run(page, monkeypatch, case, transport=transport, city=city)


@pytest.mark.parametrize("case,labels", [
    (DATA["allowed"][0], ["Московская область, г Клин", "Московская область, г Химки"]),
    (DATA["allowed"][1], ["г Балашиха, мкр Саввино", "г Балашиха"]),
    (DATA["allowed"][2], ["Ленинградская область, район Всеволожский, г Кудрово"]),
])
def test_wordpress_city_button_and_full_street_label(page, monkeypatch, case, labels):
    run(page, monkeypatch, case, transport="wp", wp_labels=labels)


def test_wordpress_rejects_two_streets_with_identical_city_labels(page, monkeypatch):
    with pytest.raises(AssertionError, match="Неоднозначная улица"):
        run(page, monkeypatch, DATA["allowed"][1], transport="wp", wp_labels=["г Балашиха"] * 2)


def test_wordpress_never_substitutes_microdistrict_for_city(page, monkeypatch):
    with pytest.raises(AssertionError, match="Нет улицы нужного региона"):
        run(page, monkeypatch, DATA["allowed"][1], transport="wp", wp_labels=["г Балашиха, мкр Саввино"])


def test_wordpress_rejects_only_visible_match_in_another_city(page, monkeypatch):
    with pytest.raises(AssertionError, match="Подходящих улиц в UI: 0"):
        run(page, monkeypatch, DATA["allowed"][0], transport="wp", error="hide-target",
            wp_labels=["Московская область, г Клин", "Московская область, г Химки"])


@pytest.mark.parametrize("options", [
    {"error": "empty-street"}, {"error": "empty-house"}, {"other": True},
    {"hidden": "street"}, {"hidden": "house"},
])
def test_unavailable(page, monkeypatch, options):
    run(page, monkeypatch, FORBIDDEN, forbidden=True, **options)


@pytest.mark.parametrize("options,exception", [
    ({"error": "http"}, ConnectionError), ({"error": "api"}, ValueError),
    ({"error": "malformed"}, ValueError), ({"delay": 550}, AssertionError),
    ({"source": "Казань"}, AssertionError), ({"error": "duplicate"}, AssertionError),
    ({"error": "invalid_json"}, ValueError), ({"error": "wrong_region"}, ValueError),
])
def test_not_a_valid_ban(page, monkeypatch, options, exception):
    with pytest.raises(exception):
        run(page, monkeypatch, FORBIDDEN, forbidden=True, **options)


def test_hidden_id_required(page, monkeypatch):
    with pytest.raises(AssertionError, match="house_id"):
        run(page, monkeypatch, DATA["allowed"][0], bad_id=True)


@pytest.mark.parametrize("error", ["stale", "missing_locator"])
def test_empty_ui_requires_current_list_update(page, monkeypatch, error):
    original = GeographyForm.suggestions
    monkeypatch.setattr(GeographyForm, "suggestions", lambda *a, **kw: original(*a, timeout=1, **kw))
    with pytest.raises(TimeoutError, match="обновление"):
        run(page, monkeypatch, FORBIDDEN, forbidden=True, error=error)
