"""Single carrier (MetroPlusHealth): plan catalogue, booking topics, disclosures, enrollment by plan."""
import csv
import io
import zipfile

from broker import backup as bk
from test_app import (app, client, create_staff, db, first_open_slot, login, logout, post,  # noqa: F401
                      register_customer)

CARRIER = {"carrier_name": "MetroPlusHealth", "carrier_website": "https://metroplus.org", "carrier_phone": "866-496-6636"}


def test_website_shows_only_offered_metroplus_plans_with_disclosure(client):
    services = client.get("/services").data.decode()
    assert "MetroPlusHealth plans we offer" in services
    for name in ["Essential Plan", "Child Health Plus", "MetroPlus Platinum Plan (HMO)", "MetroPlus UltraCare (HMO D-SNP)"]:
        assert name in services
    assert "GoldCare Plan" not in services and "Medigap" not in services        # not turned on / not offered
    assert "We are not MetroPlusHealth" in services and "1-855-355-5777" in services
    home = client.get("/").data.decode()
    assert "We enroll New Yorkers in MetroPlusHealth plans" in home
    assert "We are not MetroPlusHealth" in client.get("/faq").data.decode()     # footer on every page
    assert "Which insurance company do you work with?" in client.get("/faq").data.decode()


def test_admin_turns_plans_on_and_off(client, app):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/admin/carrier").data.decode()
    assert page.count('name="offered_plans"') == 12 and "Carrier &amp; plans" in page
    post(client, "/admin/carrier", dict(CARRIER, offered_plans=["essential", "goldcare", "bogus"]))
    services = client.get("/services").data.decode()
    assert "GoldCare Plan" in services and "Child Health Plus" not in services
    row = db(app, "SELECT details FROM audit_log WHERE action='carrier_plans_updated'", one=True)
    assert "Added: GoldCare Plan" in row["details"] and "Removed:" in row["details"]
    # Validation: at least one plan, https website
    post(client, "/admin/carrier", dict(CARRIER, offered_plans=[]))
    post(client, "/admin/carrier", dict(CARRIER, carrier_website="javascript:alert(1)", offered_plans=["essential"]))
    with app.app_context():
        from broker.core import get_settings
        s = get_settings()
    assert s["offered_plans"] == ["essential", "goldcare"] and s["carrier_website"] == "https://metroplus.org"
    logout(client)
    create_staff(client, app)
    login(client, "broker@test.io", "Broker12345")
    assert client.get("/admin/carrier").status_code in (302, 403, 404)       # admins only


def test_booking_topics_and_medicare_scope(client, app):
    register_customer(client, app)
    page = client.get("/portal/book?topic=Essential%20Plan").data.decode()
    assert "<option selected>Essential Plan</option>" in page
    assert "MetroPlus Advantage Plan (HMO D-SNP)" in page and "Medicare: help choosing a plan" in page
    assert "data-medicare-topics=" in page
    value, _ = first_open_slot(client)
    # A MetroPlus Medicare plan needs a Scope of Appointment
    r = post(client, "/portal/book", {"start": value, "appt_type": "phone", "topic": "MetroPlus Platinum Plan (HMO)"})
    assert r.status_code == 400 and b"which types of products" in r.data
    r = post(client, "/portal/book", {"start": value, "appt_type": "phone", "topic": "MetroPlus Platinum Plan (HMO)",
                                      "soa_products": ["ma"], "soa_agree": "1"})
    assert r.status_code == 302
    appt = db(app, "SELECT topic, plan_key, soa_products FROM appointments ORDER BY id DESC", one=True)
    assert appt["plan_key"] == "mp_platinum" and appt["soa_products"] == "ma"
    # Free text that isn't on the form is stored as "Other"
    value2 = first_open_slot(client)[1][1]["value"]
    post(client, "/portal/book", {"start": value2, "appt_type": "video", "topic": "<b>anything</b>"})
    assert db(app, "SELECT topic FROM appointments ORDER BY id DESC", one=True)[0] == "Other"


def test_enrollment_records_plan_everywhere(client, app):
    create_staff(client, app)
    maria = register_customer(client, app)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    page = client.get(f"/staff/customers/{maria['id']}").data.decode()
    assert 'name="enrolled_plan"' in page and "Essential Plan" in page
    post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "enrolled",
                                                     "enrolled_at": "", "enrolled_plan": "essential"})
    row = db(app, "SELECT enrollment_status, enrolled_plan FROM users WHERE id=?", (maria["id"],), one=True)
    assert tuple(row) == ("enrolled", "essential")
    audit = db(app, "SELECT details FROM audit_log WHERE action='enrollment_status_changed' ORDER BY id DESC", one=True)
    assert "plan none → Essential Plan" in audit["details"]
    listing = client.get("/staff/customers?plan=essential").data.decode()
    assert "Maria" in listing and "Essential Plan" in listing
    assert "Maria" not in client.get("/staff/customers?plan=chp").data.decode()
    # Unknown plan refused
    post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "enrolled",
                                                     "enrolled_plan": "made_up"})
    assert db(app, "SELECT enrolled_plan FROM users WHERE id=?", (maria["id"],), one=True)[0] == "essential"
    # Not Enrolled clears the plan
    post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "processing",
                                                     "enrolled_plan": "essential"})
    assert db(app, "SELECT enrolled_plan FROM users WHERE id=?", (maria["id"],), one=True)[0] == "essential"
    post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "enrolled",
                                                     "enrolled_plan": "essential"})
    logout(client)
    # Customer sees their plan and how to reach member services
    login(client, "maria@test.io", "Secret12345")
    page = client.get("/portal/").data.decode()
    assert "Your plan" in page and "Essential Plan" in page and "866-496-6636" in page
    logout(client)
    # Dashboard chart and backup CSV include the plan
    login(client, "admin@test.io", "Admin12345!")
    assert "Enrolled by MetroPlusHealth plan" in client.get("/staff/").data.decode()
    with app.test_request_context():
        from flask import g
        g.user = None
        name = bk.create_backup("manual", include_documents=False)["name"]
        path = bk.backup_path(name)
    with zipfile.ZipFile(path) as zf:
        rows = list(csv.DictReader(io.StringIO(zf.read("customers.csv").decode())))
    maria_row = next(r for r in rows if r["email"] == "maria@test.io")
    assert maria_row["enrolled_plan"] == "essential" and maria_row["enrolled_plan_name"] == "Essential Plan"


def test_ny_address_document_type(client, app):
    register_customer(client, app)
    page = client.get("/portal/documents").data.decode()
    assert "Proof of New York address" in page
