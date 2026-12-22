import pytest

from geography.helpers import check_geography

GROUP = "forbidden"


@pytest.mark.e2e
def test_forbidden(page, geography_case, new_context):
    check_geography(page, geography_case, forbidden=True, new_context=new_context)
