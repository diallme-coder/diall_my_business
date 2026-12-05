"""End-to-end tests of every workflow. Run with: python -m pytest -q"""
import io
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from broker import create_app
from broker.db import query


@pytest.fixture()
def app(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "test", "MAIL_MODE": "console",
                      "ADMIN_EMAIL": "admin@test.io", "ADMIN_PASSWORD": "Admin12345!", "ENABLE_SCHEDULER": False,
                      "PUBLIC_BASE_URL": "http://localhost"})
    with app.app_context():
        from broker.db import execute
        execute("UPDATE users SET must_change_password=0 WHERE email='admin@test.io'")
    return app


def test_bootstrap_admin_must_change_password(tmp_path):
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False,
                      "ADMIN_EMAIL": "boss@test.io", "ADMIN_PASSWORD": "Start12345x"})
    c = app.test_client()
    login(c, "boss@test.io", "Start12345x")
    r = c.get("/staff/")
    assert r.status_code == 302 and "/account/password" in r.headers["Location"]


@pytest.fixture()
def client(app):
    return app.test_client()


def token(client):
    with client.session_transaction() as s:
        if "csrf" not in s:
            s["csrf"] = "t" * 40
        return s["csrf"]


def post(client, url, data=None, **kw):
    data = dict(data or {})
    data["csrf_token"] = token(client)
    return client.post(url, data=data, **kw)


def login(client, email, password):
    client.get("/login")
    return post(client, "/login", {"email": email, "password": password})


def logout(client):
    post(client, "/logout")


def db(app, sql, args=(), one=False):
    with app.app_context():
        return query(sql, args, one=one)


def run(app, fn, *args, **kwargs):
    with app.test_request_context():
        from flask import g
        g.user = None
        return fn(*args, **kwargs)


def last_email(app, to):
    return db(app, "SELECT * FROM email_log WHERE to_email=? ORDER BY id DESC LIMIT 1", (to,), one=True)


def delivered_link(app, to, kind):
    """One-time links are only in the delivered email (the email log hides them)."""
    msg = [m for m in app.extensions.get("outbox", []) if m["to"] == to][-1]
    return re.search(rf"/{kind}/[\w-]+", msg["text"]).group(0)


def register_customer(client, app, email="maria@test.io", verify=True):
    client.get("/register")
    r = post(client, "/register", {"first_name": "Maria", "last_name": "Lopez", "email": email, "phone": "5550101",
                                   "password": "Secret12345", "confirm_password": "Secret12345", "consent": "1"})
    assert r.status_code == 302
    if verify:
        mail = last_email(app, email)
        assert mail["template_key"] == "verify_email"
        link = delivered_link(app, email, "verify-email")
        client.get(link)
    return db(app, "SELECT * FROM users WHERE email=?", (email,), one=True)


def create_staff(client, app, email="broker@test.io", perms=("appointments", "customers", "documents", "email")):
    login(client, "admin@test.io", "Admin12345!")
    r = post(client, "/admin/users/new", {"first_name": "David", "last_name": "Chen", "email": email, "role": "staff",
                                          "permissions": list(perms), "setup": "password", "password": "Broker12345"})
    assert r.status_code == 302, r.data
    logout(client)
    return db(app, "SELECT * FROM users WHERE email=?", (email,), one=True)


def first_open_slot(client):
    for i in range(1, 20):
        d = (datetime.now(timezone.utc) + timedelta(days=i)).date().isoformat()
        slots = client.get(f"/api/slots?date={d}").get_json()["slots"]
        if slots:
            return slots[0]["value"], slots
    raise AssertionError("no slots")


def book(client, appt_type="video"):
    value, _ = first_open_slot(client)
    r = post(client, "/portal/book", {"start": value, "appt_type": appt_type, "topic": "Medicare", "comments": "Hello",
                                      "soa_products": ["ma", "pdp"], "soa_agree": "1"})
    assert r.status_code == 302, r.data
    return int(r.headers["Location"].rsplit("/", 1)[-1]), value


# ---------------------------------------------------------------------------
def test_public_pages_and_health(client):
    for url in ["/", "/about", "/services", "/faq", "/contact", "/book", "/login", "/register", "/forgot-password"]:
        assert client.get(url).status_code == 200, url
    assert client.get("/missing").status_code == 404


