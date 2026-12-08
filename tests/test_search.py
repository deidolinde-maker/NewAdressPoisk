from __future__ import annotations

import json
import re
from urllib.parse import urlsplit, urlunsplit

import pytest

try:
    from addresska2_search.configuration import load_form_config
    from addresska2_search.models import normalize_text, street_matches
    from addresska2_search.network import AddressSearchNetwork
    from addresska2_search.page import AddressSearchForm
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_form_config
    from models import normalize_text, street_matches
    from network import AddressSearchNetwork
    from page import AddressSearchForm


NEXT_STORAGE_KEY = "landing-yandex-events:v1"
NEXT_VERSION_WAIT_MS = 1500
BEELINE_NEXT_SKIP_HOST = "beeline-internet.online"
MTS_HOME_ONLINE_HOST = "mts-home-online.ru"
MTS_HOME_GPON_HOST = "mts-home-gpon.ru"


def _version_probe_url(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    use_yandex_debug = host == BEELINE_NEXT_SKIP_HOST or host == MTS_HOME_ONLINE_HOST
    if not use_yandex_debug or "_ym_debug=" in parsed.query:
        return url
    query = f"{parsed.query}&_ym_debug=1" if parsed.query else "_ym_debug=1"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def detect_next_version(page, case) -> dict[str, object]:
    """Mirror the site-version branches used by Big landing test 2."""
    host = (urlsplit(case.url).hostname or "").lower().rstrip(".")
    console_versions: list[str] = []

    def capture_site_version(message) -> None:
        try:
            text = message.text or ""
        except Exception:
            return
        match = re.search(r"[\"']?site_version[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_.-]+)", text, re.IGNORECASE)
        if match:
            console_versions.append(match.group(1).strip())
            return

        def find_version(value) -> str | None:
            if isinstance(value, dict):
                for key, item in value.items():
                    if str(key).strip().lower() == "site_version" and item is not None:
                        return str(item).strip()
                    nested = find_version(item)
                    if nested:
                        return nested
            elif isinstance(value, (list, tuple)):
                for item in value:
                    nested = find_version(item)
                    if nested:
                        return nested
            elif isinstance(value, str) and "site_version" in value.lower():
                try:
                    return find_version(json.loads(value))
                except (json.JSONDecodeError, TypeError):
                    nested_match = re.search(
                        r"[\"']site_version[\"']\s*:\s*[\"']([^\"']+)",
                        value,
                        re.IGNORECASE,
                    )
                    return nested_match.group(1).strip() if nested_match else None
            return None

        try:
            for argument in message.args:
                version = find_version(argument.json_value())
                if version:
                    console_versions.append(version)
                    return
        except Exception:
            pass

    page.on("console", capture_site_version)
    try:
        page.goto(_version_probe_url(case.url), wait_until="domcontentloaded")
        for _ in range(5):
            try:
                storage_marker = bool(page.evaluate(
                    "key => window.localStorage.getItem(key) !== null",
                    NEXT_STORAGE_KEY,
                ))
            except Exception:
                storage_marker = False
            if host == MTS_HOME_GPON_HOST:
                try:
                    mts_next_dom = page.locator(
                        "[data-testid='mts-address-street-input'], "
                        "[data-testid='mts-tariffs-address-button'], "
                        "[data-testid='mts-tariff-card-connect']"
                    ).count() > 0
                except Exception:
                    mts_next_dom = False
            else:
                mts_next_dom = False
            if storage_marker or console_versions or mts_next_dom:
                break
            page.wait_for_timeout(NEXT_VERSION_WAIT_MS // 5)
    finally:
        page.remove_listener("console", capture_site_version)

    console_version = console_versions[-1] if console_versions else ""
    if host == MTS_HOME_ONLINE_HOST:
        try:
            mts_wordpress_new_dom = page.locator(
                "form[data-address-form], input[data-street-input], input[data-house-input]"
            ).count() > 0
        except Exception:
            mts_wordpress_new_dom = False
    else:
        mts_wordpress_new_dom = False

    is_next = console_version.lower() == "next" or storage_marker
    is_mts_gpon_next = host == MTS_HOME_GPON_HOST and (is_next or mts_next_dom)
    is_mts_online_new = host == MTS_HOME_ONLINE_HOST and (
        console_version.lower() == "wordpress_new" or mts_wordpress_new_dom
    )
    is_beeline_next = host == BEELINE_NEXT_SKIP_HOST and is_next
    unsupported_next = is_next and not is_mts_gpon_next and not is_mts_online_new
    form_config = case.form
    if is_mts_gpon_next:
        form_config = "mts-next-checkaddress"
    elif is_mts_online_new:
        form_config = "mts-wordpress-new"
    result = {
        "site": case.site,
        "console_site_version": console_version or None,
        "next_storage_marker_present": storage_marker,
        "mts_gpon_next_dom_marker_present": mts_next_dom,
        "mts_wordpress_new_dom_marker_present": mts_wordpress_new_dom,
        "detected_version": (
            "Next" if is_next or is_mts_gpon_next else
            "wordpress_new" if is_mts_online_new else
            console_version or "Unknown"
        ),
        "locator_mode": form_config,
        "decision": "skip" if is_beeline_next or unsupported_next else "continue",
        "skip_reason": (
            "Beeline Next is outside the current search scope"
            if is_beeline_next else
            "Next locator mode is not defined for this site"
            if unsupported_next else None
        ),
        "next_storage_key": NEXT_STORAGE_KEY,
    }
    try:
        import allure

        allure.dynamic.parameter("site_version", result["detected_version"])
        allure.attach(
            json.dumps(result, ensure_ascii=False, indent=2),
            name="landing-version-detection",
            attachment_type=allure.attachment_type.JSON,
        )
    except ImportError:
        pass
    return result


@pytest.mark.e2e
def test_addresska2_search(address_case, page, tmp_path):
    if address_case is None:
        pytest.skip("Addresska 2 search fixtures have not been provided yet")

    network = AddressSearchNetwork(page)
    try:
        import allure

        allure.dynamic.parent_suite("Addresska 2")
        allure.dynamic.suite(address_case.site)
        allure.dynamic.feature("Address search")
        allure.dynamic.story(f"{address_case.expected_street}, {address_case.expected_house}")
        allure.dynamic.title(f"{address_case.site}: {address_case.expected_street}, {address_case.expected_house}")
        allure.dynamic.tag("addresska2", "search", address_case.site)
        allure.dynamic.parameter("site", address_case.site)
        allure.dynamic.parameter("street", address_case.street_query)
        allure.dynamic.parameter("house", address_case.house_query)
    except ImportError:
        pass
    network.start()
    try:
        version = detect_next_version(page, address_case)
        if version["decision"] == "skip":
            pytest.skip(
                f"[{address_case.site}] {version['skip_reason']}; "
                "version evidence is attached"
            )

        form_config = load_form_config(str(version["locator_mode"]))
        address_form = AddressSearchForm(page, address_case, form_config)
        selected_street_label, selected_house_label = address_form.search()
        frontend_house_id = address_form.get_frontend_house_id()

        street_request, street_record = network.validate_street(address_case)
        house_request, house_record = network.validate_house(address_case)

        normalized_street_label = normalize_text(selected_street_label)
        assert street_matches(address_case.expected_street, selected_street_label), (
            f"Selected street UI label does not contain the requested street: {selected_street_label!r}"
        )
        assert normalize_text(address_case.expected_locality_name) in normalized_street_label, (
            f"Selected street UI label does not contain the expected locality: {selected_street_label!r}"
        )
        assert address_case.expected_house.replace(" ", "").lower() in selected_house_label.replace(" ", "").lower(), (
            f"Selected house UI label mismatch: {selected_house_label!r}"
        )

        evidence = {
            "case_id": address_case.case_id,
            "site": address_case.site,
            "url": address_case.url,
            "form": address_case.form,
            "address_model": "v2",
            "selected_street_label": selected_street_label,
            "selected_street": street_record,
            "street_request": street_request.to_dict(),
            "selected_house_label": selected_house_label,
            "frontend_house_id_for_verifier": frontend_house_id,
            "selected_house": house_record,
            "house_request": house_request.to_dict(),
        }
        output = tmp_path / f"{address_case.case_id}.json"
        output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            import allure

            allure.attach.file(str(output), name="addresska2-search-evidence", attachment_type=allure.attachment_type.JSON)
            payload_copy = {
                "street": {"request": street_request.to_dict(), "selected_response_record": street_record},
                "house": {"request": house_request.to_dict(), "selected_response_record": house_record},
            }
            allure.attach(
                json.dumps(payload_copy, ensure_ascii=False, indent=2),
                name="payload-copy.json",
                attachment_type=allure.attachment_type.JSON,
            )
            allure.attach(page.screenshot(full_page=True), name="addresska2-search-page", attachment_type=allure.attachment_type.PNG)
        except ImportError:
            pass
    except Exception:
        try:
            page.screenshot(path=str(tmp_path / f"{address_case.case_id}-failure.png"), full_page=True, timeout=5000)
        except Exception:
            pass
        raise
    finally:
        network.stop()
        try:
            import allure

            allure.attach(
                json.dumps([request.to_dict() for request in network.requests], ensure_ascii=False, indent=2),
                name="payload-copy.json",
                attachment_type=allure.attachment_type.JSON,
            )
            allure.attach(
                json.dumps([request.to_dict() for request in network.requests], ensure_ascii=False, indent=2),
                name="addresska2-network-events",
                attachment_type=allure.attachment_type.JSON,
            )
        except ImportError:
            pass

