from geography.cases import load_geography


def pytest_generate_tests(metafunc):
    if "geography_case" not in metafunc.fixturenames:
        return
    cases = load_geography()[metafunc.module.GROUP]
    metafunc.parametrize("geography_case", cases, ids=[c.case_id for c in cases])
