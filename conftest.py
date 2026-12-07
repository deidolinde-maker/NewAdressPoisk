from __future__ import annotations

import pytest

try:
    from addresska2_search.configuration import load_cases
except ModuleNotFoundError as exc:
    if exc.name != "addresska2_search":
        raise
    from configuration import load_cases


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

