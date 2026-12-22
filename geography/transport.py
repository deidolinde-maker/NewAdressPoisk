"""Correlate each edit with a fresh V2 response, including repeated identical URLs."""
import re
import time
from dataclasses import replace
from urllib.parse import urlsplit

from models import normalize_text, normalize_house, street_matches
from network import AddressSearchNetwork
from geography.region_scope import validate_streets


def contains_place(label, place):
    return bool(re.search(r"(?<![\w-])" + re.escape(normalize_text(place)) + r"(?![\w-])", normalize_text(label)))


class GeographyNetwork(AddressSearchNetwork):
    def __init__(self, page, case, evidence):
        super().__init__(page)
        self.case = case
        self.evidence = evidence
        self.pending = {}
        self.responses = {}
        self.allowed_labels = {}
        self.street = None
        self.city_selected = False
        self.subtitles = {}

    def subtitle(self, street):
        return street.get("subtitle") or self.subtitles.get(str(street.get("street_id")))

    def _on_request(self, request):
        if urlsplit(request.url).hostname != urlsplit(self.page.url).hostname:
            return
        previous = len(self.requests)
        super()._on_request(request)
        if len(self.requests) > previous:
            self.pending[request] = self.requests[-1]

    def _on_response(self, response):
        event = self.pending.pop(response.request, None)
        if event is None:
            return
        try:
            event.response_text = response.text()
        except Exception:
            event.response_text = None
        event.status = response.status

    def _requires_locality_id(self, case):
        # City-level V2 streets (e.g. Balashikha) have no locality_id.
        return self.case.target_region != case.expected_locality_name

    def validation_address(self, street):
        """Bind the city-level CF7 checks to the region of the matched street."""
        addr = self.case.address
        if (self._requires_locality_id(addr) or addr.expected_region_id is not None
                or self.responses["streets"].endpoint_variant == "landings_wp_rest"):
            return addr
        # The base validator uses expected_region_id to distinguish city and locality.
        # Verify the slug independently before reusing the current ID for house checks.
        assert street.get("region_url") == addr.expected_region_url, "Другой регион улицы"
        return replace(addr, expected_region_id=int(street["region_id"]))

    def _matching_request(self, kind, query_key, expected_query, **kwargs):
        # The common validators must inspect the same response as the UI wait.
        event = self.responses[kind]
        assert normalize_text(self._query_value(event, query_key)) == normalize_text(expected_query)
        return event

    def _locality_matches(self, record, case):
        if "house" in record and not self._requires_locality_id(case):
            return self.street is not None and str(record["street_id"]) == str(self.street["street_id"])
        if record.get("region_url") and record["region_url"] != case.expected_region_url:
            return False
        if not self._requires_locality_id(case) and self.subtitle(record):
            # A city-level address must not match a street in a named microdistrict.
            # Keep the entire subtitle, including any suffix after a comma.
            city = re.sub(r"^(?:г\.?|город)\s+", "", normalize_text(self.subtitle(record)))
            return city == normalize_text(case.expected_locality_name)
        if not self._requires_locality_id(case) and record.get("region_url") == case.expected_region_url:
            return True
        place = record.get("locality_name") or record.get("locality") or record.get("subtitle")
        return contains_place(place, case.expected_locality_name)

    def wait(self, offset, kind, query, street_id=None, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            matching = [r for r in self.requests[offset:] if r.kind == kind and r.method == "GET"
                        and normalize_text(self._query_value(r, "query")) == normalize_text(query)]
            if matching and matching[-1].status is not None:
                break
            self.page.wait_for_timeout(50)
        else:
            raise TimeoutError(f"{kind}: нет завершённого ответа для текущего ввода")
        event = matching[-1]
        self.responses[kind] = event
        details = self.evidence[kind] = {"status": event.status, "transport": event.endpoint_variant}
        self._assert_endpoint_variant(event, kind)
        if "base_skip_reason" in self.evidence and event.endpoint_variant != "landings_wp_rest":
            raise ValueError(f"{kind}: не подтверждён адресный API WordPress New")
        if event.status != 200:
            raise ConnectionError(f"{kind}: HTTP {event.status}")
        if street_id is not None:
            requested = self._query_value(event, "street_id")
            assert requested == str(street_id), f"houses.street_id: {requested} != {street_id}"
        try:
            payload = event.response_json()
        except AssertionError:
            raise ValueError(f"{kind}: невалидный JSON") from None
        items = payload
        if isinstance(payload, dict):
            if payload.get("success", True) is not True or payload.get("error") or payload.get("errors"):
                raise ValueError(f"{kind}: ошибка сервиса")
            items = payload.get("data")
        if not isinstance(items, list):
            raise ValueError(f"{kind}: ожидался список записей")
        rows = []
        wp = event.endpoint_variant == "landings_wp_rest"
        for item in items:
            row = item.get("data", item) if isinstance(item, dict) else None
            if not isinstance(row, dict) or not isinstance(row.get("full"), str) or not row["full"].strip():
                raise ValueError(f"{kind}: некорректная запись")
            keys = ["street_id"]
            if kind == "streets" or not wp:
                keys.append("region_id")
            if kind == "houses":
                keys.append("id")
                if wp:
                    keys.append("house_id")
                if str(row.get("street_id")) != str(street_id) or not normalize_house(row.get("house")):
                    raise ValueError("houses: чужая улица или отсутствует номер")
            elif not (row.get("subtitle") if wp else row.get("region_url")):
                raise ValueError("streets: отсутствует география")
            if kind == "houses" and not wp and self.street:
                if str(self.street.get("region_id")) != str(row.get("region_id")):
                    raise ValueError("houses: другой регион")
            for key in keys:
                if not str(row.get(key, "")).isdigit():
                    raise ValueError(f"{kind}: отсутствует {key}")
            rows.append(row)
        details["count"] = len(rows)
        if kind == "streets":
            self.subtitles = {str(row["street_id"]): item.get("subtitle") for row, item in zip(rows, items)}
        details["sample"] = [{k: row[k] for k in ("street_id", "region_id", "locality_id", "id",
                              "house_id", "full", "region_url", "subtitle") if k in row} for row in rows[:3]]
        if self.case.allowed_regions:
            if kind == "streets":
                self.allowed_labels[kind] = validate_streets(items, self.case.allowed_regions, details)
            else:
                # WP may omit region_id on houses. Every row must still belong to
                # the selected, validated street (checked above).
                for index, row in enumerate(rows, 1):
                    if (str(row.get("region_id", self.street["region_id"])) != str(self.street["region_id"])
                            or row.get("region_url", self.case.address.expected_region_url)
                            != self.case.address.expected_region_url):
                        raise AssertionError(f"CL-017: API, дом {index} из другого региона")
                self.allowed_labels[kind] = {normalize_house(r["full"]) for r in rows}
        return rows

    def street_candidates(self, rows):
        addr = self.case.address
        named = [r for r in rows if street_matches(addr.expected_street, r["full"])]
        target = [r for r in named if self._locality_matches(r, addr)]
        if len(target) > 1:
            raise AssertionError("Неоднозначная улица в целевом регионе")
        if target:
            row = target[0]
            if row.get("subtitle") and not row.get("region_url"):
                assert contains_place(row["subtitle"], self.case.target_region), "Другой регион в subtitle"
            self.street = row
        return named, target
