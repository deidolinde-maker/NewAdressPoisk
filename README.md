# Addresska 2 Search Autotest

This package is intentionally independent from the repository's existing A/B search and sender tests. It imports none of their page objects, fixtures, data models, network recorder, or configuration.

## First delivery

The search test checks only the Addresska 2 street/house UI flow and its HTTP requests/responses. Sender and verifier are separate test modules and execution stages; the search test does not fill a phone or submit a lead. The separate TS provider verifier reads house IDs from the sender handoff; tariff checks remain a later stage. All 25 domains in the LANDINGI-965 table are enabled in `config/sites.json`; every domain has two Moscow address cases in `config/search_cases.json`. The 14 remaining domains were added at their BZ priorities (5–14, 16, 23–25). The same fixtures parameterize both the separate search and sender suites.

The search test uses version handling from Big landing test 2: every detected Next version is skipped automatically. A WordPress-new version uses the `data-address-form` locators; the known `mts-home-online.ru` WordPress-new variant remains skipped because it does not use Addresska 2. For other non-Next pages, the locator profile is resolved from visible address fields or a visible form opener using the configured Big landing profiles. Version and locator evidence are attached to Allure. Each non-skipped case checks the V2 endpoint and payload; the endpoint recorder supports both CF7 REST and `admin-ajax.php` transports.

## online-beeline.ru

Search and Sender inspect the visible address widget before starting a lookup. If Next is served, both suites open a fresh browser context, up to eight visits total. Only WordPress runs the Addresska 2 checks. Eight Next visits produce an explicit skip. An ambiguous widget or an unavailable landing fails the check. The inline CF7 form takes priority over generic connection fields.

On this site, a matching WordPress address GET has a limit of three attempts on HTTP 404. Search and geography allow five attempts in total only when a 404 HTML response carries the Next.js header or Next router Vary marker. They restore missing or changed ab_assignment and proxy_visitor_id cookies from the same WordPress page, if unexpired, and repeat the field input. No cookie values are logged. Sender keeps the original three-attempt limit. The HTTP status is recorded without waiting for the HTML error body. A successful response must still pass normal address checks. No lead is retried.

Local A/B and lookup tests run from the repository root with `python -m pytest -c pytest.ini --confcutdir=. offline -q`.

## TS provider verifier

`verifier/addresska2_provider_verifier.ts` is a separate TypeScript test for the 101internet TS page. It reads the newest sender run from `ADDRESSKA2_VERIFIER_HANDOFF_DIR` (or the shared Jenkins default), validates the successful V2 handoffs, extracts and deduplicates their `frontend_house_id` values, and compares each home's provider IDs between the page and production `myfias.provider_address_v2`. Set `ADDRESSKA2_VERIFIER_RUN_ID` to pin a specific sender run. The test does not use a hard-coded house ID and does not check tariffs yet. The sender and verifier Jenkins jobs need access to the same shared handoff directory. For `region_id=77`, frontend provider ID `5` (МТС) is recorded as a known Moscow exception when it is present on the page but absent from `provider_address_v2`; all other extra provider IDs still fail the comparison.

The browser form and locator map is copied as plain configuration from the local Big landing test 2 source (`scenarios/rtk.py`), then independently configured here. No code from that test package is imported.

For the inspected Rostelecom page (`https://rtk-home-internet.ru/`), the user-computer browser showed:

- checkaddress form class `checkaddress__form` inside `checkaddress__wrapper`;
- street input `.checkaddress_address_street`, `id=address_street`, `name=AddresStreet`;
- house input `.checkaddress_address_house`, `id=address_house`, `name=AddressHouse`;
- selected-house form field `input[name='IHouse']` is present; the test records its value for the later verifier without using it as a search assertion;
- suggestions in `#street-list` and `#house-list`;
- GET requests under `/wp-json/cf7proxy/v1/streets` and `/wp-json/cf7proxy/v1/houses`, each with HTTP 200;
- the observed house request carried `street_id=90691` and `query=1`.

The request contract accepts both observed transports: the CF7 REST routes ending in `/cf7proxy/v1/streets` and `/cf7proxy/v1/houses`, or WordPress `admin-ajax.php` with the exact `cf7_proxy_streets` / `cf7_proxy_houses` action. Both variants must carry the expected query values, return HTTP 200, and provide the same V2 payload fields. The actual path, action, query, and selected response record are retained in evidence.

## Fixtures

Add confirmed, internally consistent V2 cases to `config/search_cases.json`. Each case must include:

```json
{
  "case_id": "rtk_moscow_example",
  "site": "rtk-home-internet.ru",
  "url": "https://rtk-home-internet.ru/",
  "form": "checkaddress",
  "street_query": "<query>",
  "expected_street": "<displayed street>",
  "expected_locality_name": "<locality>",
  "house_query": "<query>",
  "expected_house": "<displayed house>"
}
```

Two cases are configured for each of the 25 domains: `Ленина, 1` in Кокошкино and `Рязанский проспект, 83/2 к2` in Moscow. The second address comes from the supplied TASKDEV-3428 CSV and covers a compound house number. Fixture IDs are not used as expected values or matched. The test checks the selected street/house, locality or the city-level region markers when the API omits locality fields, V2 payload fields, and that the house request carries a numeric `street_id`. If the active form exposes its selected `IHouse` value, the test records it for the later verifier stage without asserting it.

For the Moscow city-level address, the V2 street payload omits `locality`, `locality_name`, and `locality_type`; its locality is represented by `region_id=77`, `region_type=г`, and `region_url=moskva`. The house payload omits locality fields and retains `region_id=77`. The test checks these markers for that fixture. Both supported endpoint variants keep their exact action/path, query, response status, and V2 payload assertions strict.

## Isolated local run

From this package directory, install its pinned dependencies and run only the standalone search tests:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest -c pytest.ini --confcutdir=. tests -vv
```

When run from the existing monorepo, invoke it from the package directory or use `python -m pytest -c addresska2_search/pytest.ini --confcutdir=addresska2_search addresska2_search/tests` from the repository root. The package has its own dependencies and does not require the root A/B requirements.

## Jenkins

`Jenkinsfile` is standalone. Configure a Pipeline job to use this file as its script path. In the current monorepo use `addresska2_search/Jenkinsfile`; after moving this package to the root of its new repository use `Jenkinsfile`. The pipeline creates a virtual environment, installs the pinned requirements, installs Chromium into the shared Jenkins Playwright cache, runs search tests, and publishes JUnit XML plus archived Allure results. It expects a Linux Jenkins agent with Python 3 and permission to write to `/var/lib/jenkins/cache`.

The Jenkins job must have the `browser_proxy_creds` Secret Text credential available. It must contain `host:port:user:password`; Jenkins binds it only for pytest as `BROWSER_PROXY_CREDS`, and Playwright applies it to Chromium. Keep the value out of the repository, console output, and test attachments. A local run without this environment variable uses the normal direct connection.

Each Allure case is grouped by site and address. Its `payload-copy.json` attachment contains the search request and selected response record in copyable JSON. Jenkins publishes the Allure report and sends one summary alert through the existing Telegram proxy credentials (`telegram_proxy_url`, `telegram_proxy_auth_secret`, `tg_proxy_creds_survarius`) after each run. The alert contains result counts, failed case names, and the Jenkins build URL; credential values are not included.

