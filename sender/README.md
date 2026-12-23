# Addresska 2 Sender

This sender is an independent suite in its own folder. It reuses the confirmed Addresska 2 search fixtures and page selectors, fills the test phone `9999999999`, submits the selected form, and requires either a known Thanks URL or Contact Form 7 `mail_sent` confirmation. It does not verify TS IDs or tariff data.

There are 50 cases: two Moscow addresses on each of the 25 LANDINGI-965 landing domains. Each non-skipped case submits one test lead. Every detected Next version and `mts-home-online.ru` on `wordpress_new` are skipped with version evidence because those variants are outside the current Addresska 2 sender scope; `mts-home-online.ru` on `wordpress_old` uses the `checkaddress` profile. The locator profile is resolved from visible fields or the active form opener; sender profiles cover the Big landing form variants and the WordPress-new form. The test intentionally does not retry a submission after an uncertain result, to avoid duplicate leads.

For `online-beeline.ru`, up to eight independent visits may be used to find WordPress before entering an address. If all visits serve Next, the sender skips the case without entering a phone or creating a verifier handoff. Only address GETs returning 404 may be retried, as described in the [search README](../README.md#online-beelineru).

After a confirmed submission, each case writes a JSON record under `<ADDRESSKA2_VERIFIER_HANDOFF_DIR>/<run_id>/<case_id>.json` for the AI Admin TypeScript verifier. It also keeps a workspace copy at `sender/artifacts/verifier-handoff/<run_id>/<case_id>.json` for Allure and Jenkins build artifacts. The record includes run/build identity, submit result/time, test phone, site/domain, form type, selected address labels, frontend `IStreet`/`IHouse` values, and flat order-correlation fields (`phone`, `submit_time`, `domain`, `street_id`, `house`). The frontend house ID is explicitly named `frontend_house_id`; it must not be treated as `client_address.address_id` during order lookup. Writes are atomic; raw form request bodies are excluded. Locally, when the shared-directory variable is unset, only the workspace copy is written.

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
