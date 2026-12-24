from __future__ import annotations

import json

import pytest

try:
    from addresska2_search.configuration import load_form_config
    from addresska2_search.models import normalize_text, street_matches
    from addresska2_search.network import AddressSearchNetwork
    from addresska2_search.page import AddressSearchForm
    from addresska2_search.versioning import select_search_landing
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_form_config
    from models import normalize_text, street_matches
    from network import AddressSearchNetwork
    from page import AddressSearchForm
    from versioning import select_search_landing


@pytest.mark.e2e
def test_addresska2_search(address_case, page, new_context, tmp_path):
    if address_case is None:
        pytest.skip("Addresska 2 search fixtures have not been provided yet")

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
    page, version = select_search_landing(page, address_case, new_context)
    network = AddressSearchNetwork(page)
    network.start()
    try:
        if version["decision"] == "skip":
            pytest.skip(
                f"[{address_case.site}] {version['skip_reason']}; "
                "version evidence is attached"
            )

        form_config = load_form_config(str(version["locator_mode"]))
        address_form = AddressSearchForm(page, address_case, form_config, recover_wp=True)
        try:
            selected_street_label, selected_house_label = address_form.search()
        except AssertionError as exc:
            failed_request = next(
                (
                    request
                    for request in reversed(network.requests)
                    if request.status is not None and request.status >= 400
                ),
                None,
            )
            if failed_request is not None:
                raise AssertionError(
                    f"{exc}; {failed_request.kind} endpoint returned HTTP "
                    f"{failed_request.status} ({failed_request.endpoint_variant}): {failed_request.url}"
                ) from exc
            raise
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
        failure_screenshot = tmp_path / f"{address_case.case_id}-failure.png"
        try:
            page.screenshot(path=str(failure_screenshot), full_page=True, timeout=5000)
            import allure

            allure.attach.file(
                str(failure_screenshot),
                name="addresska2-search-failure",
                attachment_type=allure.attachment_type.PNG,
            )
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
            allure.attach(
                json.dumps(network.observed_paths, ensure_ascii=False, indent=2),
                name="addresska2-observed-paths",
                attachment_type=allure.attachment_type.JSON,
            )
        except ImportError:
            pass

