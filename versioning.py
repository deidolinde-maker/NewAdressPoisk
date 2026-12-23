from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
except ImportError:
    PlaywrightTimeoutError = TimeoutError


ONLINE_BEELINE_HOST = "online-beeline.ru"
AB_LANDING_ATTEMPTS = 8
NEXT_STORAGE_KEY = "landing-yandex-events:v1"
NEXT_VERSION_WAIT_MS = 5000
BEELINE_NEXT_VERSION_WAIT_MS = 12000
BEELINE_NEXT_SKIP_HOST = "beeline-internet.online"
MTS_HOME_ONLINE_HOST = "mts-home-online.ru"
MTS_HOME_ONLINE_NEXT_HOST = "mts-home.online"
MTS_HOME_GPON_HOST = "mts-home-gpon.ru"
MTS_SITE_HOSTS = {
    MTS_HOME_ONLINE_HOST,
    MTS_HOME_ONLINE_NEXT_HOST,
    MTS_HOME_GPON_HOST,
    "internet-mts-home.online",
    "mts-internet.online",
    "mts-dom-internet.ru",
}
FORM_MODE_CANDIDATES = (
    "checkaddress",
    "connection",
    "profit",
    "express-connection",
    "undecided",
    "moving",
    "mts-wordpress-new",
    "wordpress-new",
)


def _visible_selector(page, selector: str | None) -> bool:
    if not selector:
        return False
    try:
        locator = page.locator(selector)
        for index in range(locator.count()):
            try:
                if locator.nth(index).is_visible():
                    return True
            except Exception:
                continue
    except Exception:
        return False
    return False


def _resolve_locator_mode(page, preferred_mode: str) -> tuple[str, str]:
    """Resolve the configured Big landing form profile from visible page controls."""
    try:
        config_path = Path(__file__).resolve().parent / "config" / "forms.json"
        forms = json.loads(config_path.read_text(encoding="utf-8")).get("forms", {})
    except (OSError, json.JSONDecodeError, AttributeError):
        return preferred_mode, "form config unavailable; using case profile"

    candidates = list(dict.fromkeys((preferred_mode, *FORM_MODE_CANDIDATES)))
    for mode in candidates:
        form = forms.get(mode)
        if not isinstance(form, dict):
            continue
        if _visible_selector(page, form.get("street")):
            return mode, "visible street input"

    for mode in candidates:
        form = forms.get(mode)
        if not isinstance(form, dict):
            continue
        if _visible_selector(page, form.get("open")):
            return mode, "visible form opener"
    return preferred_mode, "no known visible input/opener; using case profile"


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


def _online_beeline_dom(page, url: str) -> str:
    """Prefer the visible widget to stale analytics or a prefetched Next asset."""
    modern = page.locator(
        'main form:not([role=dialog] form):has(input[aria-label="Улица"])'
        ':has(input[aria-label="Дом"]):has(input[type=tel])'
    ).filter(visible=True).first
    legacy = page.locator(
        "form:has(.checkaddress_address_street):has(.checkaddress_address_house), "
        "form:has(.connection_address_street):has(.connection_address_house)"
    ).filter(visible=True).first
    modern.or_(legacy).first.wait_for(state="visible", timeout=15000)
    actual, expected = urlsplit(page.url), urlsplit(url)
    if (actual.hostname, actual.path.rstrip("/")) != (expected.hostname, expected.path.rstrip("/")):
        raise AssertionError("online-beeline.ru: unexpected landing after navigation")
    is_next, is_wp = modern.is_visible(), legacy.is_visible()
    if is_next == is_wp:
        raise AssertionError("online-beeline.ru: ambiguous address widgets")
    if is_next:
        return "Next"
    # On slow pages the form appears before the address widget binds its handlers.
    page.wait_for_load_state("domcontentloaded", timeout=45000)
    if not legacy.is_visible() or modern.is_visible():
        raise AssertionError("online-beeline.ru: address widget changed during loading")
    return "WordPress"


