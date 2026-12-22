"""Independent, reviewed geography data. No sender imports or generated address IDs."""
from dataclasses import dataclass, fields, replace
import json
from pathlib import Path
from urllib.parse import urlsplit

from configuration import load_cases, load_form_config
from models import AddressSearchCase, normalize_text


@dataclass(frozen=True)
class GeographyCase:
    address: AddressSearchCase
    source_region: str
    target_region: str
    allowed_regions: dict[str, str] | None = None

    @property
    def case_id(self):
        return self.address.case_id


def load_geography(directory=Path(__file__).parent / "config"):
    existing = load_cases()
    ids = {c.case_id for c in existing}
    sites = {(c.site, c.form) for c in existing}
    addresses = set()
    groups = {}
    for group in ("allowed", "forbidden", "scope"):
        data = json.loads((directory / f"{group}.json").read_text(encoding="utf8"))
        rows = data.get("cases")
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Incomplete coverage: empty geography/{group}")
        cases = groups[group] = []
        for row in rows:
            required = ("source_region", "target_region", "expected_region_url")
            if any(not normalize_text(row.get(k)) for k in required) or any(
                isinstance(v, str) and not v.strip() for v in row.values()
            ):
                raise ValueError(f"Empty geography reference: {row.get('case_id')}")
            if set(row) - {f.name for f in fields(AddressSearchCase)} - {"source_region", "target_region", "allowed_regions"}:
                raise ValueError(f"Unknown field in {row.get('case_id')}")
            addr = AddressSearchCase.from_dict(row)
            url = urlsplit(addr.url)
            if (addr.site, addr.form) not in sites or url.hostname != addr.site or url.scheme != "https" or (
                    url.username or url.password or url.query or url.fragment):
                raise ValueError(f"Unknown site, URL or form: {addr.case_id}")
            load_form_config(addr.form)
            source, target = row["source_region"], row["target_region"]
            regions = row.get("allowed_regions")
            if group == "scope":
                if (not isinstance(regions, dict) or source != target or regions.get(addr.expected_region_url) != source
                        or not all(isinstance(v, str) and v.strip() for v in [*regions, *regions.values()])):
                    raise ValueError(f"Invalid allowed_regions: {addr.case_id}")
            elif regions is not None or normalize_text(source) == normalize_text(target):
                raise ValueError(f"Source equals target: {addr.case_id}")
            key = tuple(map(normalize_text, (addr.url.rstrip("/"), target, addr.expected_locality_name,
                                             addr.expected_street, addr.expected_house)))
            if key in addresses:
                raise ValueError(f"Ambiguous address: {addr.case_id}")
            addresses.add(key)
            cases.append(GeographyCase(addr, source, target, regions))
        for case in cases:
            if not case.case_id.strip() or case.case_id in ids:
                raise ValueError(f"Duplicate or missing case_id: {case.case_id}")
            ids.add(case.case_id)
    if not any(c.source_region == "Москва" for c in groups["scope"]):
        raise ValueError("Incomplete coverage: missing Moscow region scope")
    directions = {(c.source_region, c.target_region) for c in groups["allowed"]}
    required = {("Москва", "Московская область"), ("Москва", "Балашиха"),
                ("Санкт-Петербург", "Ленинградская область")}
    if required - directions:
        raise ValueError(f"Incomplete coverage: missing geography pairs {sorted(required - directions)}")
    if any(c.target_region == "Московская область" and c.address.expected_locality_name == "Балашиха"
           for c in groups["allowed"]):
        raise ValueError("The Moscow Oblast case must be outside Balashikha")
    routes = json.loads((directory / "routes.json").read_text(encoding="utf8"))
    return expand_routes(groups, existing, routes)


def expand_routes(groups, existing, routes):
    """Use the base inventory for site/form pairs, never for expected geography."""
    forms = {}
    for item in existing:
        if forms.setdefault(item.site, item.form) != item.form:
            raise ValueError(f"Ambiguous form for {item.site}")
    if set(routes) != set(forms):
        raise ValueError(f"Geography route inventory mismatch: {sorted(set(routes) ^ set(forms))}")
    result = {group: [] for group in groups}
    ids = {item.case_id for item in existing}
    for site, paths in routes.items():
        if set(paths) != {"Москва", "Санкт-Петербург"}:
            raise ValueError(f"Incomplete regional routes: {site}")
        for group, cases in groups.items():
            for template in cases:
                source = template.source_region
                url = paths[source]
                if site == "akado-ru.online" and source == "Санкт-Петербург" and url is None:
                    # Moscow-only landing, no SPb route or region picker.
                    continue
                slug = "moskva" if source == "Москва" else "sankt-peterburg"
                allowed = {f"https://{site}/{slug}", f"https://{slug}.{site}/"}
                if source == "Москва":
                    allowed.add(f"https://{site}/")
                if url not in allowed:
                    raise ValueError(f"Invalid geography route for {site}, {source}: {url}")
                case_id = template.case_id
                if site != template.address.site:
                    case_id = f"{site}-{case_id}"
                if case_id in ids:
                    raise ValueError(f"Duplicate geography ID: {case_id}")
                ids.add(case_id)
                addr = replace(template.address, site=site, form=forms[site], url=url, case_id=case_id)
                result[group].append(replace(template, address=addr))
    return result
