from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import time
from urllib.parse import parse_qs, urlparse
from typing import Any

if __package__:
    from .versioning import ONLINE_BEELINE_HOST
    from .models import AddressSearchCase, normalize_house, normalize_text, street_matches
else:
    from versioning import ONLINE_BEELINE_HOST
    from models import AddressSearchCase, normalize_house, normalize_text, street_matches


STREETS_SUFFIX = "/cf7proxy/v1/streets"
HOUSES_SUFFIX = "/cf7proxy/v1/houses"
ADMIN_AJAX_SUFFIX = "/wp-admin/admin-ajax.php"
AJAX_STREETS_ACTION = "cf7_proxy_streets"
AJAX_HOUSES_ACTION = "cf7_proxy_houses"
WP_ADDRESS_API_PREFIX = "/wp-json/landings-address/v1/"


@dataclass
class SearchRequest:
    kind: str
    method: str
    url: str
    path: str
    query: dict[str, list[str]]
    endpoint_variant: str
    status: int | None = None
    response_text: str | None = None

    def record_response(self, response) -> None:
        # A 404 HTML stream on this A/B host may stay open until navigation.
        # Waiting for its body blocks Playwright's lookup retry and hides the status.
        if (response.status == 404 and self.endpoint_variant == "admin_ajax"
                and urlparse(self.url).hostname == ONLINE_BEELINE_HOST):
            self.status = response.status
            return
        try:
            self.response_text = response.text()
        except Exception:
            self.response_text = None
        self.status = response.status

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def response_json(self) -> Any:
        if not self.response_text:
            raise AssertionError(f"{self.kind} response body was empty: {self.url}")
        try:
            return json.loads(self.response_text)
        except json.JSONDecodeError as exc:
            raise AssertionError(f"{self.kind} response is not JSON: {self.url}") from exc


