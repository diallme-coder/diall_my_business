"""Marketing rules: no unprovable claims, no implied government connection, no incentives, compliance review."""
import re

import pytest

from broker.marketing import check_text
from test_app import app, client, create_staff, db, login, logout, post  # noqa: F401

PUBLIC_PAGES = ["/", "/about", "/services", "/faq", "/contact", "/book", "/privacy"]


@pytest.mark.parametrize("text, flagged", [
    ("We are the best broker in Queens", True),
    ("Rated #1 by customers", True),
    ("We offer every plan in New York", True),
    ("Compare all carriers side by side", True),
    ("Enroll today and get a $50 gift card", True),
    ("Free lunch for everyone who enrolls", True),
    ("We are a CMS partner", True),
    ("Medicare-approved agency", True),
    ("We guarantee you'll be approved", True),
    ("Lowest prices in the city", True),
    ("Book a free consultation with a licensed agent", False),
    ("Please contact Medicare.gov to get information on all of your options.", False),
    ("We are not connected with or endorsed by the U.S. government.", False),
    ("Best regards,\nMaria", False),
])
def test_checker_flags_risky_wording(text, flagged):
    high = [i for i in check_text(text) if i["level"] == "high"]
    assert bool(high) is flagged, (text, high)


def test_public_site_has_no_risky_claims(client):
    for url in PUBLIC_PAGES:
        html = client.get(url).data.decode()
        text = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S)
        high = [i for i in check_text(text) if i["level"] == "high"]
        assert not high, (url, high)
        for phrase in ["every major carrier", "top carriers", "family-owned", "over 15 years", "right plan",
                       "the right coverage", "Open Enrollment runs every fall"]:
            assert phrase.lower() not in text.lower(), (url, phrase)


def test_nysoh_name_only_as_referral_with_non_connection(client):
    for url in ["/services", "/faq"]:
        text = client.get(url).data.decode()
        assert "We are not connected with" in text
    services = client.get("/services").data.decode()
    assert "through NY State of Health" not in services and "through the state marketplace" in services


def test_default_text_needs_review_and_review_is_recorded(client, app):
    login(client, "admin@test.io", "Admin12345!")
    dash = client.get("/staff/").data.decode()
    assert "not been reviewed by your compliance contact or attorney" in dash
    page = client.get("/admin/marketing-review").data.decode()
    assert "Not reviewed yet" in page and "Website page: Home" in page and "Plan list and carrier disclosure" in page
    keys = re.findall(r'name="items" value="([^"]+)"', page)
    assert "page:home" in keys and "plans" in keys and "branding" in keys and any(k.startswith("email:") for k in keys)
    # A reviewer name is required
    post(client, "/admin/marketing-review", {"items": keys})
    assert "Not reviewed yet" in client.get("/admin/marketing-review").data.decode()
    post(client, "/admin/marketing-review", {"items": keys + ["page:nope"], "reviewer": "Jane Smith, Esq.", "note": "OK"})
    page = client.get("/admin/marketing-review").data.decode()
    assert "Not reviewed yet" not in page and "Jane Smith, Esq." in page
    assert "not been reviewed by your compliance contact" not in client.get("/staff/").data.decode()
    row = db(app, "SELECT details FROM audit_log WHERE action='marketing_reviewed'", one=True)
    assert "Jane Smith, Esq." in row["details"]

    # Editing a page makes it need a new review and warns about risky wording
    r = post(client, "/admin/website/about", {"title": "About Us", "heading": "About", "intro": "We are the #1 agency",
                                              "body": "Get a free gift when you enroll!"}, follow_redirects=True)
    html = r.data.decode()
    assert "Check this wording before it goes live" in html and "needs review" in html
    page = client.get("/admin/marketing-review").data.decode()
    assert "Changed since review" in page and "Gifts or incentives" in page
    # Saving without changes does not reset the review
    post(client, "/admin/carrier", {"carrier_name": "MetroPlusHealth", "carrier_website": "https://metroplus.org",
                                    "carrier_phone": "866-496-6636",
                                    "offered_plans": ["essential", "marketplace", "chp", "medicaid", "mp_advantage",
                                                      "mp_platinum", "mp_ultracare"]})
    assert db(app, "SELECT needs_review FROM marketing_reviews WHERE item='plans'", one=True)[0] == 0


def test_marketing_review_is_admin_only(client, app):
    create_staff(client, app, perms=("appointments", "customers", "cms"))
    login(client, "broker@test.io", "Broker12345")
    assert client.get("/admin/marketing-review").status_code in (302, 403, 404)
    # Staff with website permission still trigger a review when they edit a page
    post(client, "/admin/website/faq", {"title": "FAQ", "heading": "Questions", "intro": "Changed",
                                        "items-0-q": "Q", "items-0-a": "A"})
    assert db(app, "SELECT changed_by FROM marketing_reviews WHERE item='page:faq'", one=True)[0] == "broker@test.io"


def test_old_tagline_is_updated_only_if_never_changed(tmp_path):
    import json, sqlite3
    from broker import create_app
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    create_app(dict(base))
    conn = sqlite3.connect(tmp_path / "broker.db")
    conn.execute("UPDATE settings SET value=? WHERE key='tagline'", (json.dumps("Clear answers. The right coverage. No pressure."),))
    conn.execute("UPDATE settings SET value=? WHERE key='footer_text'", (json.dumps("Our own footer"),))
    conn.commit(); conn.close()
    c = create_app(dict(base)).test_client()
    page = c.get("/").data.decode()
    assert "Honest help" in page and "The right coverage" not in page and "Our own footer" in page


def test_old_default_company_name_becomes_b2bhealth(tmp_path):
    import json, sqlite3
    from broker import create_app
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    c = create_app(dict(base)).test_client()
    assert b"B2bhealth Insurance Brokers" in c.get("/").data and b"Harbor" not in c.get("/").data
    conn = sqlite3.connect(tmp_path / "broker.db")
    conn.execute("UPDATE settings SET value=? WHERE key='agency_name'", (json.dumps("Harbor Health Insurance Brokers"),))
    conn.commit(); conn.close()
    c = create_app(dict(base)).test_client()
    page = c.get("/").data
    assert b"B2bhealth Insurance Brokers" in page and b"Harbor" not in page
    conn = sqlite3.connect(tmp_path / "broker.db")
    assert conn.execute("SELECT needs_review FROM marketing_reviews WHERE item='branding'").fetchone()[0] == 1
    conn.execute("UPDATE settings SET value=? WHERE key='agency_name'", (json.dumps("My Own Agency"),))
    conn.commit(); conn.close()
    assert b"My Own Agency" in create_app(dict(base)).test_client().get("/").data      # a custom name is kept
