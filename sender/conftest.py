from __future__ import annotations

import os

import pytest

from sender.handoff import SenderRun, environment

try:
    from addresska2_search.configuration import load_cases
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_cases


def pytest_generate_tests(metafunc):
    if "address_case" in metafunc.fixturenames:
        # Search shares the full matrix. Only production cases may submit in this suite.
        cases = [case for case in load_cases() if environment(case.site) == "PROD"]
        metafunc.parametrize("address_case", cases, ids=[case.case_id for case in cases])


_run = pytest.StashKey[SenderRun]()


def pytest_collection_finish(session):
    if session.config.option.collectonly:
        return
    cases = [item.callspec.params["address_case"] for item in session.items
             if item.get_closest_marker("e2e") and "address_case" in getattr(item, "fixturenames", ())]
    if cases:
        session.config.stash[_run] = SenderRun(cases)


@pytest.fixture(scope="session")
def addresska2_run_meta(pytestconfig):
    return pytestconfig.stash[_run]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    result = yield
    report = result.get_result()
    run = item.config.stash.get(_run, None)
    case = getattr(item, "callspec", None)
    address = case.params.get("address_case") if case else None
    if not run or not address or address.case_id not in run.cases:
        return
    entry = run.cases[address.case_id]
    if report.failed:
        # A teardown/report error must never erase a confirmed POST.
        if entry["status"] == "confirmed":
            entry["sender_error"] = report.when
        else:
            entry.update(status="failed", reason="SENDER_" + report.when.upper())
    elif report.skipped and entry["status"] == "missing":
        entry.update(status="skipped", reason=entry.get("skip_code", "PYTEST_SKIP"))


def pytest_sessionfinish(session, exitstatus):
    run = session.config.stash.get(_run, None)
    if run:
        run.manifest("finished" if exitstatus in (0, 1) else "interrupted")


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    """Use the authenticated Jenkins proxy for Chromium when configured."""
    raw_proxy = os.getenv("BROWSER_PROXY_CREDS", "").strip()
    if not raw_proxy:
        return browser_type_launch_args
    parts = raw_proxy.split(":", 3)
    if len(parts) != 4:
        raise pytest.UsageError("BROWSER_PROXY_CREDS must use host:port:user:password format")
    host, port, username, password = (part.strip() for part in parts)
    if not host or not port.isdigit() or not username or not password:
        raise pytest.UsageError("BROWSER_PROXY_CREDS must contain host, numeric port, username, and password")
    launch_args = dict(browser_type_launch_args)
    launch_args["proxy"] = {
        "server": f"http://{host}:{port}",
        "username": username,
        "password": password,
    }
    return launch_args