def landing_pages(page, new_context, attempts):
    """Only retry the version probe. The pytest fixture owns the selected context."""
    for index in range(attempts):
        if index:
            if index > 1:
                page.context.close()
            page = new_context().new_page()
        yield page


def select_search_landing(page, case, new_context):
    """Resolve the page before binding the search recorder or preparing a lead."""
    limit = AB_LANDING_ATTEMPTS if case.site == ONLINE_BEELINE_HOST else 1
    for page in landing_pages(page, new_context, limit):
        version = detect_next_version(page, case)
        if version["detected_version"] != "Next" or version["decision"] != "skip":
            break
    return page, version


def detect_next_version(page, case) -> dict[str, object]:
    """Mirror the site-version branches used by Big landing test 2."""
    host = (urlsplit(case.url).hostname or "").lower().rstrip(".")
    console_versions: list[str] = []
    next_framework_paths: list[str] = []
    probe_navigation_timed_out = False
    probe_navigation_retried = False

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

    def capture_next_framework_request(request) -> None:
        try:
            path = urlsplit(request.url).path
        except Exception:
            return
        if path.startswith("/_next/static/") and path not in next_framework_paths:
            next_framework_paths.append(path)

    def collect_loaded_next_framework_paths() -> None:
        try:
            paths = page.evaluate(
                """() => performance.getEntriesByType('resource')
                    .map(({name}) => name)
                    .concat([...document.scripts].map(script => script.src))
                    .map(name => {
                        try { return new URL(name, location.href).pathname; }
                        catch (_) { return ''; }
                    })
                    .filter(path => path.startsWith('/_next/static/'))"""
            )
        except Exception:
            return
        for path in paths:
            if path not in next_framework_paths:
                next_framework_paths.append(path)

    page.on("console", capture_site_version)
    page.on("request", capture_next_framework_request)
    try:
        probe_url = _version_probe_url(case.url)
        try:
            wait_until = "commit" if host == ONLINE_BEELINE_HOST else "domcontentloaded"
            response = page.goto(probe_url, wait_until=wait_until, timeout=20000)
            if host == ONLINE_BEELINE_HOST and response is not None and response.status >= 400:
                raise ConnectionError(f"{host}: landing HTTP {response.status}")
        except PlaywrightTimeoutError:
            probe_navigation_timed_out = True
            current_host = (urlsplit(page.url).hostname or "").lower().rstrip(".")
            if current_host != host:
                probe_navigation_retried = True
                try:
                    page.goto(probe_url, wait_until="commit", timeout=15000)
                except PlaywrightTimeoutError:
                    current_host = (urlsplit(page.url).hostname or "").lower().rstrip(".")
                    if current_host != host:
                        raise
        except Exception as exc:
            # Retry one transient empty response from the landing origin. Do
            # not convert a persistent navigation failure into a version skip.
            if "ERR_EMPTY_RESPONSE" not in str(exc) or probe_navigation_retried:
                raise
            probe_navigation_retried = True
            page.wait_for_timeout(1000)
            page.goto(probe_url, wait_until="domcontentloaded", timeout=20000)
        wait_ms = (
            BEELINE_NEXT_VERSION_WAIT_MS
            if host in {BEELINE_NEXT_SKIP_HOST, MTS_HOME_GPON_HOST}
            else NEXT_VERSION_WAIT_MS
        )
        online_dom = _online_beeline_dom(page, case.url) if host == ONLINE_BEELINE_HOST else None
        for _ in range(wait_ms // 250):
            try:
                storage_marker = bool(page.evaluate(
                    "key => window.localStorage.getItem(key) !== null",
                    NEXT_STORAGE_KEY,
                ))
            except Exception:
                storage_marker = False
            collect_loaded_next_framework_paths()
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
            if online_dom or storage_marker or console_versions or mts_next_dom or next_framework_paths:
                break
            page.wait_for_timeout(250)
    finally:
        page.remove_listener("console", capture_site_version)
        page.remove_listener("request", capture_next_framework_request)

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

    wordpress_new_dom = False
    try:
        wordpress_new_dom = page.locator(
            "form[data-address-form], input[data-street-input], input[data-house-input]"
        ).count() > 0
    except Exception:
        wordpress_new_dom = False

    if host == MTS_HOME_ONLINE_HOST:
        try:
            mts_wordpress_new_dom = wordpress_new_dom
        except Exception:
            mts_wordpress_new_dom = False
    else:
        mts_wordpress_new_dom = False

    next_framework_marker_present = bool(next_framework_paths)
    is_next = console_version.lower() == "next" or storage_marker or next_framework_marker_present
    if online_dom:
        is_next = online_dom == "Next"
        wordpress_new_dom = False
    is_mts_gpon_next = host == MTS_HOME_GPON_HOST and (is_next or mts_next_dom)
    is_mts_home_online_next = host == MTS_HOME_ONLINE_NEXT_HOST and (is_next or mts_next_dom)
    is_mts_home_online_wordpress = (
        host == MTS_HOME_ONLINE_NEXT_HOST
        and mts_home_online_wordpress_dom
        and not is_mts_home_online_next
    )
    is_mts_online_new = host == MTS_HOME_ONLINE_HOST and (
        console_version.lower() == "wordpress_new" or wordpress_new_dom
    )
    is_mts_online_old = host == MTS_HOME_ONLINE_HOST and console_version.lower() == "wordpress_old"
    next_version_detected = is_next or is_mts_gpon_next or is_mts_home_online_next
    form_config = case.form
    if online_dom == "WordPress":
        # Generic connection selectors also match the inline CF7 fields by name.
        # Prefer the actual form so Sender gets its matching phone and submit.
        form_config = "checkaddress"
    elif is_mts_gpon_next or is_mts_home_online_next:
        form_config = "mts-next-checkaddress"
    elif is_mts_online_new:
        form_config = "mts-wordpress-new"
    elif not online_dom and (console_version.lower() == "wordpress_new" or wordpress_new_dom):
        form_config = "mts-wordpress-new" if host in MTS_SITE_HOSTS else "wordpress-new"
    elif is_mts_online_old:
        # The old MTS .ru page exposes the CF7 checkaddress form, not a connection form.
        form_config = "checkaddress"
    if not (next_version_detected or is_mts_online_new):
        form_config, locator_mode_evidence = _resolve_locator_mode(page, form_config)
    else:
        locator_mode_evidence = "version branch selected the locator profile"
    result = {
        "site": case.site,
        "version_probe_url": _version_probe_url(case.url),
        "probe_navigation_timed_out": probe_navigation_timed_out,
        "probe_navigation_retried": probe_navigation_retried,
        "console_site_version": console_version or None,
        "online_beeline_dom": online_dom,
        "next_storage_marker_present": storage_marker,
        "next_framework_marker_present": next_framework_marker_present,
        "next_framework_paths": next_framework_paths[:10],
        "mts_gpon_next_dom_marker_present": (
            mts_next_dom if host == MTS_HOME_GPON_HOST else False
        ),
        "mts_home_online_next_dom_marker_present": (
            mts_next_dom if host == MTS_HOME_ONLINE_NEXT_HOST else False
        ),
        "mts_home_online_wordpress_dom_marker_present": mts_home_online_wordpress_dom,
        "mts_wordpress_new_dom_marker_present": mts_wordpress_new_dom,
        "wordpress_new_dom_marker_present": wordpress_new_dom,
        "detected_version": online_dom or (
            "Next" if is_next or is_mts_gpon_next or is_mts_home_online_next else
            "wordpress_new" if console_version.lower() == "wordpress_new" or wordpress_new_dom else
            "WordPress" if is_mts_home_online_wordpress else
            console_version or "Unknown"
        ),
        "locator_mode": form_config,
        "locator_mode_evidence": locator_mode_evidence,
        "decision": "skip" if next_version_detected or is_mts_online_new else "continue",
        "skip_reason": (
            "Next version detected; automatically skipped per search-test scope"
            if next_version_detected else
            "mts-home-online.ru wordpress_new does not use Addresska 2"
            if is_mts_online_new else
            None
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
