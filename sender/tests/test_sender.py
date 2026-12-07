from __future__ import annotations

import json
from pathlib import Path

import pytest

try:
    from addresska2_search.configuration import load_form_config
    from addresska2_search.network import AddressSearchNetwork
    from addresska2_search.page import AddressSearchForm
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_form_config
    from network import AddressSearchNetwork
    from page import AddressSearchForm
from sender.flow import Addresska2Sender, load_sender_config


SENDER_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "sender.json"


@pytest.mark.e2e
def test_addresska2_sender(address_case, page, tmp_path):
    search_config = load_form_config(address_case.form)
    sender_config = load_sender_config(SENDER_CONFIG_PATH)
    search_network = AddressSearchNetwork(page)
    sender = None
    try:
        import allure

        allure.dynamic.parent_suite("Addresska 2")
        allure.dynamic.suite("Sender")
        allure.dynamic.sub_suite(address_case.site)
        allure.dynamic.feature("Lead submission")
        allure.dynamic.story(f"{address_case.expected_street}, {address_case.expected_house}")
        allure.dynamic.title(f"{address_case.site}: отправка {address_case.expected_street}, {address_case.expected_house}")
        allure.dynamic.tag("addresska2", "sender", address_case.site)
        allure.dynamic.parameter("site", address_case.site)
        allure.dynamic.parameter("street", address_case.street_query)
        allure.dynamic.parameter("house", address_case.house_query)
    except ImportError:
        pass
    search_network.start()
    try:
        address_form = AddressSearchForm(page, address_case, search_config)
        selected_street, selected_house = address_form.search()
        print(f"[sender] Address selected: {address_case.expected_street}, {address_case.expected_house}")
        sender = Addresska2Sender(page, address_form, sender_config)
        sender.start_recording()
        submission = sender.submit()

        evidence = {
            "case_id": address_case.case_id,
            "site": address_case.site,
            "url": address_case.url,
            "selected_street": selected_street,
            "selected_house": selected_house,
            "address_search_requests": [request.to_dict() for request in search_network.requests],
            "submission": submission,
        }
        output = tmp_path / f"{address_case.case_id}-sender.json"
        output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

        try:
            import allure

            allure.attach.file(str(output), name="sender-evidence.json", attachment_type=allure.attachment_type.JSON)
            allure.attach(
                json.dumps(submission, ensure_ascii=False, indent=2),
                name="sender-payload-copy.json",
                attachment_type=allure.attachment_type.JSON,
            )
        except ImportError:
            pass
    except Exception:
        try:
            page.screenshot(path=str(tmp_path / f"{address_case.case_id}-sender-failure.png"), full_page=True, timeout=5000)
        except Exception:
            pass
        raise
    finally:
        if sender is not None:
            sender.stop_recording()
        search_network.stop()