def test_csrf_required(client):
    client.get("/login")
    assert client.post("/login", data={"email": "x", "password": "y"}).status_code == 400


def test_registration_verification_and_booking_gate(client, app):
    register_customer(client, app, verify=False)
    r = client.get("/portal/book")
    assert r.status_code == 302 and "/verify-email" in r.headers["Location"]
    mail = last_email(app, "maria@test.io")
    client.get(delivered_link(app, "maria@test.io", "verify-email"))
    assert client.get("/portal/book").status_code == 200
    assert db(app, "SELECT email_verified FROM users WHERE email='maria@test.io'", one=True)[0] == 1


def test_full_appointment_lifecycle(client, app):
    staff = create_staff(client, app)
    customer = register_customer(client, app)
    appt_id, value = book(client, "video")
    a = db(app, "SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)
    assert a["status"] == "pending" and a["start_at"] == value
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_requested"
    assert db(app, "SELECT COUNT(*) FROM notifications WHERE user_id=?", (staff["id"],), one=True)[0] >= 1
    # Same slot can't be double-booked by the same customer
    r = post(client, "/portal/book", {"start": value, "appt_type": "phone"})
    assert r.status_code == 400
    assert client.get("/portal/").status_code == 200
    assert client.get(f"/portal/appointments/{appt_id}").status_code == 200
    logout(client)

    login(client, "broker@test.io", "Broker12345")
    assert client.get("/staff/").status_code == 200
    assert client.get(f"/staff/appointments/{appt_id}").status_code == 200
    r = post(client, f"/staff/appointments/{appt_id}/action",
             {"action": "approve", "broker_id": staff["id"], "meeting_link": "https://meet.example.com/abc", "message": "See you!"})
    assert r.status_code == 302
    a = db(app, "SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)
    assert a["status"] == "confirmed" and a["broker_id"] == staff["id"]
    mail = last_email(app, "maria@test.io")
    assert mail["template_key"] == "appointment_confirmed" and "meet.example.com" in mail["body_text"]

    # Reschedule to tomorrow 15:00 local
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d") + "T15:00"
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "reschedule", "new_start": tomorrow, "broker_id": staff["id"]})
    a2 = db(app, "SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)
    assert a2["start_at"] != a["start_at"]
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_rescheduled"

    # Notes, manual reminder, completion
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "note", "note": "Discussed silver plans"})
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "remind"})
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_reminder"
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "complete", "note": "Enrolled"})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "completed"
    assert db(app, "SELECT COUNT(*) FROM appointment_notes WHERE appointment_id=?", (appt_id,), one=True)[0] == 2
    actions = {r["action"] for r in db(app, "SELECT action FROM audit_log")}
    assert {"appointment_requested", "appointment_approved", "appointment_rescheduled", "appointment_completed",
            "consultation_note_added", "email_sent", "login"} <= actions


def test_reject_and_customer_cancel(client, app):
    create_staff(client, app)
    register_customer(client, app)
    appt1, _ = book(client)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt1}/action", {"action": "reject", "message": "Fully booked"})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt1,), one=True)[0] == "rejected"
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_rejected"
    logout(client)
    login(client, "maria@test.io", "Secret12345")
    appt2, _ = book(client, "phone")
    post(client, f"/portal/appointments/{appt2}/cancel", {"reason": "Found coverage"})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt2,), one=True)[0] == "cancelled"
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_cancelled"


def test_reminders_sent_once(client, app):
    staff = create_staff(client, app)
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": staff["id"]})
    soon = (datetime.now(timezone.utc) + timedelta(hours=20)).strftime("%Y-%m-%d %H:%M:%S")
    with app.app_context():
        from broker.db import execute
        execute("UPDATE appointments SET start_at=?, end_at=? WHERE id=?", (soon, soon, appt_id))
    from broker.appointments import send_due_reminders
    assert run(app, send_due_reminders) == 1
    assert run(app, send_due_reminders) == 0
    assert last_email(app, "maria@test.io")["template_key"] == "appointment_reminder"


