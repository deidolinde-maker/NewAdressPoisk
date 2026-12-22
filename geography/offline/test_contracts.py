from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from geography.cases import load_geography
from geography.coverage_check import problems
from geography.transport import GeographyNetwork
from network import SearchRequest


@pytest.mark.parametrize("mutation,pattern", [
    (lambda rows: rows.clear(), "empty"),
    (lambda rows: rows.pop(), "missing geography pairs"),
    (lambda rows: rows[0].update(source_region=" "), "Empty"),
    (lambda rows: rows[0].update(case_id=rows[1]["case_id"]), "Duplicate"),
    (lambda rows: rows[0].update(site="unknown.invalid"), "Unknown"),
    (lambda rows: rows.append(dict(rows[0], case_id="another")), "Ambiguous"),
])
def test_invalid_data(tmp_path, mutation, pattern):
    for name in ("allowed.json", "forbidden.json", "scope.json"):
        config = json.loads((Path(__file__).parents[1] / "config" / name).read_text(encoding="utf8"))
        if name == "allowed.json":
            mutation(config["cases"])
        (tmp_path / name).write_text(json.dumps(config), encoding="utf8")
    with pytest.raises(ValueError, match=pattern):
        load_geography(tmp_path)


@pytest.mark.parametrize("mode", ["complete", "empty", "missing", "skipped", "all_skipped", "duplicate", "error"])
def test_junit_gate(tmp_path, mode):
    root = ET.Element("testsuite")
    cases = [case.case_id for group in load_geography().values() for case in group]
    if mode == "duplicate":
        cases.append(cases[0])
    if mode == "missing":
        cases.pop()
    for index, case in enumerate(cases if mode != "empty" else []):
        node = ET.SubElement(root, "testcase", name=f"test_case[{case}-chromium]")
        if mode == "all_skipped" or (mode == "skipped" and index == 0):
            ET.SubElement(node, "skipped", message="unsupported")
        if mode == "error" and index == 0:
            ET.SubElement(node, "error")
    report = tmp_path / "test.xml"
    ET.ElementTree(root).write(report)
    assert bool(problems(report)) == (mode != "complete")


def test_network_ignores_old_responses_and_wrong_queries():
    case = load_geography()["forbidden"][0]
    net = GeographyNetwork(SimpleNamespace(wait_for_timeout=lambda _: None), case, {})
    request = SearchRequest("streets", "GET", "", "/cf7proxy/v1/streets",
                            {"query": [case.address.street_query]}, "cf7_rest", 200, '{"data":[]}')
    net.requests = [request, replace(request, query={"query": ["wrong"]})]
    with pytest.raises(TimeoutError):
        net.wait(1, "streets", case.address.street_query, timeout=.01)


def test_houses_request_cannot_switch_street():
    case = load_geography()["forbidden"][0]
    net = GeographyNetwork(None, case, {})
    net.requests = [SearchRequest("houses", "GET", "", "/cf7proxy/v1/houses",
                                  {"query": ["3"], "street_id": ["1"]}, "cf7_rest", 200, '{"data":[]}')]
    with pytest.raises(AssertionError, match="street_id"):
        net.wait(0, "houses", "3", street_id="2")


@pytest.mark.parametrize("variant", ["cf7_rest", "admin_ajax"])
def test_city_region_is_bound_only_after_matching_slug(variant):
    case = next(c for c in load_geography()["allowed"] if c.target_region == "Балашиха")
    net = GeographyNetwork(None, case, {})
    net.responses["streets"] = SimpleNamespace(endpoint_variant=variant)
    with pytest.raises(AssertionError, match="Другой регион"):
        net.validation_address({"region_url": "other", "region_id": "33"})
    addr = net.validation_address({"region_url": case.address.expected_region_url, "region_id": "33"})
    assert addr.expected_region_id == 33
    assert case.address.expected_region_id is None
    with pytest.raises(AssertionError, match="region_id mismatch"):
        net._assert_expected_region({"region_id": "34"}, addr, "House")
