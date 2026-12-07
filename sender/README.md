# Addresska 2 Sender

This sender is an independent suite in its own folder. It reuses the confirmed Addresska 2 search fixtures and page selectors, fills the test phone `9999999999`, submits the `checkaddress` form, and requires either a known Thanks URL or Contact Form 7 `mail_sent` confirmation. It does not verify TS IDs or tariff data.

There are 14 cases: two addresses on each of the seven landing sites. Each case submits one test lead. The test intentionally does not retry a submission after an uncertain result, to avoid duplicate leads.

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
