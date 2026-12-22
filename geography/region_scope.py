"""CL-017. Check the whole response, then match every displayed row to it."""
from collections import Counter
import re

from models import normalize_house, normalize_text


def _region_name(value):
    # Compare the complete region component, never a substring of the street.
    first = normalize_text(value).split(",", 1)[0].strip()
    return re.sub(r"^(?:г\.?|город)\s+", "", first)


def validate_streets(items, allowed, details):
    if not items:
        raise ValueError("CL-017: пустой ответ улиц не подтверждает географию")
    names = {normalize_text(name): slug for slug, name in allowed.items()}
    counts = Counter()
    region_ids = {}
    labels = set()
    for index, item in enumerate(items, 1):
        row = item.get("data", item)
        subtitle = item.get("subtitle") or row.get("subtitle")
        if not isinstance(subtitle, str) or not subtitle.strip():
            raise ValueError(f"CL-017: API, строка {index} без названия региона")
        slug = names.get(_region_name(subtitle))
        # CF7 puts subtitle alongside data. WordPress returns it directly in the row.
        for record in (item, row):
            if (not slug or record.get("region_url", slug) != slug
                    or _region_name(record.get("subtitle", subtitle)) != normalize_text(allowed[slug])
                    or _region_name(record.get("region_name", allowed[slug])) != normalize_text(allowed[slug])):
                details["mismatch"] = dict(index=index, subtitle=subtitle, region_url=record.get("region_url"))
                raise AssertionError(f"CL-017: API, строка {index}, недопустимый или противоречивый регион: {subtitle}")
        region_id = str(row["region_id"])
        if region_ids.setdefault(region_id, slug) != slug:
            raise AssertionError(f"CL-017: API, строка {index}, один region_id у разных регионов")
        counts[allowed[slug]] += 1
        street = row["full"].strip()
        # Both "Ленина ул" (WP) and "ул Ленина" (CF7) are used in the UI.
        name, _, kind = street.rpartition(" ")
        for variant in (street, f"{kind} {name}"):
            labels.add(normalize_text(f"{variant} {subtitle}"))
    details["region_counts"] = dict(counts)
    return labels


def validate_visible(labels, expected, kind, details):
    if not labels:
        raise AssertionError(f"CL-017: {kind}, нет видимых подсказок")
    normalize = normalize_text if kind == "streets" else normalize_house
    details["visible_count"] = len(labels)
    for index, label in enumerate(labels, 1):
        if normalize(label) not in expected:
            details["mismatch"] = dict(index=index, label=label[:160])
            raise AssertionError(f"CL-017: UI {kind}, строка {index} вне проверенной выдачи: {label[:160]}")
