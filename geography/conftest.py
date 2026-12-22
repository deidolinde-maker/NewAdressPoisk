import pytest

from geography.cases import load_geography


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    return {**browser_context_args, "service_workers": "block"}


def pytest_generate_tests(metafunc):
    if "geography_case" not in metafunc.fixturenames:
        return
    cases = load_geography()[metafunc.module.GROUP]
    metafunc.parametrize("geography_case", cases, ids=[c.case_id for c in cases])
