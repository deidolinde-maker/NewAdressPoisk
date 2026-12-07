from __future__ import annotations

import os

import pytest

try:
    from addresska2_search.configuration import load_cases
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_cases


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    """Use the Jenkins browser proxy when its Secret Text credential is bound."""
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


def pytest_generate_tests(metafunc):
    if "address_case" not in metafunc.fixturenames:
        return
    cases = load_cases()
    if cases:
        metafunc.parametrize("address_case", cases, ids=[case.case_id for case in cases])
    else:
        metafunc.parametrize(
            "address_case",
            [pytest.param(None, marks=pytest.mark.skip(reason="Addresska 2 search fixtures have not been provided yet"))],
            ids=["fixtures-pending"],
        )