def test_documents_upload_access_and_audit(client, app):
    create_staff(client, app)
    customer = register_customer(client, app)
    r = post(client, "/portal/documents", {"category": "income",
                                           "files": [(io.BytesIO(b"%PDF-1.4 test"), "w2.pdf"), (io.BytesIO(b"MZ"), "virus.exe")]},
             content_type="multipart/form-data")
    assert r.status_code == 302
    docs = db(app, "SELECT * FROM documents WHERE customer_id=?", (customer["id"],))
    assert len(docs) == 1 and docs[0]["original_name"] == "w2.pdf"
    assert client.get(f"/portal/documents/{docs[0]['id']}/file").status_code == 200
    logout(client)
    # Another customer cannot read it
    register_customer(client, app, email="other@test.io")
    assert client.get(f"/portal/documents/{docs[0]['id']}/file").status_code == 403
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    assert client.get(f"/portal/documents/{docs[0]['id']}/file").status_code == 200
    assert client.get(f"/staff/customers/{customer['id']}").status_code == 200
    viewed = db(app, "SELECT * FROM audit_log WHERE action='document_viewed'", one=True)
    assert viewed and viewed["username"] == "broker@test.io" and viewed["ip_address"]


def test_staff_email_missing_documents(client, app):
    create_staff(client, app)
    customer = register_customer(client, app)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    page = client.get(f"/staff/customers/{customer['id']}/email?template=missing_documents")
    assert page.status_code == 200 and b"Documents needed" in page.data
    post(client, f"/staff/customers/{customer['id']}/email", {
        "template": "missing_documents", "subject": "Documents needed", "missing": ["government_id", "income"],
        "body": "Hi Maria,\n\nPlease send:\n\n{{missing_documents}}\n\nThanks"})
    mail = last_email(app, "maria@test.io")
    assert "- Government ID" in mail["body_text"] and "- Income verification" in mail["body_text"]
    assert "<ul" in mail["body_html"]
    # follow-up template renders
    assert client.get(f"/staff/customers/{customer['id']}/email?template=follow_up").status_code == 200


def test_permissions_enforced(client, app):
    create_staff(client, app, perms=("appointments",))
    login(client, "broker@test.io", "Broker12345")
    assert client.get("/staff/appointments").status_code == 200
    assert client.get("/staff/customers").status_code == 403
    assert client.get("/admin/audit").status_code == 403
    assert client.get("/admin/users").status_code == 403
    assert client.get("/admin/website").status_code == 403
    assert client.get("/admin/settings").status_code == 403
    logout(client)
    register_customer(client, app)
    assert client.get("/staff/").status_code == 403
    assert client.get("/admin/users").status_code == 403


def test_admin_user_management(client, app):
    staff = create_staff(client, app)
    login(client, "admin@test.io", "Admin12345!")
    # Change permissions
    post(client, f"/admin/users/{staff['id']}", {"action": "save", "first_name": "David", "last_name": "Chen",
                                                 "email": "broker@test.io", "role": "staff", "permissions": ["audit"]})
    assert db(app, "SELECT permissions FROM users WHERE id=?", (staff["id"],), one=True)[0] == "audit"
    # Disable -> cannot sign in
    post(client, f"/admin/users/{staff['id']}", {"action": "disable"})
    logout(client)
    r = login(client, "broker@test.io", "Broker12345")
    assert r.status_code == 403
    login(client, "admin@test.io", "Admin12345!")
    post(client, f"/admin/users/{staff['id']}", {"action": "enable"})
    # Temporary password forces change
    r = post(client, f"/admin/users/{staff['id']}", {"action": "reset_temp"}, follow_redirects=True)
    temp = re.search(rb"Temporary password for broker@test.io: (\S+) ", r.data).group(1).decode()
    logout(client)
    r = login(client, "broker@test.io", temp)
    r = client.get("/staff/")
    assert r.status_code == 302 and "/account/password" in r.headers["Location"]
    post(client, "/account/password", {"current_password": temp, "password": "Newpass12345", "confirm_password": "Newpass12345"})
    assert client.get("/staff/").status_code == 200
    # Account setup email path
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    post(client, "/admin/users/new", {"first_name": "Ana", "last_name": "Ruiz", "email": "ana@test.io", "role": "staff",
                                      "permissions": ["appointments"], "setup": "email"})
    assert last_email(app, "ana@test.io")["template_key"] == "account_setup"
    assert client.get("/admin/users").status_code == 200


