"""Compliance features: Medicare disclaimer, Scope of Appointment, consent, privacy notice, record retention."""
import io

from test_app import (app, client, create_staff, db, first_open_slot, guest_book, last_email, login, logout,  # noqa: F401
                      post, register_customer)

DISCLAIMER_START = b"We do not offer every plan available in your area."


def set_counts(client, orgs="3", plans="25", sells_all=False):
    login(client, "admin@test.io", "Admin12345!")
    data = {"slot_minutes": "30", "min_notice_hours": "0", "max_days_ahead": "60", "timezone": "America/New_York",
            "allow_guest_booking": "1", "guest_link_days": "30", "medicare_disclaimer_enabled": "1",
            "tpmo_org_count": orgs, "tpmo_plan_count": plans}
    if sells_all:
        data["tpmo_sells_all"] = "1"
    for d in ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]:
        data.update({f"{d}_open_flag": "1", f"{d}_open": "09:00", f"{d}_close": "17:00"})
    post(client, "/admin/settings", data)
    logout(client)


def test_medicare_disclaimer_on_every_public_page_and_email(client, app):
    set_counts(client)
    expected = b"Currently we represent 3 organizations which offer 25 products in your area."
    for url in ["/", "/about", "/services", "/faq", "/contact", "/book", "/privacy"]:
        page = client.get(url).data
        assert DISCLAIMER_START in page and expected in page, url
        assert b"1-800-MEDICARE" in page and b"State Health Insurance Program" in page
        assert b"not connected with or endorsed by the U.S. government" in page
    register_customer(client, app)
    mail = last_email(app, "maria@test.io")
    assert "We do not offer every plan available in your area." in mail["body_text"]
    assert "We do not offer every plan" in mail["body_html"]


def test_disclaimer_variant_when_selling_for_all(client, app):
    set_counts(client, "4", "30", sells_all=True)
    page = client.get("/").data
    assert b"You can always contact Medicare.gov" in page and DISCLAIMER_START not in page


def test_admin_warned_until_compliance_settings_filled(client, app):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/staff/").data
    # One carrier with Medicare plans turned on: the disclaimer counts are filled in automatically
    assert b"organizations and plans you represent" not in page and b"license" in page.lower()
    assert b"Currently we represent 1 organization which offers 3 products in your area." in client.get("/").data
    # Without Medicare plans on, the admin must enter the counts
    post(client, "/admin/carrier", {"carrier_name": "MetroPlusHealth", "carrier_website": "https://metroplus.org",
                                    "carrier_phone": "866-496-6636", "offered_plans": ["essential"]})
    assert b"organizations and plans you represent" in client.get("/staff/").data


def test_medicare_booking_requires_scope_of_appointment(client, app):
    create_staff(client, app)
    register_customer(client, app)
    value, _ = first_open_slot(client)
    base = {"start": value, "appt_type": "phone", "topic": "Medicare"}
    r = post(client, "/portal/book", base)
    assert r.status_code == 400 and b"which types of products" in r.data
    r = post(client, "/portal/book", dict(base, soa_products=["pdp"]))
    assert r.status_code == 400 and b"Scope of Appointment" in r.data
    r = post(client, "/portal/book", dict(base, soa_products=["pdp", "bogus"], soa_agree="1"))
    assert r.status_code == 302
    appt = db(app, "SELECT * FROM appointments ORDER BY id DESC LIMIT 1", one=True)
    assert appt["soa_products"] == "pdp" and appt["soa_agreed_at"] and appt["contact_consent"]
    audit = db(app, "SELECT details FROM audit_log WHERE action='appointment_requested'", one=True)[0]
    assert "Scope of Appointment: pdp" in audit and "contact consent" in audit
    # Broker sees exactly what may be discussed
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    page = client.get(f"/staff/appointments/{appt['id']}").data
    assert b"Discuss only" in page and b"Stand-alone Medicare prescription drug plans" in page
    assert b"Medicare Advantage plans (Part C)" not in page


def test_non_medicare_booking_needs_no_scope(client, app):
    create_staff(client, app)
    register_customer(client, app)
    value, _ = first_open_slot(client)
    r = post(client, "/portal/book", {"start": value, "appt_type": "video", "topic": "Marketplace / ACA plan",
                                      "soa_products": ["ma"], "soa_agree": "1"})
    assert r.status_code == 302
    assert db(app, "SELECT soa_products FROM appointments", one=True)[0] == ""


