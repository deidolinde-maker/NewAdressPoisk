import pytest

from geography.helpers import check_geography

GROUP = "scope"


@pytest.mark.e2e
def test_region_scope(page, geography_case):
    """CL-017: validate the full result set before selecting any suggestion."""
    check_geography(page, geography_case, forbidden=False)