def test_disabling_ends_active_session(client, app):
    create_staff(client, app)
    customer = register_customer(client, app)
    assert client.get("/portal/").status_code == 200
    admin = app.test_client()
    login(admin, "admin@test.io", "Admin12345!")
    post(admin, f"/admin/users/{customer['id']}", {"action": "disable"})
    assert client.get("/portal/").status_code == 302


def test_password_reset_and_lockout(client, app):
    register_customer(client, app)
    logout(client)
    client.get("/forgot-password")
    post(client, "/forgot-password", {"email": "maria@test.io"})
    link = delivered_link(app, "maria@test.io", "reset-password")
    post(client, link, {"password": "Changed12345", "confirm_password": "Changed12345"})
    assert login(client, "maria@test.io", "Changed12345").status_code == 302
    logout(client)
    # Link is single-use
    assert client.get(link).status_code == 302
    for _ in range(5):
        assert login(client, "maria@test.io", "wrong").status_code == 401
    assert login(client, "maria@test.io", "Changed12345").status_code == 429


def test_audit_log_and_export(client, app):
    login(client, "admin@test.io", "Admin12345!")
    r = client.get("/admin/audit?category=auth")
    assert r.status_code == 200 and b"admin@test.io" in r.data
    csv = client.get("/admin/audit/export.csv")
    assert csv.status_code == 200 and csv.data.startswith(b"Username,Role,Date,Time,IP address,Action")
    row = db(app, "SELECT * FROM audit_log WHERE action='login'", one=True)
    assert row["username"] == "admin@test.io" and row["ip_address"] and row["created_at"]
    assert client.get("/admin/emails").status_code == 200


def test_cms_branding_and_templates(client, app):
    login(client, "admin@test.io", "Admin12345!")
    for slug in ["home", "about", "services", "contact", "faq", "booking"]:
        assert client.get(f"/admin/website/{slug}").status_code == 200
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 40
    post(client, "/admin/website/home", {
        "title": "Home", "hero_title": "Brand new headline", "hero_subtitle": "Sub", "cta_text": "Go",
        "highlights-0-title": "Fast", "highlights-0-text": "Quick", "highlights-3-title": "Free", "highlights-3-text": "No cost",
        "body": "## Hello\n- one\n<script>alert(1)</script>", "hero_image": (io.BytesIO(png), "hero.png")},
        content_type="multipart/form-data")
    home = client.get("/").data
    assert b"Brand new headline" in home and b"Free" in home
    assert b"<script>alert(1)" not in home and b"&lt;script&gt;" in home
    assert b"/media/home-" in home
    post(client, "/admin/website/faq", {"title": "FAQ", "heading": "Questions", "intro": "",
                                        "items-0-q": "Is it free?", "items-0-a": "Yes."})
    assert b"Is it free?" in client.get("/faq").data
    post(client, "/admin/branding", {"agency_name": "Sunrise Health", "theme": "premium_insurance",
                                     "accent_color_custom": "1", "accent_color": "#ff0000", "primary_color": "#123456",
                                     "contact_phone": "(555) 999-0000", "logo": (io.BytesIO(png), "logo.png")},
         content_type="multipart/form-data")
    page = client.get("/").data
    assert b"Sunrise Health" in page and b"--accent: #ff0000" in page and b"--primary: #1c2742" in page
    assert b"(555) 999-0000" in page and b"/media/logo-" in page
    media = re.search(rb"/media/logo-[\w]+\.png", page).group(0).decode()
    assert client.get(media).status_code == 200
    for theme in ["corporate_blue", "modern_medical", "professional_green"]:
        post(client, "/admin/branding", {"agency_name": "Sunrise Health", "theme": theme})
        assert client.get("/").status_code == 200
    # Email templates
    assert client.get("/admin/email-templates").status_code == 200
    post(client, "/admin/email-templates/follow_up", {"subject": "Checking in", "body": "Hi {{first_name}}", "staff_can_send": "1"})
    assert db(app, "SELECT subject FROM email_templates WHERE key='follow_up'", one=True)[0] == "Checking in"
    # Settings: close Saturdays, change slot length
    data = {"slot_minutes": "45", "min_notice_hours": "2", "max_days_ahead": "30", "timezone": "America/Chicago",
            "closed_dates": "2030-01-01"}
    for d in ["mon", "tue", "wed", "thu", "fri"]:
        data.update({f"{d}_open_flag": "1", f"{d}_open": "08:00", f"{d}_close": "16:00"})
    post(client, "/admin/settings", data)
    with app.test_request_context():
        from broker.core import get_settings
        s = get_settings()
    assert s["slot_minutes"] == 45 and s["business_hours"]["sat"] is None and s["timezone"] == "America/Chicago"
    actions = {r["action"] for r in db(app, "SELECT action FROM audit_log WHERE category='cms'")}
    assert {"cms_page_updated", "branding_updated", "theme_changed", "email_template_updated", "settings_updated"} <= actions


