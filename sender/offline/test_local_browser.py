"""Run only with an installed local Playwright browser. All requests are intercepted."""
from types import SimpleNamespace

from sender.flow import Addresska2Sender
from sender.handoff import make_record


def test_local_form_with_unrelated_post(page):
    site = "example.invalid"
    url = f"https://{site}/"
    posts = []

    def handle(route):
        req = route.request
        if req.url == url:
            return route.fulfill(content_type="text/html", body="""
                <form class="connection-form--inline">
                <input type="tel" name="Phone">
                <button type="submit">Submit</button></form>
                <script>
                document.querySelector('form').onsubmit = async event => {
                  event.preventDefault();
                  await fetch('/stat', {method:'POST', body:'event=clicked'});
                  await fetch('/wp-json/landings/v1/lead', {method:'POST',
                    headers:{'Content-Type':'application/json'},
                    body:JSON.stringify({Phone:document.querySelector('input').value,
                      lead_form_type:"forma_proverit'_adress",form_type:'connection_address'})});
                };
                </script>""")
        if req.method == "POST":
            posts.append(req.url)
            if req.url.endswith("/lead"):
                return route.fulfill(json={"status": "mail_sent", "data": {"order_id": 42}})
            return route.fulfill(json={"success": True, "order_id": 333})
        route.abort()

    page.route("**/*", handle)
    page.goto(url)
    sender = Addresska2Sender(page, SimpleNamespace(active_form=page.locator("form")), {
        "phone": "9000000000", "phone_selector": "input", "submit_selector": "button",
        "success_url_markers": ["/thanks"], "success_cf7_status": "mail_sent", "submit_timeout_ms": 4000,
    })
    sender.start_recording()
    try:
        result = sender.submit()
    finally:
        sender.stop_recording()
    case = SimpleNamespace(site=site, form="connection", url=url, case_id="example")
    record = make_record(SimpleNamespace(identity={}), case,
                         {"detected_version": "wordpress_new", "locator_mode": "wordpress-new"},
                         "Street", "House", 1, 2, result)
    assert len(posts) == 2
    assert record["order_id"] == "42"
    assert record["post"]["post_count"] == 1
    assert record["post"]["block"] == "inline"