class AddressSearchNetwork:
    """Independent network recorder for the V2 address-search endpoints."""

    def __init__(self, page) -> None:
        self.page = page
        self.requests: list[SearchRequest] = []
        self.observed_paths: list[str] = []

    def start(self) -> None:
        self.page.on("request", self._on_request)
        self.page.on("response", self._on_response)

    def stop(self) -> None:
        self.page.remove_listener("request", self._on_request)
        self.page.remove_listener("response", self._on_response)

    def _on_request(self, request) -> None:
        parsed = urlparse(request.url)
        path = parsed.path.rstrip("/")
        if path not in self.observed_paths:
            self.observed_paths.append(path)
        query = parse_qs(parsed.query)
        action = (query.get("action") or [None])[0]
        if path.endswith(STREETS_SUFFIX):
            kind = "streets"
            endpoint_variant = "cf7_rest"
        elif path.endswith(HOUSES_SUFFIX):
            kind = "houses"
            endpoint_variant = "cf7_rest"
        elif path.endswith(ADMIN_AJAX_SUFFIX) and action == AJAX_STREETS_ACTION:
            kind = "streets"
            endpoint_variant = "admin_ajax"
        elif path.endswith(ADMIN_AJAX_SUFFIX) and action == AJAX_HOUSES_ACTION:
            kind = "houses"
            endpoint_variant = "admin_ajax"
        elif path.endswith(f"{WP_ADDRESS_API_PREFIX}streets"):
            kind = "streets"
            endpoint_variant = "landings_wp_rest"
        elif path.endswith(f"{WP_ADDRESS_API_PREFIX}houses"):
            kind = "houses"
            endpoint_variant = "landings_wp_rest"
        else:
            return
        self.requests.append(
            SearchRequest(
                kind=kind,
                method=request.method,
                url=request.url,
                path=path,
                query=query,
                endpoint_variant=endpoint_variant,
            )
        )

    def _on_response(self, response) -> None:
        for event in reversed(self.requests):
            if event.url != response.url or event.status is not None:
                continue
            event.record_response(response)
            break

    @staticmethod
    def _query_value(event: SearchRequest, key: str) -> str | None:
        values = event.query.get(key) or []
        return values[0] if values else None

    @staticmethod
    def _locality_matches(record: dict[str, Any], case: AddressSearchCase) -> bool:
        expected = normalize_text(case.expected_locality_name)
        actual = normalize_text(
            record.get("locality_name") or record.get("locality") or record.get("subtitle")
        )
        if actual:
            return expected in actual
        return case.expected_region_id is not None and str(record.get("region_id")) == str(case.expected_region_id)

    @staticmethod
    def _assert_expected_region(record: dict[str, Any], case: AddressSearchCase, kind: str) -> None:
        if case.expected_region_id is not None:
            assert str(record.get("region_id")) == str(case.expected_region_id), (
                f"{kind} region_id mismatch: expected {case.expected_region_id}, actual {record.get('region_id')!r}"
            )
        if case.expected_region_url and record.get("region_url") is not None:
            assert record.get("region_url") == case.expected_region_url, (
                f"{kind} region_url mismatch: expected {case.expected_region_url!r}, actual {record.get('region_url')!r}"
            )
        if case.expected_region_type and record.get("region_type") is not None:
            assert record.get("region_type") == case.expected_region_type, (
                f"{kind} region_type mismatch: expected {case.expected_region_type!r}, actual {record.get('region_type')!r}"
            )

    @staticmethod
    def _assert_endpoint_variant(event: SearchRequest, kind: str) -> None:
        if kind == "streets":
            rest_suffix, ajax_action = STREETS_SUFFIX, AJAX_STREETS_ACTION
        else:
            rest_suffix, ajax_action = HOUSES_SUFFIX, AJAX_HOUSES_ACTION
        if event.endpoint_variant == "cf7_rest":
            assert event.path.endswith(rest_suffix), f"Unexpected CF7 {kind} endpoint: {event.path}"
        elif event.endpoint_variant == "admin_ajax":
            assert event.path.endswith(ADMIN_AJAX_SUFFIX), f"Unexpected AJAX endpoint: {event.path}"
            assert AddressSearchNetwork._query_value(event, "action") == ajax_action, (
                f"Unexpected AJAX action for {kind}: {event.url}"
            )
        elif event.endpoint_variant == "landings_wp_rest":
            expected_path = f"{WP_ADDRESS_API_PREFIX}{kind}"
            assert event.path.endswith(expected_path), f"Unexpected WordPress Addresska 2 endpoint: {event.path}"
        else:
            raise AssertionError(f"Unsupported Addresska 2 {kind} endpoint variant: {event.endpoint_variant}")

    def _matching_request(
        self,
        kind: str,
        query_key: str,
        expected_query: str,
        *,
        extra_query: tuple[str, str] | None = None,
        timeout_ms: int = 12000,
    ) -> SearchRequest:
        normalized = normalize_text(expected_query)
        deadline = time.monotonic() + timeout_ms / 1000
        last_seen: list[str] = []
        while time.monotonic() < deadline:
            candidates = [request for request in self.requests if request.kind == kind]
            last_seen = [request.url for request in candidates]
            for request in reversed(candidates):
                if request.method.upper() != "GET":
                    continue
                if normalize_text(self._query_value(request, query_key)) == normalized and request.status is not None:
                    if extra_query and normalize_text(self._query_value(request, extra_query[0])) != normalize_text(extra_query[1]):
                        continue
                    return request
            time.sleep(0.1)
        raise AssertionError(
            f"No completed Addresska 2 {kind} GET request for {query_key}={expected_query!r}; "
            f"matched_endpoint_requests={last_seen}; observed_search_paths="
            f"{[path for path in self.observed_paths if 'cf7proxy' in path or 'admin-ajax.php' in path]}"
        )

    @staticmethod
    def records(payload: Any) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(value: dict[str, Any]) -> None:
            marker = json.dumps(value, sort_keys=True, ensure_ascii=False)
            if marker not in seen:
                seen.add(marker)
                result.append(value)

        def walk(node: Any) -> None:
            if isinstance(node, list):
                for child in node:
                    walk(child)
                return
            if not isinstance(node, dict):
                return
            data = node.get("data")
            if isinstance(data, list):
                for child in data:
                    walk(child)
                return
            if isinstance(data, dict):
                if any(key in data for key in ("street_id", "id", "house", "full", "locality_name")):
                    add(data)
                    return
                walk(data)
                return
            if any(key in node for key in ("street_id", "id", "house", "full", "locality_name")):
                add(node)
                return
            for child in node.values():
                if isinstance(child, (dict, list)):
                    walk(child)

        walk(payload)
        return result

    def validate_street(self, case: AddressSearchCase) -> tuple[SearchRequest, dict[str, Any]]:
        event = self._matching_request("streets", "query", case.street_query)
        self._assert_endpoint_variant(event, "streets")
        assert event.status == 200, f"Street endpoint returned HTTP {event.status}: {event.url}"
        records = self.records(event.response_json())
        if event.endpoint_variant == "landings_wp_rest":
            # New WP Addresska endpoint exposes the selected locality as `subtitle`.
            street_fields = {"id", "street_id", "region_id", "full", "subtitle"}
        else:
            street_fields = {"street_id", "region_id", "full"}
            if case.expected_region_id is None:
                street_fields.update({
                    "locality", "locality_name", "locality_type", "locality_id", "area", "area_type",
                })
            else:
                street_fields.update({"region_type", "region_url"})
        matches = [
            record for record in records
            if street_matches(case.expected_street, record.get("full"))
            and self._locality_matches(record, case)
        ]
        assert len(matches) == 1, (
            f"Expected one V2 street record matching street={case.expected_street!r}, "
            f"locality={case.expected_locality_name!r}; found {len(matches)} in {event.url}"
        )
        street = matches[0]
        self._assert_expected_region(street, case, "Street")
        missing_fields = street_fields - street.keys()
        assert not missing_fields, f"Street response does not match Addresska 2 payload; missing fields: {sorted(missing_fields)}"
        assert str(street.get("street_id", "")).isdigit(), "Addresska 2 street_id must be present in street payload"
        assert str(street.get("region_id", "")).isdigit(), "Addresska 2 region_id must be present in street payload"
        if case.expected_region_id is None and event.endpoint_variant != "landings_wp_rest":
            assert str(street.get("locality_id", "")).isdigit(), "Addresska 2 locality_id must be numeric for a locality-level street"
        return event, street

    def validate_house(self, case: AddressSearchCase) -> tuple[SearchRequest, dict[str, Any]]:
        event = self._matching_request("houses", "query", case.house_query)
        self._assert_endpoint_variant(event, "houses")
        assert event.status == 200, f"House endpoint returned HTTP {event.status}: {event.url}"
        requested_street_id = self._query_value(event, "street_id")
        assert requested_street_id and requested_street_id.isdigit(), (
            f"Addresska 2 houses request must carry street_id: {event.url}"
        )
        records = self.records(event.response_json())
        if event.endpoint_variant == "landings_wp_rest":
            house_fields = {"id", "house_id", "street_id", "house", "full"}
        else:
            house_fields = {"id", "region_id", "street_id", "house", "block", "full", "url", "street_name", "street_type"}
            if case.expected_region_id is None:
                house_fields.update({"locality_name", "locality_id"})
        matches = [
            record for record in records
            if normalize_house(record.get("full", record.get("house"))) == normalize_house(case.expected_house)
            and (
                str(record.get("street_id")) == requested_street_id
                if event.endpoint_variant == "landings_wp_rest"
                else self._locality_matches(record, case)
            )
        ]
        assert len(matches) == 1, (
            f"Expected one V2 house record matching house={case.expected_house!r}, "
            f"locality={case.expected_locality_name!r}; found {len(matches)} in {event.url}"
        )
        house = matches[0]
        if event.endpoint_variant == "landings_wp_rest":
            assert str(house.get("street_id")) == requested_street_id, (
                "WordPress Addresska house record does not belong to requested street_id"
            )
        if event.endpoint_variant != "landings_wp_rest":
            self._assert_expected_region(house, case, "House")
        missing_fields = house_fields - house.keys()
        assert not missing_fields, f"House response does not match Addresska 2 payload; missing fields: {sorted(missing_fields)}"
        numeric_fields = (
            ("id", "street_id")
            if event.endpoint_variant == "landings_wp_rest"
            else ("id", "region_id", "street_id")
        )
        for field in numeric_fields:
            assert str(house.get(field, "")).isdigit(), f"Addresska 2 {field} must be present in house payload"
        if case.expected_region_id is None and event.endpoint_variant != "landings_wp_rest":
            assert str(house.get("locality_id", "")).isdigit(), "Addresska 2 locality_id must be numeric for a locality-level house"
        elif house.get("locality_id") not in (None, ""):
            assert str(house["locality_id"]).isdigit(), "Addresska 2 locality_id must be numeric when present"
        actual_house = house.get("full", house.get("house"))
        assert normalize_house(actual_house) == normalize_house(case.expected_house), (
            f"House label mismatch: expected {case.expected_house!r}, actual {actual_house!r}"
        )
        return event, house

