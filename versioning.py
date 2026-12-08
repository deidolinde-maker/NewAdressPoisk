from __future__ import annotations

import json
import re
from urllib.parse import urlsplit, urlunsplit


NEXT_STORAGE_KEY = "landing-yandex-events:v1"
NEXT_VERSION_WAIT_MS = 1500
BEELINE_NEXT_SKIP_HOST = "beeline-internet.online"
MTS_HOME_ONLINE_HOST = "mts-home-online.ru"
MTS_HOME_ONLINE_NEXT_HOST = "mts-home.online"
MTS_HOME_GPON_HOST = "mts-home-gpon.ru"


def _version_probe_url(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    use_yandex_debug = host in {
        BEELINE_NEXT_SKIP_HOST,
        MTS_HOME_ONLINE_HOST,
        MTS_HOME_ONLINE_NEXT_HOST,
    }
    if not use_yandex_debug or "_ym_debug=" in parsed.query:
        return url
    query = f"{parsed.query}&_ym_debug=1" if parsed.query else "_ym_debug=1"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment))


def detect_next_version(page, case) -> dict[str, object]:
    """Mirror the site-version branches used by Big landing test 2."""
    host = (urlsplit(case.url).hostname or "").lower().rstrip(".")
    console_versions: list[str] = []

    def capture_site_version(message) -> None:
        try:
            text = message.text or ""
        except Exception:
            return
        match = re.search(r"[\"']?site_version[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_.-]+)", text, re.IGNORECASE)
        if match:
            console_versions.append(match.group(1).strip())
            return

        def find_version(value) -> str | None:
            if isinstance(value, dict):
                for key, item in value.items():
                    if str(key).strip().lower() == "site_version" and item is not None:
                        return str(item).strip()
                    nested = find_version(item)
                    if nested:
                        return nested
            elif isinstance(value, (list, tuple)):
                for item in value:
                    nested = find_version(item)
                    if nested:
                        return nested
            elif isinstance(value, str) and "site_version" in value.lower():
                try:
                    return find_version(json.loads(value))
                except (json.JSONDecodeError, TypeError):
                    nested_match = re.search(
                        r"[\"']site_version[\"']\s*:\s*[\"']([^\"']+)",
                        value,
                        re.IGNORECASE,
                    )
                    return nested_match.group(1).strip() if nested_match else None
            return None

        try:
            for argument in message.args:
                version = find_version(argument.json_value())
                if version:
                    console_versions.append(version)
                    return
        except Exception:
            pass

    page.on("console", capture_site_version)
    try:
        page.goto(_version_probe_url(case.url), wait_until="domcontentloaded")
        for _ in range(5):
            try:
                storage_marker = bool(page.evaluate(
                    "key => window.localStorage.getItem(key) !== null",
                    NEXT_STORAGE_KEY,
                ))
            except Exception:
                storage_marker = False
            if host in {MTS_HOME_GPON_HOST, MTS_HOME_ONLINE_NEXT_HOST}:
                try:
                    mts_next_dom = page.locator(
                        "[data-testid='mts-address-street-input'], "
                        "[data-testid='mts-tariffs-address-button'], "
                        "[data-testid='mts-tariff-card-connect']"
                    ).count() > 0
                except Exception:
                    mts_next_dom = False
            else:
                mts_next_dom = False
            if storage_marker or console_versions or mts_next_dom:
                break
            page.wait_for_timeout(NEXT_VERSION_WAIT_MS // 5)
    finally:
        page.remove_listener("console", capture_site_version)

    console_version = console_versions[-1] if console_versions else ""
    mts_home_online_wordpress_dom = False
    if host == MTS_HOME_ONLINE_NEXT_HOST:
        try:
            # This host currently serves a classic WordPress/CF7 checkaddress form.
            # Keep it distinct from the Next theme, whose test IDs are checked above.
            mts_home_online_wordpress_dom = page.locator(
                ".checkaddress [class*='wpcf7-f'], "
                ".checkaddress form.wpcf7-form"
            ).count() > 0
        except Exception:
            mts_home_online_wordpress_dom = False

    if host == MTS_HOME_ONLINE_HOST:
        try:
            mts_wordpress_new_dom = page.locator(
                "form[data-address-form], input[data-street-input], input[data-house-input]"
            ).count() > 0
        except Exception:
            mts_wordpress_new_dom = False
    else:
        mts_wordpress_new_dom = False

    is_next = console_version.lower() == "next" or storage_marker
    is_mts_gpon_next = host == MTS_HOME_GPON_HOST and (is_next or mts_next_dom)
    is_mts_home_online_next = host == MTS_HOME_ONLINE_NEXT_HOST and (is_next or mts_next_dom)
    is_mts_home_online_wordpress = (
        host == MTS_HOME_ONLINE_NEXT_HOST
        and mts_home_online_wordpress_dom
        and not is_mts_home_online_next
    )
    is_mts_online_new = host == MTS_HOME_ONLINE_HOST and (
        console_version.lower() == "wordpress_new" or mts_wordpress_new_dom
    )
    is_mts_online_old = host == MTS_HOME_ONLINE_HOST and console_version.lower() == "wordpress_old"
    is_beeline_next = host == BEELINE_NEXT_SKIP_HOST and is_next
    unsupported_next = (
        is_next
        and not is_mts_gpon_next
        and not is_mts_home_online_next
        and not is_mts_online_new
    )
    form_config = case.form
    if is_mts_gpon_next or is_mts_home_online_next:
        form_config = "mts-next-checkaddress"
    elif is_mts_online_new:
        form_config = "mts-wordpress-new"
    elif is_mts_online_old:
        # The old MTS .ru page exposes the CF7 checkaddress form, not a connection form.
        form_config = "checkaddress"
    result = {
        "site": case.site,
        "version_probe_url": _version_probe_url(case.url),
        "console_site_version": console_version or None,
        "next_storage_marker_present": storage_marker,
        "mts_gpon_next_dom_marker_present": (
            mts_next_dom if host == MTS_HOME_GPON_HOST else False
        ),
        "mts_home_online_next_dom_marker_present": (
            mts_next_dom if host == MTS_HOME_ONLINE_NEXT_HOST else False
        ),
        "mts_home_online_wordpress_dom_marker_present": mts_home_online_wordpress_dom,
        "mts_wordpress_new_dom_marker_present": mts_wordpress_new_dom,
        "detected_version": (
            "Next" if is_next or is_mts_gpon_next or is_mts_home_online_next else
            "wordpress_new" if is_mts_online_new else
            "WordPress" if is_mts_home_online_wordpress else
            console_version or "Unknown"
        ),
        "locator_mode": form_config,
        "decision": "skip" if is_beeline_next or unsupported_next or is_mts_online_new else "continue",
        "skip_reason": (
            "Beeline Next is outside the current search scope"
            if is_beeline_next else
            "mts-home-online.ru wordpress_new does not use Addresska 2"
            if is_mts_online_new else
            "Next locator mode is not defined for this site"
            if unsupported_next else None
        ),
        "next_storage_key": NEXT_STORAGE_KEY,
    }
    try:
        import allure

        allure.dynamic.parameter("site_version", result["detected_version"])
        allure.attach(
            json.dumps(result, ensure_ascii=False, indent=2),
            name="landing-version-detection",
            attachment_type=allure.attachment_type.JSON,
        )
    except ImportError:
        pass
    return result