def test_guest_medicare_booking_needs_scope(client, app):
    create_staff(client, app)
    assert guest_book(client, soa_products=[], soa_agree="").status_code == 400
    assert guest_book(client).status_code == 302


def test_privacy_notice_public_and_editable(client, app):
    page = client.get("/privacy").data
    assert b"Immigration documents are only needed for the people applying" in page
    assert b"do <strong>not</strong> sell your information" in page
    login(client, "admin@test.io", "Admin12345!")
    assert client.get("/admin/website/privacy").status_code == 200
    post(client, "/admin/website/privacy", {"title": "Privacy", "heading": "Our privacy promise", "intro": "x", "body": "Updated."})
    assert b"Our privacy promise" in client.get("/privacy").data
    logout(client)
    assert b"privacy notice" in client.get("/register").data and b"/privacy" in client.get("/register").data


def test_customer_removal_keeps_record_for_retention(client, app):
    create_staff(client, app)
    c = register_customer(client, app)
    post(client, "/portal/documents", {"category": "income", "files": [(io.BytesIO(b"%PDF w2"), "w2.pdf")]},
         content_type="multipart/form-data")
    doc = db(app, "SELECT * FROM documents WHERE customer_id=?", (c["id"],), one=True)
    post(client, f"/portal/documents/{doc['id']}/delete", {})
    assert b"w2.pdf" not in client.get("/portal/documents").data
    assert client.get(f"/portal/documents/{doc['id']}/file").status_code == 403
    row = db(app, "SELECT * FROM documents WHERE id=?", (doc["id"],), one=True)
    assert row and row["removed_at"]
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    page = client.get(f"/staff/customers/{c['id']}").data
    assert b"w2.pdf" in page and b"Removed by customer" in page
    assert client.get(f"/portal/documents/{doc['id']}/file").status_code == 200


def test_old_overstated_claim_is_replaced(tmp_path):
    import json, sqlite3
    from broker import create_app
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    create_app(dict(base))
    conn = sqlite3.connect(tmp_path / "broker.db")
    content = json.loads(conn.execute("SELECT content FROM pages WHERE slug='home'").fetchone()[0])
    content["highlights"][1] = {"title": "Every major carrier", "text": "We compare plans side by side so you see the full picture."}
    conn.execute("UPDATE pages SET content=? WHERE slug='home'", (json.dumps(content),)); conn.commit(); conn.close()
    app2 = create_app(dict(base))
    page = app2.test_client().get("/").data
    assert b"Every major carrier" not in page and b"Several insurance companies" not in page
    assert b"One health plan, known in depth" in page and b"Free expert guidance" not in page


def test_single_carrier_wording_only_replaces_unedited_text(tmp_path):
    import json, sqlite3
    from broker import create_app
    from broker.db import DEFAULT_PAGES
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    create_app(dict(base))
    conn = sqlite3.connect(tmp_path / "broker.db")
    old_items = [{"title": "Individual & Family Plans", "text": "ACA Marketplace plans, subsidies and special enrollment periods."},
                 {"title": "Medicare", "text": "Medicare Advantage, Supplement (Medigap) and Part D prescription plans."},
                 {"title": "Medicaid & CHIP", "text": "Eligibility checks and application assistance for low-cost coverage."},
                 {"title": "Small Business Group Plans", "text": "Affordable group health, dental and vision for your employees."},
                 {"title": "Dental & Vision", "text": "Stand-alone dental and vision plans for individuals and families."},
                 {"title": "Short-Term & Supplemental", "text": "Accident, critical illness and short-term medical options."}]
    services = dict(DEFAULT_PAGES["services"]["content"], items=old_items)
    faq = dict(DEFAULT_PAGES["faq"]["content"], intro="Our own edited intro", items=[{"q": "Custom?", "a": "Kept."}])
    conn.execute("UPDATE pages SET content=? WHERE slug='services'", (json.dumps(services),))
    conn.execute("UPDATE pages SET content=? WHERE slug='faq'", (json.dumps(faq),))
    conn.commit(); conn.close()
    c = create_app(dict(base)).test_client()
    page = c.get("/services").data
    assert b"Medigap" not in page and b"Check your eligibility" in page          # untouched default: replaced
    page = c.get("/faq").data
    assert b"Custom?" in page and b"Our own edited intro" in page                   # admin edits: kept