def test_slot_capacity(client, app):
    create_staff(client, app)   # one broker = capacity 1
    register_customer(client, app)
    value, _ = first_open_slot(client)
    post(client, "/portal/book", {"start": value, "appt_type": "phone"})
    logout(client)
    register_customer(client, app, email="second@test.io")
    r = post(client, "/portal/book", {"start": value, "appt_type": "phone"})
    assert r.status_code == 400  # slot full


def test_calendar_sync_with_mocked_google(client, app, monkeypatch):
    from broker import calendar_sync
    calls = []

    def fake_http(method, url, data=None, headers=None, form=False):
        calls.append((method, url))
        return {"id": "evt123"} if method == "POST" else {}

    monkeypatch.setattr(calendar_sync, "_http", fake_http)
    app.config.update(GOOGLE_CLIENT_ID="cid", GOOGLE_CLIENT_SECRET="secret")
    staff = create_staff(client, app)
    with app.app_context():
        from broker.db import execute
        execute("INSERT INTO calendar_connections(user_id, provider, account_email, access_token, refresh_token, expires_at, created_at)"
                " VALUES (?,?,?,?,?,?,?)", (staff["id"], "google", "d@gmail.com", "tok", "ref", "2999-01-01 00:00:00", "2026-01-01 00:00:00"))
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    assert b"Connected" in client.get("/staff/calendar").data
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": staff["id"]})
    assert ("POST", "https://www.googleapis.com/calendar/v3/calendars/primary/events") in calls
    assert db(app, "SELECT google_event_id FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "evt123"
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "cancel", "message": "Sick"})
    assert calls[-1][0] == "DELETE" and calls[-1][1].endswith("/evt123")
    # OAuth connect redirects to Google with a state
    r = post(client, "/staff/calendar/connect/google")
    assert r.status_code == 302 and r.headers["Location"].startswith("https://accounts.google.com/")


def test_every_portal_page_renders(client, app):
    staff = create_staff(client, app)
    customer = register_customer(client, app)
    appt_id, _ = book(client)
    for url in ["/portal/", "/portal/book", "/portal/appointments", f"/portal/appointments/{appt_id}", "/portal/documents",
                "/account", "/account/password", "/notifications", "/verify-email"]:
        assert client.get(url).status_code == 200, url
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    for url in ["/staff/", "/staff/appointments", "/staff/appointments?scope=all&status=pending", f"/staff/appointments/{appt_id}",
                "/staff/customers", f"/staff/customers/{customer['id']}", f"/staff/customers/{customer['id']}/email",
                "/staff/calendar", "/admin/users", "/admin/users/new", f"/admin/users/{staff['id']}",
                f"/admin/users/{customer['id']}", "/admin/audit", "/admin/emails", "/admin/emails/1", "/admin/website",
                "/admin/branding", "/admin/settings", "/admin/email-templates", "/admin/email-templates/appointment_confirmed",
                "/account", "/notifications"]:
        assert client.get(url).status_code == 200, url


def test_bootstrap_promotes_existing_customer_when_no_admin(tmp_path):
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    app = create_app(dict(base))   # no ADMIN_PASSWORD yet -> no admin
    c = app.test_client()
    register_customer(c, app, email="boss@test.io")
    assert db(app, "SELECT role FROM users WHERE email='boss@test.io'", one=True)[0] == "customer"
    app2 = create_app(dict(base, ADMIN_EMAIL="Boss@test.io", ADMIN_PASSWORD="Start12345x"))
    row = db(app2, "SELECT * FROM users WHERE email='boss@test.io'", one=True)
    assert row["role"] == "admin" and row["must_change_password"] == 1
    c2 = app2.test_client()
    assert login(c2, "boss@test.io", "Secret12345").status_code == 401   # old self-chosen password no longer works
    login(c2, "boss@test.io", "Start12345x")
    post(c2, "/account/password", {"current_password": "Start12345x", "password": "Mine12345xyz",
                                   "confirm_password": "Mine12345xyz"})
    assert c2.get("/admin/users").status_code == 200
    # Restarting again does not touch an existing admin
    create_app(dict(base, ADMIN_EMAIL="boss@test.io", ADMIN_PASSWORD="Start12345x"))
    assert login(app2.test_client(), "boss@test.io", "Mine12345xyz").status_code == 302


