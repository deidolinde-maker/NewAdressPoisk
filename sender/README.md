# Addresska 2 Sender

This sender is an independent suite in its own folder. It reuses the confirmed Addresska 2 search fixtures and page selectors, fills the configured test phone, submits the selected form, and requires either a known Thanks URL or Contact Form 7 `mail_sent` confirmation. It does not verify TS IDs or tariff data.

The production Sender selects 48 cases across 24 domains. The two STAGE cases for `mts-internet.online` remain in the shared 25-domain search matrix and are excluded before collection, submission and manifest creation.

Each non-skipped case submits one test lead. Every detected Next version and `mts-home-online.ru` on `wordpress_new` are skipped with version evidence because those variants are outside the current Addresska 2 sender scope; `mts-home-online.ru` on `wordpress_old` uses the `checkaddress` profile. The locator profile is resolved from visible fields or the active form opener; sender profiles cover the Big landing form variants and the WordPress-new form. The test intentionally does not retry a submission after an uncertain result, to avoid duplicate leads.

For `online-beeline.ru`, up to eight independent visits may be used to find WordPress before entering an address. If all visits serve Next, the sender skips the case without entering a phone or creating a verifier handoff. Only address GETs returning 404 may be retried, as described in the [search README](../README.md#online-beelineru).

## Private handoff and Verifier

After confirming one target POST the Sender writes `<root>/<run_id>/<case_id>.json`. The root is `ADDRESSKA2_VERIFIER_HANDOFF_DIR` when configured, otherwise `sender/artifacts/verifier-handoff`. Keep the root restricted to the Jenkins account used by both processes. Files use mode 0600 and run directories use 0700 on POSIX. The Jenkins archive and Sender Allure attachments exclude the private handoff and raw POST. Locally the file is private as well.

V1 fields and the nested address remain available to the provider verifier. The legacy `form_type` still describes the locator profile. Use `logical_form` for the fixture and `post.form_type`, `post.block`, `post.lead_form_type`, `post.service_id` and `post.segment` for the observed submission. A response may supply an explicit order_id or orderId. The contract does not treat a form ID as an order ID. The selected street ID must match client_address.street_id and frontend_house_id must match client_address.address_id. A single wrong address remains a field mismatch. The Sender does not perform database queries.

The final hidden `.manifest.json` contains the selected cases and submission outcomes. The database verifier independently expects all 48 PROD cases. A filtered run reports gaps. A run without the new manifest cannot establish coverage. The separate provider verifier ignores hidden files.

Scheduled Jenkins builds reserve `.daily-YYYY-MM-DD.json` in the shared root before submitting, using Moscow time. A second scheduled invocation on the same day stops before sending. Manual runs leave the daily binding untouched. For a manual verification set `ADDRESSKA2_VERIFIER_RUN_ID` to the exact Sender run ID printed in the log. An optional `ADDRESSKA2_VERIFIER_SENDER_JOB` pins the expected source job. If the timed run is unfinished, wait for completion and repeat only the Verifier using its Sender run ID.

The standalone [AI Admin verifier](../verifier/addresska2_sender_verifier.ts) contains the PROD subset of the 03.1 reference snapshot. For older mixed runs, the verifier lists the two known STAGE case IDs under `excluded_stage_cases` when their domain and environment match. It never reads their payloads or accesses STAGE SQL. Deploy the verifier before switching the Sender to the smaller set. The 300-second lookup interval is separate from the shared retry deadline. A missing match may repeat SELECT. An ambiguous match never selects the closest order.

## Local verification without submitting

From NewAdressPoisk, with the existing Python environment, Playwright browser and Node 24 available, run the commands below. Set PYTHONPATH to the repository directory. Pass `--browser-channel msedge` to pytest if using an installed Edge browser.

```sh
python -m pytest -c sender/pytest.ini --confcutdir=sender sender/tests/test_sender_flow_unit.py sender/offline -q
python -m pytest -c sender/pytest.ini --confcutdir=sender sender/tests --collect-only -q
node --test verifier/offline.test.mjs
```

## Live Sender (creates test orders)

Use the following commands only for an authorized live run.

Run locally from the repository root after installing `sender/requirements.txt`.
On Windows PowerShell:

```powershell
py -m venv .venv-sender
.\.venv-sender\Scripts\python.exe -m pip install -r sender/requirements.txt
.\.venv-sender\Scripts\python.exe -m playwright install chromium
$env:PYTHONPATH = (Get-Location).Path
$env:BROWSER_PROXY_CREDS = "host:port:user:password" # only when local direct access is unavailable
New-Item -ItemType Directory -Force sender/reports | Out-Null
.\.venv-sender\Scripts\python.exe -m pytest -c sender/pytest.ini --confcutdir=sender sender/tests -vv --clean-alluredir --alluredir=sender/allure-results --junitxml=sender/reports/junit.xml
```

Linux:

```sh
python3 -m venv .venv-sender
.venv-sender/bin/python -m pip install -r sender/requirements.txt
.venv-sender/bin/python -m playwright install chromium
PYTHONPATH="$PWD" .venv-sender/bin/python -m pytest -c sender/pytest.ini --confcutdir=sender sender/tests -vv --clean-alluredir --alluredir=sender/allure-results --junitxml=sender/reports/junit.xml
```

The sender Jenkins job has its own `sender/Jenkinsfile`. Configure its Script Path as `sender/Jenkinsfile`; run it only after the local sender suite completes successfully.
