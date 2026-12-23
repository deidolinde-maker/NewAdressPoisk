from __future__ import annotations

import json
import os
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
from sender.flow import Addresska2Sender, load_sender_config


SENDER_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "sender.json"


@pytest.mark.e2e
def test_addresska2_sender(address_case, page, new_context, tmp_path, addresska2_run_meta):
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
        if not selected_house_id:
            raise AssertionError("Selected house has no frontend IHouse ID; verifier handoff cannot be created")
        print(f"[sender] Address selected: {address_case.expected_street}, {address_case.expected_house}")
        sender = Addresska2Sender(page, address_form, sender_config)
        sender.start_recording()
        submission = sender.submit()

        evidence = {
            "case_id": address_case.case_id,
            "site": address_case.site,
            "site_version": version["detected_version"],
            "locator_mode": locator_mode,
            "url": address_case.url,
            "selected_street": selected_street,
            "selected_house": selected_house,
            "frontend_street_id_for_verifier": selected_street_id,
            "frontend_house_id_for_verifier": selected_house_id,
            "run_id": addresska2_run_meta["run_id"],
            "build_number": addresska2_run_meta["build_number"],
            "address_search_requests": [request.to_dict() for request in search_network.requests],
            "submission": submission,
        }
        output = tmp_path / f"{address_case.case_id}-sender.json"
        output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

        # Keep the configured test phone for DB correlation; omit raw request bodies.
        handoff = {
            "schema_version": 1,
            "run_id": addresska2_run_meta["run_id"],
            "build_number": addresska2_run_meta["build_number"],
            "case_id": address_case.case_id,
            "site": address_case.site,
            "site_version": version["detected_version"],
            "locator_mode": locator_mode,
            "start_url": address_case.url,
            # Flat fields follow the shape consumed by the existing Orders verifier.
            "domain": (urlsplit(address_case.url).hostname or "").lower(),
            "base_url": address_case.url,
            "form_type": locator_mode,
            "submit_success": True,
            "submit_time": submission["submit_started_at"],
            "phone": submission["phone"],
            "street_id": selected_street_id,
            "house": selected_house,
            "frontend_house_id": selected_house_id,
            "address_model": "addresska2_v2",
            "address": {
                "selected_street": selected_street,
                "frontend_street_id": selected_street_id,
                "selected_house": selected_house,
                "frontend_house_id": selected_house_id,
            },
            "submission": {
                "confirmed": True,
                "phone": submission["phone"],
                "submit_started_at": submission["submit_started_at"],
                "confirmed_at": submission["confirmed_at"],
                "success_reason": submission["success_reason"],
                "final_url": submission["final_url"],
            },
        }
        handoff_relative_path = Path(addresska2_run_meta["run_id"]) / f"{address_case.case_id}.json"
        workspace_handoff_root = Path(__file__).resolve().parents[1] / "artifacts" / "verifier-handoff"
        handoff_path = workspace_handoff_root / handoff_relative_path
        handoff_targets = [handoff_path]

        # AI Admin's TypeScript verifier reads cases from Jenkins' shared directory.
        shared_handoff_root = os.getenv("ADDRESSKA2_VERIFIER_HANDOFF_DIR", "").strip()
        if shared_handoff_root:
            shared_handoff_path = Path(shared_handoff_root) / handoff_relative_path
            if shared_handoff_path != handoff_path:
                handoff_targets.append(shared_handoff_path)

        serialized_handoff = json.dumps(handoff, ensure_ascii=False, indent=2)
        for target in handoff_targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
            temporary_path.write_text(serialized_handoff, encoding="utf-8")
            temporary_path.replace(target)

        try:
            import allure

            allure.attach.file(str(output), name="sender-evidence.json", attachment_type=allure.attachment_type.JSON)
            allure.attach.file(str(handoff_path), name="verifier-handoff.json", attachment_type=allure.attachment_type.JSON)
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