# ---------------------------------------------------------------------------
# Booking without an account
# ---------------------------------------------------------------------------
def guest_book(client, email="guest@test.io", **extra):
    client.get("/book")
    value, _ = first_open_slot(client)
    data = {"start": value, "appt_type": "phone", "topic": "Medicare", "comments": "Call me after 3",
            "soa_products": ["medigap"], "soa_agree": "1",
            "first_name": "Gina", "last_name": "Guest", "email": email, "phone": "(555) 222-3333",
            "consent": "1", "website": ""}
    data.update(extra)
    return post(client, "/book", data)


def test_guest_booking_full_flow(client, app):
    staff = create_staff(client, app)
    page = client.get("/book")
    assert page.status_code == 200 and b"Book without an account" in page.data and b'name="email"' in page.data
    assert client.get("/api/slots?date=" + (date.today() + timedelta(days=3)).isoformat()).status_code == 200
    r = guest_book(client)
    assert r.status_code == 302 and "/appointment/" in r.headers["Location"]
    token = r.headers["Location"].rsplit("/", 1)[-1]
    guest = db(app, "SELECT * FROM users WHERE email='guest@test.io'", one=True)
    assert guest["is_guest"] == 1 and guest["role"] == "customer"
    mail = last_email(app, "guest@test.io")
    assert mail["template_key"] == "appointment_requested" and f"/appointment/{token}" in mail["body_text"]
    assert db(app, "SELECT COUNT(*) FROM notifications WHERE user_id=? AND title LIKE '%guest%'", (staff["id"],), one=True)[0] == 1
    assert db(app, "SELECT COUNT(*) FROM audit_log WHERE action='guest_booking' AND username='guest@test.io'", one=True)[0] == 1
    # Private page: view and upload
    assert b"Your appointment" in client.get(f"/appointment/{token}").data
    post(client, f"/appointment/{token}", {"action": "upload", "category": "government_id",
                                           "files": [(io.BytesIO(b"%PDF-1.4 id"), "id.pdf")]},
         content_type="multipart/form-data")
    assert db(app, "SELECT COUNT(*) FROM documents WHERE customer_id=?", (guest["id"],), one=True)[0] == 1
    assert client.get("/appointment/not-a-real-token-123456789").status_code == 404
    # Guest cannot sign in
    assert login(client, "guest@test.io", "!guest-no-password").status_code == 401
    # Staff approves: confirmation links to the private page, not the portal
    login(client, "broker@test.io", "Broker12345")
    appt = db(app, "SELECT * FROM appointments WHERE manage_token=?", (token,), one=True)
    assert b"Guest" in client.get(f"/staff/appointments/{appt['id']}").data
    assert b"Guest" in client.get("/staff/customers").data
    post(client, f"/staff/appointments/{appt['id']}/action", {"action": "approve", "broker_id": staff["id"]})
    mail = last_email(app, "guest@test.io")
    assert mail["template_key"] == "appointment_confirmed" and f"/appointment/{token}" in mail["body_text"]
    # Missing-documents email for a guest also points to the private page
    post(client, f"/staff/customers/{guest['id']}/email", {"template": "missing_documents", "subject": "Docs",
                                                           "missing": ["income"], "body": "See {{portal_link}}"})
    assert f"/appointment/{token}" in last_email(app, "guest@test.io")["body_text"]
    logout(client)
    # Guest cancels from the private page
    post(client, f"/appointment/{token}", {"action": "cancel", "reason": "Found coverage"})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt["id"],), one=True)[0] == "cancelled"
    assert last_email(app, "guest@test.io")["template_key"] == "appointment_cancelled"


