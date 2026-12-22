"""Validate the actual Jenkins JUnit artifact independently of pytest's exit code."""
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET

from geography.cases import load_geography


def problems(report):
    expected = {c.case_id for group in load_geography().values() for c in group}
    actual = Counter()
    issues = []
    for node in ET.parse(report).iter("testcase"):
        name = node.get("name", "")
        identifier = name.partition("[")[2].removesuffix("]").removesuffix("-chromium")
        actual[identifier] += 1
        if node.find("skipped") is not None:
            issues.append(f"{identifier}: пропуск, {node.find('skipped').get('message', 'причина отсутствует')}")
        if node.find("failure") is not None or node.find("error") is not None:
            issues.append(f"{identifier}: проверка не пройдена")
    for identifier in sorted(expected | actual.keys()):
        if identifier not in expected or actual[identifier] != 1:
            issues.append(f"{identifier}: ожидался один результат из geography, получено {actual[identifier]}")
    return issues


if __name__ == "__main__":
    errors = problems(Path(__file__).parent / "reports/junit.xml")
    if errors:
        raise SystemExit("Неполное покрытие или ошибки географии:\n" + "\n".join(errors))
    by_site = Counter(c.address.site for group in load_geography().values() for c in group)
    print(f"География проверена на {len(by_site)} сайтах. Пройдено сценариев — {sum(by_site.values())}.")
    for site, count in sorted(by_site.items()):
        print(f"{site} — {count}/{count}")
