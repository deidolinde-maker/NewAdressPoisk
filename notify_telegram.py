from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.request import Request, urlopen


def junit_summary(path: Path) -> tuple[int, int, int, int, list[str]]:
    if not path.is_file():
        return 0, 0, 0, 0, []
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return 0, 0, 0, 0, []

    cases = root.findall(".//testcase")
    passed = failed = skipped = 0
    failed_names: list[str] = []
    for case in cases:
        if case.find("failure") is not None or case.find("error") is not None:
            failed += 1
            failed_names.append(case.attrib.get("name", "unnamed case"))
        elif case.find("skipped") is not None:
            skipped += 1
        else:
            passed += 1
    return len(cases), passed, failed, skipped, failed_names


def format_message(
    result: str,
    job: str,
    build_number: str,
    build_url: str,
    allure_url: str,
    summary: tuple[int, int, int, int, list[str]],
) -> tuple[str, str]:
    total, passed, failed, skipped, failed_names = summary
    result = result.upper()
    status = {
        "SUCCESS": ("✅", "Прогон успешен"),
        "UNSTABLE": ("⚠️", "Есть нестабильные проверки"),
        "ABORTED": ("⏹️", "Прогон остановлен"),
    }.get(result, ("❌", "Прогон завершился с ошибкой"))
    job_label = job
    if build_number:
        job_label += f" №{build_number}"

    title = f"{status[0]} Поиск Addresska 2 — {status[1].lower()}"
    lines = [
        "🔎 Проверка поиска Addresska 2",
        f"{status[0]} {status[1]}",
        "",
        f"📊 Результат: {passed} из {total}",
        f"✅ Пройдено: {passed}",
        f"❌ Ошибки: {failed}",
        f"⏭ Пропуски: {skipped}",
    ]
    if failed_names:
        lines.extend(["", "⚠️ Не прошли:"])
        lines.extend(f"• {name[:140]}" for name in failed_names[:12])
        if len(failed_names) > 12:
            lines.append(f"• …и ещё {len(failed_names) - 12}")
    if failed:
        lines.extend(["", "🔔 Требуется внимание: @Vlados_DudeQA_bot"])
    elif total == 0:
        lines.extend(["", "ℹ️ JUnit-отчёт не создан. Проверь этап установки и запуска."])

    if build_url:
        lines.extend(["", f"🏗 Сборка Jenkins: {job_label}", build_url])
    if allure_url:
        lines.append(f"📋 Отчёт Allure: {allure_url}")
    return title, "\n".join(lines)


def main() -> int:
    result = (os.getenv("CURRENT_RESULT") or "UNKNOWN").upper()
    job = os.getenv("JOB_NAME", "Addresska 2 search")
    build_number = os.getenv("BUILD_NUMBER", "")
    build_url = os.getenv("BUILD_URL", "").strip()
    allure_url = os.getenv("ALLURE_URL", "").strip()
    if not allure_url and build_url:
        allure_url = f"{build_url.rstrip('/')}/allure/"
    report_path = Path(os.getenv("JUNIT_PATH", "reports/junit.xml"))
    title, message = format_message(
        result,
        job,
        build_number,
        build_url,
        allure_url,
        junit_summary(report_path),
    )

    proxy_url = os.getenv("TELEGRAM_PROXY_URL", "").strip()
    auth_secret = os.getenv("TELEGRAM_PROXY_AUTH_SECRET", "").strip()
    routing_creds = os.getenv("TELEGRAM_PROXY_CREDS", "").strip()
    missing = [
        name
        for name, value in (
            ("TELEGRAM_PROXY_URL", proxy_url),
            ("TELEGRAM_PROXY_AUTH_SECRET", auth_secret),
            ("TELEGRAM_PROXY_CREDS", routing_creds),
        )
        if not value
    ]
    if missing:
        print(f"Telegram notification skipped; Jenkins credentials are missing: {', '.join(missing)}")
        return 2

    import json

    payload = {
        "title": title,
        "text": message,
        "creds": routing_creds,
        "disable_notification": False,
    }
    request = Request(
        proxy_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Authentication": auth_secret},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status < 200 or response.status >= 300:
                print(f"Telegram notification failed with HTTP {response.status}")
                return 1
            print("Telegram notification sent")
            return 0
    except Exception as exc:
        print(f"Telegram notification failed: {type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
