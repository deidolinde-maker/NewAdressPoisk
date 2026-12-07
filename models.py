from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def normalize_text(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().replace("ё", "е").split())


def normalize_house(value: Any) -> str:
    return normalize_text(value).replace(" ", "").replace("корпус", "к").replace("к.", "к")


def normalize_street(value: Any) -> str:
    text = normalize_text(value)
    for full, abbreviated in (
        ("проспект", "пр-кт"),
        ("улица", "ул"),
        ("переулок", "пер"),
        ("площадь", "пл"),
    ):
        text = text.replace(full, abbreviated)
    return text


def street_matches(expected: Any, actual: Any) -> bool:
    expected_tokens = set(normalize_street(expected).split())
    actual_tokens = set(normalize_street(actual).split())
    return bool(expected_tokens) and expected_tokens.issubset(actual_tokens)


@dataclass(frozen=True)
class AddressSearchCase:
    case_id: str
    site: str
    url: str
    form: str
    street_query: str
    expected_street: str
    expected_locality_name: str
    house_query: str
    expected_house: str
    expected_region_id: int | None = None
    expected_region_url: str | None = None
    expected_region_type: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "AddressSearchCase":
        required = (
            "case_id", "site", "url", "form", "street_query", "expected_street",
            "expected_locality_name", "house_query", "expected_house",
        )
        missing = [key for key in required if value.get(key) in (None, "")]
        if missing:
            raise ValueError(f"Address search case is missing required fields: {', '.join(missing)}")
        if value["form"] not in {"checkaddress", "connection", "profit", "express-connection", "undecided", "moving"}:
            raise ValueError(f"Unsupported form {value['form']!r} in case {value['case_id']!r}")
        return cls(
            case_id=str(value["case_id"]),
            site=str(value["site"]),
            url=str(value["url"]),
            form=str(value["form"]),
            street_query=str(value["street_query"]),
            expected_street=str(value["expected_street"]),
            expected_locality_name=str(value["expected_locality_name"]),
            house_query=str(value["house_query"]),
            expected_house=str(value["expected_house"]),
            expected_region_id=(int(value["expected_region_id"]) if value.get("expected_region_id") not in (None, "") else None),
            expected_region_url=(str(value["expected_region_url"]) if value.get("expected_region_url") else None),
            expected_region_type=(str(value["expected_region_type"]) if value.get("expected_region_type") else None),
        )

