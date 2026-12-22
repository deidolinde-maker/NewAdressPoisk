import pytest

from geography.helpers import check_geography

GROUP = "allowed"


@pytest.mark.e2e
def test_adjacent(page, geography_case):
    check_geography(page, geography_case, forbidden=False)
