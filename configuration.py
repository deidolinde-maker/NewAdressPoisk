from __future__ import annotations

import json
from pathlib import Path
from typing import Any

if __package__:
    from .models import AddressSearchCase
else:
    from models import AddressSearchCase


PACKAGE_DIR = Path(__file__).resolve().parent
CONFIG_DIR = PACKAGE_DIR / "config"


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return payload


def load_cases() -> list[AddressSearchCase]:
    payload = _read_json(CONFIG_DIR / "search_cases.json")
    rows = payload.get("cases")
    if not isinstance(rows, list):
        raise ValueError("addresska2_search/config/search_cases.json must contain a 'cases' array")
    cases = [AddressSearchCase.from_dict(row) for row in rows]
    ids = [case.case_id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Addresska 2 search case_id values must be unique")

    sites_payload = _read_json(CONFIG_DIR / "sites.json").get("sites", {})
    if not isinstance(sites_payload, dict):
        raise ValueError("addresska2_search/config/sites.json must contain a 'sites' object")
    enabled_sites = {
        str(site).lower()
        for site, config in sites_payload.items()
        if isinstance(config, dict) and config.get("enabled") is True
    }
    covered_sites = {case.site.lower() for case in cases}
    missing_sites = sorted(enabled_sites - covered_sites)
    if missing_sites:
        raise ValueError(
            "Enabled landing sites have no Addresska 2 search cases: " + ", ".join(missing_sites)
        )
    unknown_sites = sorted(covered_sites - set(str(site).lower() for site in sites_payload))
    if unknown_sites:
        raise ValueError(
            "Addresska 2 search cases refer to sites missing from sites.json: " + ", ".join(unknown_sites)
        )
    priorities = {
        str(site).lower(): int(config.get("priority", 1000))
        for site, config in sites_payload.items()
        if isinstance(config, dict)
    }
    return sorted(cases, key=lambda case: (priorities.get(case.site.lower(), 1000), case.site.lower(), case.case_id))


def load_form_config(form_name: str) -> dict[str, Any]:
    forms = _read_json(CONFIG_DIR / "forms.json").get("forms", {})
    try:
        return forms[form_name]
    except KeyError as exc:
        raise ValueError(f"No standalone Addresska 2 form config for {form_name!r}") from exc