def test_guest_can_create_account_later(client, app):
    create_staff(client, app)
    guest_book(client)
    client.get("/register")
    r = post(client, "/register", {"first_name": "Gina", "last_name": "Guest", "email": "guest@test.io",
                                   "password": "Secret12345", "confirm_password": "Secret12345", "consent": "1"})
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    # Not signed in until they prove they own the email
    assert client.get("/portal/").status_code == 302
    mail = last_email(app, "guest@test.io")
    assert mail["template_key"] == "account_claim"
    link = delivered_link(app, "guest@test.io", "reset-password")
    post(client, link, {"password": "Mine12345xx", "confirm_password": "Mine12345xx"})
    user = db(app, "SELECT * FROM users WHERE email='guest@test.io'", one=True)
    assert user["is_guest"] == 0 and user["email_verified"] == 1
    login(client, "guest@test.io", "Mine12345xx")
    assert b"Gina" in client.get("/portal/appointments").data
    assert db(app, "SELECT COUNT(*) FROM appointments WHERE customer_id=?", (user["id"],), one=True)[0] == 1


def test_staff_can_invite_guest(client, app):
    create_staff(client, app)
    guest_book(client)
    guest = db(app, "SELECT * FROM users WHERE email='guest@test.io'", one=True)
    login(client, "broker@test.io", "Broker12345")
    post(client, f"/staff/customers/{guest['id']}", {"action": "invite"})
    assert last_email(app, "guest@test.io")["template_key"] == "account_claim"


def test_guest_booking_rules(client, app):
    create_staff(client, app)
    register_customer(client, app)          # maria@test.io has an account
    logout(client)
    r = guest_book(client, email="maria@test.io")
    assert r.status_code == 400 and b"already uses this email" in r.data
    assert guest_book(client, website="http://spam").status_code == 400       # honeypot
    assert guest_book(client, phone="12").status_code == 400                   # phone required
    assert guest_book(client, consent="").status_code == 400
    # Admin turns guest booking off
    login(client, "admin@test.io", "Admin12345!")
    data = {"slot_minutes": "30", "min_notice_hours": "0", "max_days_ahead": "60", "timezone": "America/New_York"}
    for d in ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]:
        data.update({f"{d}_open_flag": "1", f"{d}_open": "09:00", f"{d}_close": "17:00"})
    post(client, "/admin/settings", data)
    logout(client)
    page = client.get("/book")
    assert b"Book without an account" not in page.data and b"Create account" in page.data
    assert guest_book(client).status_code == 403


def test_existing_database_is_upgraded(tmp_path):
    import sqlite3
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    create_app(dict(base))
    conn = sqlite3.connect(tmp_path / "broker.db")
    conn.execute("DROP INDEX ix_appt_manage_token")
    conn.execute("ALTER TABLE appointments DROP COLUMN manage_token")
    conn.execute("ALTER TABLE users DROP COLUMN is_guest")
    conn.commit(); conn.close()
    create_app(dict(base))   # start-up adds the missing columns
    conn = sqlite3.connect(tmp_path / "broker.db")
    assert "is_guest" in {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert "manage_token" in {r[1] for r in conn.execute("PRAGMA table_info(appointments)")}



def test_only_pdf_png_jpg_accepted(client, app):
    c = register_customer(client, app)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20
    jpg = b"\xff\xd8\xff\xe0" + b"0" * 20
    ok = [(io.BytesIO(b"%PDF-1.7 x"), "a.pdf"), (io.BytesIO(png), "b.png"), (io.BytesIO(jpg), "c.jpg"),
          (io.BytesIO(jpg), "d.JPEG")]
    bad = [(io.BytesIO(b"\x00\x00\x00 ftypheic"), "e.heic"), (io.BytesIO(b"PK\x03\x04"), "f.docx"),
           (io.BytesIO(b"MZ\x90\x00"), "virus.pdf"), (io.BytesIO(png), "g.jpg"), (io.BytesIO(b"hello"), "h.txt")]
    r = post(client, "/portal/documents", {"category": "income", "files": ok + bad}, content_type="multipart/form-data",
             follow_redirects=True)
    names = {row["original_name"] for row in db(app, "SELECT original_name FROM documents WHERE customer_id=?", (c["id"],))}
    assert names == {"a.pdf", "b.png", "c.jpg", "d.JPEG"}
    assert b"virus.pdf doesn" in r.data and b"e.heic: file type not allowed" in r.data
