"""A/B affinity of a confirmed online-beeline.ru WordPress document."""
import time
from urllib.parse import urlsplit

HOST = "online-beeline.ru"
NAMES = {"ab_assignment", "proxy_visitor_id"}


def snapshot(page):
    """Keep only this document's routing cookies in its temporary browser context."""
    origin = urlsplit(page.url)
    if origin.scheme != "https" or origin.netloc != HOST:
        return ()
    return tuple(c for c in page.context.cookies("https://" + HOST + "/wp-admin/admin-ajax.php")
                 if c["name"] in NAMES and c["domain"].lstrip(".") == HOST and c["path"] == "/")


def recover(page, original, response):
    """Called only for the matching WP suggestions GET. Never replay a request here."""
    headers = response.headers
    if (response.status != 404 or "text/html" not in headers.get("content-type", "").lower()
            or not (headers.get("x-powered-by", "").lower() == "next.js"
                    or "next-router-state-tree" in headers.get("vary", "").lower())):
        return False
    url = urlsplit(page.url)
    if url.scheme != "https" or url.netloc != HOST:
        return False
    current = {c["name"]: c["value"] for c in snapshot(page)}
    changed = [c for c in original if current.get(c["name"]) != c["value"]
               and (c["expires"] == -1 or c["expires"] > time.time())]
    if changed:
        page.context.add_cookies(changed)
    print(f"[{HOST}] WordPress lookup routed to Next.js (HTTP 404), restored={len(changed)}")
    return True
