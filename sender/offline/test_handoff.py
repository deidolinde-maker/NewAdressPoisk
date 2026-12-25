"""No browser or network. These tests are outside the scheduled sender/tests."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from sender.handoff import SenderRun, make_record, order_id_from_response, payload

PHONE = "9000000000"
SITE = "mts-internet.online"
CASE = SimpleNamespace(case_id="offline", site=SITE, url=f"https://{SITE}/moskva", form="connection")
VERSION = {"detected_version": "wordpress_new", "locator_mode": "mts-wordpress-new"}


def request():
    return {"url": f"https://{SITE}/wp-json/landings/v1/lead",
            "content_type": "application/json", "order_id": "771",
            "body": json.dumps(dict(Phone=PHONE, form_type="connection_address", segment="apartment",
                                    lead_form_type="forma_proverit'_adress", idempotency_token="PRIVATE"))}


def record(run, posts):
    result = dict(phone=PHONE, submit_started_at="2026-12-11T15:00:00Z", confirmed_at="2026-12-11T15:00:03Z",
                  final_url=CASE.url, success_reason="thanks", submit_requests=posts, block="inline")
    return make_record(run, CASE, VERSION, "Улица", "Дом", 21, 42, result)


@pytest.fixture
def run(tmp_path, monkeypatch):
    for key, value in dict(ADDRESSKA2_VERIFIER_HANDOFF_DIR=str(tmp_path), BUILD_TAG="build-4",
                           BUILD_NUMBER="4", JOB_NAME="sender").items():
        monkeypatch.setenv(key, value)
    return SenderRun([CASE])


def test_private_legacy_handoff_and_summary(run):
    unrelated = dict(request(), url=f"https://{SITE}/events")
    r = record(run, [unrelated, request()])
    assert r["schema_version"] == 1 and r["environment"] == "STAGE"
    assert r["street_id"] == r["address"]["frontend_street_id"] == 21
    assert r["frontend_house_id"] == r["address"]["frontend_house_id"] == 42
    assert r["post"]["form_type"] == "connection_address"
    assert r["logical_form"] == "connection" and r["form_type"] == r["locator_mode"]
    assert r["order_id"] == "771" and r["sender_job"] == "sender"
    assert "PRIVATE" not in json.dumps(r)
    run.save(r)
    run.manifest("finished")
    assert json.loads((run.folder / "offline.json").read_text("utf8")) == r
    public = (run.folder / ".manifest.json").read_text("utf8")
    assert PHONE not in public and json.loads(public)["cases"]["offline"]["status"] == "confirmed"
    with pytest.raises(ValueError, match="Duplicate"):
        run.save(r)
    with pytest.raises(FileExistsError):
        SenderRun([CASE])


@pytest.mark.parametrize("count", [0, 2])
def test_exactly_one_target_post(run, count):
    with pytest.raises(AssertionError, match="one address form POST"):
        record(run, [request()] * count)


def test_wrong_phone_and_host_rejected(run):
    with pytest.raises(AssertionError, match="phone"):
        record(run, [dict(request(), body="{}")])
    with pytest.raises(AssertionError, match="domain"):
        record(run, [dict(request(), url="https://unexpected.invalid/wp-json/landings/v1/lead")])


def test_decode_cf7():
    r = dict(request(), content_type="multipart/form-data; boundary=test",
             body='--test\r\nContent-Disposition: form-data; name="FormName"\r\n\r\nПроверка адреса\r\n--test--\r\n')
    assert payload(r)["FormName"] == "Проверка адреса"
    assert payload({"body": "lead_form_type=forma_proverit%27_adress"})["lead_form_type"] == "forma_proverit'_adress"


def test_only_unambiguous_order_ids():
    assert order_id_from_response({"contact_form_id": 18, "id": 10}) is None
    assert order_id_from_response({"data": {"orderId": 19}}) == "19"
    assert order_id_from_response({"order_id": 10, "data": {"order_id": 11}}) is None


def test_matrix_and_registered_cases_agree():
    root = Path(__file__).resolve().parents[2]
    c = json.loads((root / "config/search_cases.json").read_text("utf8"))["cases"]
    assert len({item["case_id"] for item in c}) == len(c) == 50
    assert len({item["site"] for item in c}) == 25

def test_daily_slot_cannot_be_replaced(monkeypatch, tmp_path):
    monkeypatch.setenv("ADDRESSKA2_VERIFIER_HANDOFF_DIR", str(tmp_path))
    monkeypatch.setenv("JOB_NAME", "sender")
    monkeypatch.setenv("BUILD_NUMBER", "77")
    monkeypatch.setenv("BUILD_TAG", "sender-77")
    monkeypatch.setenv("ADDRESSKA2_DAILY", "1")
    run = SenderRun([CASE])
    slot, = tmp_path.glob(".daily-*.json")
    assert json.loads(slot.read_text())["run_id"] == run.identity["run_id"]
    monkeypatch.setenv("BUILD_TAG", "sender-78")
    with pytest.raises(ValueError, match="already reserved"):
        SenderRun([CASE])
    assert json.loads(slot.read_text())["run_id"] == "sender-77"

def test_session_manifest_real_pytest_hooks(tmp_path):
    """Exercise the scheduled hooks in isolation. No production test module is collected."""
    repo = Path(__file__).resolve().parents[2]
    probe = tmp_path / "test_manifest_probe.py"
    probe.write_text("""
import pytest

@pytest.mark.e2e
def test_manifest_probe(address_case, addresska2_run_meta):
    item = addresska2_run_meta.cases[address_case.case_id]
    assert address_case.site != "mts-internet.online"
    if address_case.site == "beeline-internet.online":
        item["skip_code"] = "NEXT"
        pytest.skip("offline example")
    addresska2_run_meta.save({"case_id": address_case.case_id})
""", encoding="utf8")
    env = dict(os.environ, PYTHONPATH=str(repo), ADDRESSKA2_VERIFIER_HANDOFF_DIR=str(tmp_path / "private"),
               BUILD_TAG="offline-probe", BUILD_NUMBER="7", JOB_NAME="offline", ADDRESSKA2_DAILY="1",
               PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "sender.conftest", "-c",
                           str(repo / "sender/pytest.ini"), "--confcutdir", str(tmp_path), "-q", str(probe)],
                          env=env, cwd=tmp_path, capture_output=True, timeout=30)
    assert proc.returncode == 0, proc.stdout[-1000:]
    manifest = tmp_path / "private/offline-probe/.manifest.json"
    data = json.loads(manifest.read_text("utf8"))
    assert data["state"] == "finished"
    entries = list(data["cases"].values())
    assert len(entries) == 48
    assert len({item["site"] for item in entries}) == 24
    assert all(item["environment"] == "PROD" for item in entries)
    assert sum(item["status"] == "confirmed" for item in entries) == 46
    assert sum(item["reason"] == "NEXT" for item in entries) == 2
