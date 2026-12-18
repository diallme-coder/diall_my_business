"""Privacy controls: consent gate, Global Privacy Control, "Your Privacy Choices", inventory, wiretap safety."""
import pathlib
import re

import pytest
from markupsafe import escape

from test_app import app, client, create_staff, db, login, logout, post, register_customer  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parent.parent / "broker"
FAKE = {"name": "Example analytics", "vendor": "Example Inc.", "category": "analytics", "purpose": "Counts visits",
        "lasts": "13 months", "src": "https://cdn.example-analytics.test/a.js", "hosts": ["https://cdn.example-analytics.test"],
        "cookies": ["_ex_id"], "storage": ["ex_state"]}


@pytest.fixture()
def tracker(monkeypatch):
    """Pretend the site had one optional third-party script, to exercise the gate end to end."""
    from broker import privacy
    monkeypatch.setattr(privacy, "SCRIPTS", [FAKE])
    yield FAKE


def csp(resp):
    return resp.headers["Content-Security-Policy"]


def test_templates_load_no_third_party_code_outside_the_gate():
    pattern = re.compile(r"<(script|iframe|img|link)[^>]+(src|href)=\"(https?:)?//", re.I)
    for path in (ROOT / "templates").rglob("*.html"):
        for m in pattern.finditer(path.read_text()):
            assert m.group(1).lower() not in ("script", "iframe", "link"), f"{path.name}: {m.group(0)}"
    js = "\n".join(p.read_text() for p in (ROOT / "static" / "js").glob("*.js") if p.name != "privacy.js")
    assert "createElement(\"script\")" not in js and "createElement('script')" not in js
    for vendor in ("accessibe", "userway", "audioeye", "equalweb", "hotjar", "fullstory", "clarity.ms", "googletagmanager",
                   "facebook.net", "intercom", "drift.com", "tawk.to"):
        assert vendor not in js.lower()
        for path in (ROOT / "templates").rglob("*.html"):
            assert vendor not in path.read_text().lower(), (vendor, path.name)


def test_default_csp_allows_only_first_party_and_referrer_stays_on_site(client):
    r = client.get("/")
    assert "script-src 'self';" in csp(r) and "connect-src 'self';" in csp(r)
    assert r.headers["Referrer-Policy"] == "same-origin"


def test_nothing_optional_and_no_banner_today(client):
    page = client.get("/").data.decode()
    assert "data-privacy-banner" not in page            # nothing optional exists, so nothing to ask about
    assert 'data-allowed=""' in page and "data-scripts='[]'" in page


def test_tracker_blocked_until_consent_and_banner_buttons_equal(client, tracker):
    r = client.get("/")
    page = r.data.decode()
    assert "cdn.example-analytics.test" not in csp(r)                     # CSP blocks it before any choice
    banner = page[page.index("data-privacy-banner"):page.index("</section>", page.index("data-privacy-banner"))]
    reject = re.search(r'<button class="([^"]+)" type="submit" name="action" value="reject_all">Reject all</button>', banner)
    accept = re.search(r'<button class="([^"]+)" type="submit" name="action" value="accept_all">Accept all</button>', banner)
    assert reject and accept and reject.group(1) == accept.group(1)       # same look, same single click
    post(client, "/privacy-choices", {"action": "accept_all"})
    r = client.get("/")
    assert "https://cdn.example-analytics.test" in csp(r) and "data-privacy-banner" not in r.data.decode()
    assert "a.js" in r.data.decode()                                     # the gate may load it now


def test_tracker_never_loads_on_sensitive_pages(client, tracker):
    post(client, "/privacy-choices", {"action": "accept_all"})
    for url in ["/login", "/register", "/book", "/forgot-password"]:
        r = client.get(url)
        assert "cdn.example-analytics.test" not in csp(r), url
        assert "data-scripts='[]'" in r.data.decode() and 'data-sensitive="1"' in r.data.decode(), url


def test_reject_all_stops_tags_and_deletes_their_cookies(client, tracker):
    post(client, "/privacy-choices", {"action": "accept_all"})
    r = post(client, "/privacy-choices", {"action": "reject_all"})
    cookies = r.headers.getlist("Set-Cookie")
    assert any(c.startswith("privacy_choices=1.analytics-0.marketing-0.support-0") for c in cookies)
    assert any(c.startswith("_ex_id=;") for c in cookies)                # vendor cookie deleted right away
    page = client.get("/").data.decode()
    assert "cdn.example-analytics.test" not in csp(client.get("/"))
    assert '"_ex_id"' in page and '"ex_state"' in page                    # privacy.js clears them in the browser too


