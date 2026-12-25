from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

try:
    from addresska2_search.configuration import load_form_config
    from addresska2_search.network import AddressSearchNetwork
    from addresska2_search.page import AddressSearchForm
    from addresska2_search.versioning import select_search_landing
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_form_config
    from network import AddressSearchNetwork
    from page import AddressSearchForm
    from versioning import select_search_landing
from sender.handoff import make_record
from sender.flow import Addresska2Sender, load_sender_config


SENDER_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "sender.json"


@pytest.mark.e2e
def test_addresska2_sender(address_case, page, new_context, addresska2_run_meta):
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

    page, version = select_search_landing(page, address_case, new_context)
    search_network = AddressSearchNetwork(page)
    search_network.start()
    try:
        if version["decision"] == "skip":
            entry = addresska2_run_meta.cases[address_case.case_id]
            entry["skip_code"] = "NEXT" if version["detected_version"] == "Next" else "WORDPRESS_NEW"
            pytest.skip(
                f"[{address_case.site}] {version['skip_reason']}; "
                "version evidence is attached"
            )
        locator_mode = str(version["locator_mode"])
        search_config = load_form_config(locator_mode)
        sender_config = load_sender_config(SENDER_CONFIG_PATH, form_mode=locator_mode)
        try:
            import allure

            allure.dynamic.parameter("locator_mode", locator_mode)
        except ImportError:
            pass

        address_form = AddressSearchForm(page, address_case, search_config)
        selected_street, selected_house = address_form.search()
        selected_street_id = address_form.get_frontend_street_id()
        selected_house_id = address_form.get_frontend_house_id()
        if not selected_street_id or not selected_house_id:
            raise AssertionError("Selected address lacks street or house ID; verifier handoff cannot be created")
        print(f"[sender] Address selected: {address_case.expected_street}, {address_case.expected_house}")
        if (urlsplit(page.url).hostname or "").removeprefix("www.") != address_case.site:
            raise AssertionError("Unexpected page domain before submission")
        sender = Addresska2Sender(page, address_form, sender_config)
        sender.start_recording()
        submission = sender.submit()

        record = make_record(addresska2_run_meta, address_case, version, selected_street,
                             selected_house, selected_street_id, selected_house_id, submission)
        addresska2_run_meta.save(record)
        try:
            import allure

            public = {k: record[k] for k in ("run_id", "build_number", "case_id", "environment",
                      "domain", "logical_form", "site_version", "locator_mode", "submit_time", "submit_success")}
            public["transport"] = record["post"]["transport"]
            allure.attach(json.dumps(public, ensure_ascii=False, indent=2),
                          name="sender-summary.json", attachment_type=allure.attachment_type.JSON)
        except ImportError:
            pass
    finally:
        if sender is not None:
            sender.stop_recording()
        search_network.stop()
