"""Private, atomic handoff from the existing Sender. No network or submit logic."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}")
LOCAL_ROOT = Path(__file__).resolve().parent / "artifacts" / "verifier-handoff"


def environment(site):
    return "STAGE" if site.strip().lower().rstrip(".").removeprefix("www.") == "mts-internet.online" else "PROD"


def write_private(path, value):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


class SenderRun:
    def __init__(self, cases):
        build = os.getenv("BUILD_NUMBER", "").strip() or None
        job = os.getenv("JOB_NAME", "").strip() or "local"
        tag = os.getenv("BUILD_TAG", "").strip() or f"local-{uuid4()}"
        run_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", tag).strip("._-")
        if not SAFE_ID.fullmatch(run_id):
            raise ValueError("Unsafe BUILD_TAG for sender handoff")
        self.identity = dict(run_id=run_id, build_number=build, sender_job=job)
        self.folder = Path(os.getenv("ADDRESSKA2_VERIFIER_HANDOFF_DIR", "").strip() or LOCAL_ROOT) / run_id
        self.cases = {}
        for case in cases:
            if not SAFE_ID.fullmatch(case.case_id) or case.case_id in self.cases:
                raise ValueError("Invalid or duplicate sender case_id")
            self.cases[case.case_id] = dict(site=case.site, environment=environment(case.site),
                                           status="missing", reason="NO_RESULT")
        if not self.cases:
            raise ValueError("Empty Sender selection")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=False)
        if os.getenv("ADDRESSKA2_DAILY") == "1":
            if not build or job == "local":
                raise ValueError("Daily Sender requires Jenkins job/build identity")
            day = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
            # Reserve before clicking. A second timed invocation cannot replace this run.
            slot = self.folder.parent / f".daily-{day}.json"
            try:
                with os.fdopen(os.open(slot, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf8") as f:
                    json.dump(dict(self.identity, day=day), f)
            except FileExistsError:
                raise ValueError("Scheduled Sender already reserved for this Moscow date") from None
        self.manifest("running")
        print(f"[sender] ADDRESSKA2_VERIFIER_RUN_ID={run_id}")

    def manifest(self, state):
        # Hidden file: both V1 consumers enumerate non-hidden *.json cases.
        data = dict(self.identity, manifest_version=1, state=state, cases=self.cases,
                    updated_at=datetime.now(timezone.utc).isoformat())
        write_private(self.folder / ".manifest.json", data)

    def save(self, record):
        case_id = record["case_id"]
        if self.cases[case_id]["status"] == "confirmed":
            raise ValueError("Duplicate confirmation for sender case")
        write_private(self.folder / f"{case_id}.json", record)
        self.cases[case_id].update(status="confirmed", reason=None)


def payload(request):
    raw = request.get("body") or ""
    content_type = request.get("content_type", "")
    if "multipart/form-data" in content_type.lower():
        header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n"
        msg = BytesParser(policy=policy.default).parsebytes((header + raw).encode())
        return {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode("utf8", "replace")
                for p in msg.iter_parts() if not p.get_filename()}
    if raw.lstrip().startswith("{"):
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
    return dict(parse_qsl(raw, keep_blank_values=True))


def lead_request(request):
    path = urlsplit(request["url"]).path.rstrip("/")
    if re.fullmatch(r"/wp-json/contact-form-7/v1/contact-forms/\d+/feedback", path):
        return "cf7"
    if path == "/wp-json/landings/v1/lead":
        return "landings_rest"
    if path == "/wp-admin/admin-ajax.php":
        fields = payload(request)
        if "_wpcf7" in fields or "lead_form_type" in fields:
            return "cf7_ajax"
    return None


def order_id_from_response(body):
    # A form ID, contact_form_id, post ID or arbitrary "id" is not an order ID.
    values = set()
    for obj in (body, body.get("data")):
        if isinstance(obj, dict):
            for key in ("order_id", "orderId"):
                if re.fullmatch(r"[1-9][0-9]{0,19}", str(obj.get(key))):
                    values.add(str(obj[key]))
    return next(iter(values)) if len(values) == 1 else None


def make_record(run, case, version, street, house, street_id, house_id, submission):
    leads = [r for r in submission["submit_requests"] if lead_request(r)]
    if len(leads) != 1:
        raise AssertionError(f"Expected one address form POST, observed {len(leads)}")
    request = leads[0]
    fields = payload(request)
    posted_phone = re.sub(r"\D", "", str(fields.get("Phone") or fields.get("phone") or ""))
    if posted_phone not in (submission["phone"], "7" + submission["phone"], "8" + submission["phone"]):
        raise AssertionError("Target POST phone missing or different")
    host = urlsplit(request["url"]).hostname
    if not host or host.removeprefix("www.") != case.site:
        raise AssertionError("Unexpected target POST domain")
    if request.get("response_status", 200) >= 400 or request.get("response_json_success") is False:
        raise AssertionError("Target POST rejected")
    observed = {k: fields.get(k) for k in ("form_type", "FormName", "lead_form_type", "segment",
                                         "service_id", "Place", "_wpcf7", "region_id")}
    observed.update(transport=lead_request(request), endpoint=urlsplit(request["url"]).path,
                    block=submission.get("block"), post_count=1)
    return {
        **run.identity, "schema_version": 1, "case_id": case.case_id, "site": case.site,
        "environment": environment(case.site), "domain": case.site, "actual_domain": host,
        "start_url": case.url, "base_url": case.url, "site_version": version["detected_version"],
        "locator_mode": version["locator_mode"], "form_type": version["locator_mode"],  # legacy V1
        "logical_form": case.form, "post": observed, "order_id": request.get("order_id"),
        "submit_success": True, "submit_time": submission["submit_started_at"], "phone": submission["phone"],
        "street_id": street_id, "house": house, "frontend_house_id": house_id, "address_model": "addresska2_v2",
        "address": {"selected_street": street, "frontend_street_id": street_id,
                    "selected_house": house, "frontend_house_id": house_id},
        "submission": {"confirmed": True, **{k: submission[k] for k in
                        ("phone", "submit_started_at", "confirmed_at", "success_reason", "final_url")}},
    }