def test_gpc_header_overrides_consent_everywhere(client, tracker, app):
    post(client, "/privacy-choices", {"action": "accept_all"})
    r = client.get("/", headers={"Sec-GPC": "1"})
    page = r.data.decode()
    assert "cdn.example-analytics.test" not in csp(r)
    assert 'data-allowed=""' in page and 'data-server-gpc="1"' in page
    assert "data-gpc-status" in page and "Global Privacy Control signal detected and honored" in page
    assert re.search(r'data-gpc-status role="status">', page)            # visible status, not hidden
    with app.test_request_context("/", headers={"Sec-GPC": "1"}, environ_base={"HTTP_COOKIE": "privacy_choices=1.analytics-1.marketing-1.support-1"}):
        from flask import g
        from broker import privacy
        g.user = None
        assert privacy.server_event_allowed("marketing") is False and privacy.server_event_allowed("analytics") is False
        assert privacy.server_event_allowed("necessary") is True
    # accept with GPC on: still off
    r = post(client, "/privacy-choices", {"action": "accept_all"}, headers={"Sec-GPC": "1"})
    assert any(c.startswith("privacy_choices=1.analytics-0.marketing-0.support-0") for c in r.headers.getlist("Set-Cookie"))


def test_gpc_from_signed_in_person_opts_out_the_account(client, app, tracker):
    register_customer(client, app)
    client.get("/portal/", headers={"Sec-GPC": "1"})
    u = db(app, "SELECT privacy_opt_out, privacy_opt_out_source FROM users WHERE email='maria@test.io'", one=True)
    assert u["privacy_opt_out"] == 1 and u["privacy_opt_out_source"] == "gpc"
    assert db(app, "SELECT COUNT(*) FROM audit_log WHERE action='privacy_opt_out'", one=True)[0] == 1
    # Another browser without GPC: the account stays opted out, so nothing optional loads and no banner is shown.
    other = app.test_client()
    login(other, "maria@test.io", "Secret12345")
    page = other.get("/").data.decode()
    assert 'data-account-opt-out="1"' in page and "data-privacy-banner" not in page
    assert "cdn.example-analytics.test" not in csp(other.get("/"))
    # The person can explicitly opt back in (never while GPC is on).
    post(other, "/privacy-choices", {"action": "accept_all"})
    assert db(app, "SELECT privacy_opt_out FROM users WHERE email='maria@test.io'", one=True)[0] == 0


def test_js_reported_gpc_is_recorded(client, app):
    register_customer(client, app)
    r = post(client, "/privacy-choices", {"action": "gpc"})
    assert r.status_code == 204
    assert db(app, "SELECT privacy_opt_out FROM users WHERE email='maria@test.io'", one=True)[0] == 1


def test_choices_page_needs_no_account_and_footer_link_everywhere(client, app):
    page = client.get("/privacy-choices").data.decode()
    assert "Reject all" in page and "Accept all" in page and "ask for your email" in page
    assert "only strictly necessary" in page
    for url in ["/", "/login", "/about", "/missing-page"]:
        assert 'href="/privacy-choices">Your Privacy Choices</a>' in client.get(url).data.decode(), url
    register_customer(client, app)
    assert 'href="/privacy-choices">Your Privacy Choices</a>' in client.get("/portal/").data.decode()


def test_gpc_well_known_resource(client):
    r = client.get("/.well-known/gpc.json")
    assert r.status_code == 200 and r.get_json()["gpc"] is True


def test_inventory_matches_code(client):
    """Every browser storage key the JavaScript writes is disclosed on the privacy notice."""
    from broker import privacy
    names = {i["name"] for i in privacy.INVENTORY}
    js = "\n".join(p.read_text() for p in (ROOT / "static" / "js").glob("*.js"))
    keys = set(re.findall(r'localStorage\.(?:setItem|getItem)\("([\w-]+)"', js)) | set(re.findall(r'var KEY = "([\w-]+)"', js))
    assert keys and keys <= names, keys - names
    assert "session" in names and privacy.CHOICE_COOKIE in names
    page = client.get("/privacy").data.decode()
    assert 'id="inventory"' in page
    for name in names:
        assert str(escape(name)) in page, name


def test_no_personal_data_in_urls():
    """Booking and account flows never put names, emails, phones or answers in query strings."""
    for path in (ROOT / "views").glob("*.py"):
        src = path.read_text()
        for m in re.finditer(r"url_for\([^)]*\b(email|phone|first_name|last_name|comments|description|dob|date_of_birth|address|q)=", src):
            raise AssertionError(f"{path.name}: {m.group(0)}")
