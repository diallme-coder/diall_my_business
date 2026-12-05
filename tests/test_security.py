"""Access-control regression tests: route guard, role/permission checks, IDOR. Run: python -m pytest -q"""
import io
import re

from broker.security import unguarded_endpoints
from test_app import (app, book, client, create_staff, db, delivered_link, guest_book, login, logout,  # noqa: F401
                      post, register_customer, token)

# Example values for URL parameters, so every route can be requested.
SAMPLE = {"appt_id": "1", "doc_id": "1", "cid": "1", "uid": "1", "eid": "1", "nid": "1", "key": "follow_up",
          "slug": "home", "provider": "google", "token": "x" * 30, "filename": "none.png",
          "name": "broker-backup-20260101-000000-manual.zip"}


def all_routes(app):
    out = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        url = rule.rule
        for arg in rule.arguments:
            url = re.sub(rf"<(?:\w+:)?{arg}>", SAMPLE[arg], url)
        out.append((rule.endpoint, url, sorted(rule.methods - {"HEAD", "OPTIONS"})))
    return out


def status(client, method, url):
    if method == "GET":
        return client.get(url).status_code
    return post(client, url, {}).status_code


def test_every_route_declares_an_access_policy(app):
    assert unguarded_endpoints(app) == []


def test_staff_and_admin_areas_reject_visitors_and_customers(client, app):
    create_staff(client, app, perms=())
    register_customer(client, app)                          # signed in as a customer now
    customer = client
    anon = app.test_client()
    checked = 0
    for endpoint, url, methods in all_routes(app):
        if not url.startswith(("/staff/", "/admin/")):
            continue
        for m in methods:
            assert status(anon, m, url) in (302, 400), (m, url)        # 302 -> login (400 = CSRF on POST)
            if m == "GET":
                assert anon.get(url).headers["Location"].startswith("/login")
            assert status(customer, m, url) in (403, 400), (m, url)    # typed the URL: still refused
            checked += 1
    assert checked >= 25


def test_portal_requires_sign_in(client, app):
    anon = app.test_client()
    for endpoint, url, methods in all_routes(app):
        if url.startswith(("/portal/", "/account", "/notifications")) or url == "/verify-email":
            for m in methods:
                if m == "GET":
                    r = anon.get(url)
                    assert r.status_code == 302 and "/login" in r.headers["Location"], url


def test_staff_permissions_enforced_per_route(client, app):
    create_staff(client, app, email="nobody@test.io", perms=())
    login(client, "nobody@test.io", "Broker12345")
    allowed_without_perms = {"staff.dashboard", "staff.calendar"}
    for endpoint, url, methods in all_routes(app):
        if url.startswith(("/staff/", "/admin/")) and "GET" in methods and endpoint not in allowed_without_perms:
            if endpoint == "staff.calendar_callback":
                continue  # needs an OAuth state; redirects with an error
            assert client.get(url).status_code == 403, url
    assert client.get("/staff/").status_code == 200


def test_admin_only_pages_refuse_staff_with_every_permission(client, app):
    create_staff(client, app, perms=("appointments", "customers", "documents", "email", "users", "cms", "audit"))
    login(client, "broker@test.io", "Broker12345")
    for url in ["/admin/settings", "/admin/email-templates", "/admin/email-templates/follow_up"]:
        assert client.get(url).status_code == 403
    # 'users' permission manages customers only: staff and admin accounts are off limits
    admin_id = db(app, "SELECT id FROM users WHERE role='admin'", one=True)[0]
    assert client.get(f"/admin/users/{admin_id}").status_code == 403
    r = post(client, "/admin/users/new", {"first_name": "X", "last_name": "Y", "email": "x@test.io", "role": "admin",
                                          "setup": "email"})
    assert r.status_code == 403
    assert db(app, "SELECT COUNT(*) FROM users WHERE email='x@test.io'", one=True)[0] == 0


def test_customers_cannot_reach_each_others_records(client, app):
    create_staff(client, app)
    alice = register_customer(client, app, email="alice@test.io")
    appt_id, _ = book(client)
    post(client, "/portal/documents", {"category": "income", "files": [(io.BytesIO(b"%PDF a"), "alice.pdf")]},
         content_type="multipart/form-data")
    doc_id = db(app, "SELECT id FROM documents WHERE customer_id=?", (alice["id"],), one=True)[0]
    note_id = db(app, "SELECT id FROM notifications WHERE user_id=? LIMIT 1", (alice["id"],), one=True)
    logout(client)
    register_customer(client, app, email="bob@test.io")       # Bob changes IDs in the URL
    assert client.get(f"/portal/appointments/{appt_id}").status_code == 404
    assert client.get(f"/portal/appointments/{appt_id}/calendar.ics").status_code == 404
    assert post(client, f"/portal/appointments/{appt_id}/cancel", {}).status_code == 404
    assert client.get(f"/portal/documents/{doc_id}/file").status_code == 403
    assert post(client, f"/portal/documents/{doc_id}/delete", {}).status_code == 404
    if note_id:
        client.get(f"/notifications/{note_id[0]}")
        assert db(app, "SELECT is_read FROM notifications WHERE id=?", (note_id[0],), one=True)[0] == 0
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "pending"
    assert db(app, "SELECT COUNT(*) FROM documents WHERE id=?", (doc_id,), one=True)[0] == 1
    # Staff without the documents permission can't open files either
    logout(client)
    create_staff(client, app, email="nodocs@test.io", perms=("appointments", "customers"))
    login(client, "nodocs@test.io", "Broker12345")
    assert client.get(f"/portal/documents/{doc_id}/file").status_code == 403


def test_email_log_never_shows_one_time_links(client, app):
    create_staff(client, app, email="auditor@test.io", perms=("audit",))
    post(client, "/forgot-password", {"email": "admin@test.io"})
    login(client, "auditor@test.io", "Broker12345")
    eid = db(app, "SELECT id FROM email_log WHERE to_email='admin@test.io' ORDER BY id DESC LIMIT 1", one=True)[0]
    page = client.get(f"/admin/emails/{eid}").data.decode()
    assert "/reset-password/[hidden-one-time-link]" in page
    real = delivered_link(app, "admin@test.io", "reset-password")
    assert real not in page and real.split("/")[-1] not in str(db(app, "SELECT body_text, body_html FROM email_log", ()))


def test_guest_page_shows_only_this_booking(client, app):
    create_staff(client, app)
    r = guest_book(client, email="victim@test.io", phone="(555) 999-1234", first_name="Vera", last_name="Victim")
    vtoken = r.headers["Location"].rsplit("/", 1)[-1]
    post(client, f"/appointment/{vtoken}", {"action": "upload", "category": "immigration",
                                            "files": [(io.BytesIO(b"%PDF gc"), "vera-green-card.pdf")]},
         content_type="multipart/form-data")
    assert b"vera-green-card.pdf" in client.get(f"/appointment/{vtoken}").data   # owner still sees it
    attacker = app.test_client()
    r = guest_book(attacker, email="victim@test.io", phone="(555) 000-0000", first_name="Eve", last_name="X")
    page = attacker.get(r.headers["Location"]).data
    assert b"vera-green-card.pdf" not in page and b"Vera" not in page and b"999-1234" not in page


def test_only_eligible_brokers_can_be_assigned(client, app):
    create_staff(client, app)
    other = register_customer(client, app, email="other@test.io")
    logout(client)
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    for bad in (other["id"], 99999, "abc"):
        post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": bad})
        assert db(app, "SELECT status, broker_id FROM appointments WHERE id=?", (appt_id,), one=True)[:] == ("pending", None)
    assert db(app, "SELECT COUNT(*) FROM notifications WHERE user_id=?", (other["id"],), one=True)[0] == 0


def test_dashboard_hides_customer_data_without_permission(client, app):
    create_staff(client, app, email="web@test.io", perms=("cms",))
    register_customer(client, app)
    book(client)
    logout(client)
    login(client, "web@test.io", "Broker12345")
    page = client.get("/staff/").data
    assert b"maria@test.io" not in page and b"Maria" not in page


def test_staff_email_rules(client, app):
    create_staff(client, app, perms=("email",))
    c = register_customer(client, app)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    assert client.get(f"/staff/customers/{c['id']}/email").status_code == 403     # needs 'customers' too
    logout(client)
    create_staff(client, app, email="b2@test.io", perms=("customers", "email"))
    login(client, "b2@test.io", "Broker12345")
    page = client.get(f"/staff/customers/{c['id']}/email?template=password_reset").data
    assert b"Reset your" not in page                                             # security templates refused


def test_csv_export_neutralises_formulas(client, app):
    login(client, '=HYPERLINK("http://evil.example","x")', "wrong")
    login(client, "admin@test.io", "Admin12345!")
    csv = client.get("/admin/audit/export.csv").data.decode()
    assert not any(line.lower().startswith(('"=hyperlink', "=hyperlink")) for line in csv.splitlines())
    assert "'=hyperlink" in csv.lower()


def test_open_redirect_blocked(client, app):
    client.get("/login")
    r = client.post("/login?next=//evil.example/x", data={"email": "admin@test.io", "password": "Admin12345!",
                                                          "csrf_token": token(client)})
    assert r.status_code == 302 and "evil.example" not in r.headers["Location"]


def test_route_without_policy_is_refused(tmp_path):
    from broker import create_app
    app = create_app({"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False})
    app.add_url_rule("/forgotten-debug-page", "forgotten", lambda: "secret data")   # no decorator
    assert unguarded_endpoints(app) == ["forgotten"]
    assert app.test_client().get("/forgotten-debug-page").status_code == 403


# ---------------------------------------------------------------------------
# Brokers see only their own and unassigned appointments
# ---------------------------------------------------------------------------
def _two_brokers_one_booking(client, app):
    a = create_staff(client, app, email="a@test.io")
    b = create_staff(client, app, email="b@test.io")
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    return a, b, appt_id


def test_brokers_limited_to_own_appointments(client, app):
    a, b, appt_id = _two_brokers_one_booking(client, app)
    # Unassigned request: both brokers can see it
    login(client, "b@test.io", "Broker12345")
    assert client.get(f"/staff/appointments/{appt_id}").status_code == 200
    logout(client)
    # Broker A can only assign it to themselves
    login(client, "a@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": b["id"]})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "pending"
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": a["id"]})
    assert db(app, "SELECT broker_id FROM appointments WHERE id=?", (appt_id,), one=True)[0] == a["id"]
    logout(client)
    # Now it's A's: B can't see, open or change it, even by typing the URL
    login(client, "b@test.io", "Broker12345")
    assert b"Maria" not in client.get("/staff/appointments?scope=all").data
    assert b"Maria" not in client.get("/staff/").data
    assert client.get(f"/staff/appointments/{appt_id}").status_code == 404
    for action in ("cancel", "complete", "note", "remind", "reschedule"):
        r = post(client, f"/staff/appointments/{appt_id}/action", {"action": action, "note": "x",
                                                                    "new_start": "2030-01-01T10:00"})
        assert r.status_code == 404, action
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "confirmed"
    logout(client)
    # Admin sees everything and can reassign
    login(client, "admin@test.io", "Admin12345!")
    assert client.get(f"/staff/appointments/{appt_id}").status_code == 200
    tomorrow = (__import__("datetime").date.today() + __import__("datetime").timedelta(days=3)).isoformat() + "T15:00"
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "reschedule", "new_start": tomorrow,
                                                           "broker_id": b["id"]})
    assert db(app, "SELECT broker_id FROM appointments WHERE id=?", (appt_id,), one=True)[0] == b["id"]


def test_all_appointments_permission_sees_everything(client, app):
    a, b, appt_id = _two_brokers_one_booking(client, app)
    login(client, "a@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": a["id"]})
    logout(client)
    create_staff(client, app, email="mgr@test.io", perms=("appointments", "all_appointments"))
    login(client, "mgr@test.io", "Broker12345")
    assert client.get(f"/staff/appointments/{appt_id}").status_code == 200
    assert b"Maria" in client.get("/staff/appointments?scope=all").data


def test_cancel_notifies_only_assigned_broker(client, app):
    a, b, appt_id = _two_brokers_one_booking(client, app)
    login(client, "a@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt_id}/action", {"action": "approve", "broker_id": a["id"]})
    logout(client)
    login(client, "maria@test.io", "Secret12345")
    post(client, f"/portal/appointments/{appt_id}/cancel", {})
    q = "SELECT COUNT(*) FROM notifications WHERE user_id=? AND title LIKE '%cancelled%'"
    assert db(app, q, (a["id"],), one=True)[0] == 1 and db(app, q, (b["id"],), one=True)[0] == 0


# ---------------------------------------------------------------------------
# Guest private links expire
# ---------------------------------------------------------------------------
def test_guest_link_expires_after_appointment(client, app):
    create_staff(client, app)
    r = guest_book(client)
    token = r.headers["Location"].rsplit("/", 1)[-1]
    from broker.db import execute
    with app.app_context():
        execute("UPDATE appointments SET start_at='2020-01-01 15:00:00', end_at='2020-01-01 15:30:00' WHERE manage_token=?",
                (token,))
    r = client.get(f"/appointment/{token}")
    assert r.status_code == 410 and b"expired" in r.data
    r = post(client, f"/appointment/{token}", {"action": "upload", "category": "income",
                                               "files": [(io.BytesIO(b"%PDF"), "x.pdf")]}, content_type="multipart/form-data")
    assert r.status_code == 410
    # Emails no longer point to the dead link
    with app.test_request_context():
        from broker.emails import base_values
        from broker.db import query
        user = query("SELECT * FROM users WHERE email='guest@test.io'", one=True)
        assert base_values(user)["portal_link"].endswith("/register")
    # Recent appointments still work (within the configured days)
    recent = (__import__("datetime").datetime.now(__import__("datetime").timezone.utc) - __import__("datetime").timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
    with app.app_context():
        execute("UPDATE appointments SET end_at=? WHERE manage_token=?", (recent, token))
    assert client.get(f"/appointment/{token}").status_code == 200


# ---------------------------------------------------------------------------
# Hardening from the defensive review
# ---------------------------------------------------------------------------
def test_security_headers_present(client):
    r = client.get("/")
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'self'" in csp and "object-src 'none'" in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff" and "camera=()" in r.headers["Permissions-Policy"]
    https = client.get("/", base_url="https://localhost")
    assert "max-age=" in https.headers["Strict-Transport-Security"]


def test_no_inline_javascript_in_templates():
    import glob, re as _re
    for path in glob.glob("broker/templates/**/*.html", recursive=True):
        text = open(path).read()
        assert not _re.search(r"\son[a-z]+=\"", text), path
        assert not _re.search(r"<script(?![^>]*\bsrc=)", text), path


def test_meeting_link_must_be_https(client, app):
    staff = create_staff(client, app)
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    post(client, f"/staff/appointments/{appt_id}/action",
         {"action": "approve", "broker_id": staff["id"], "meeting_link": "ftp://example.com/room"})
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "pending"
    post(client, f"/staff/appointments/{appt_id}/action",
         {"action": "approve", "broker_id": staff["id"], "meeting_link": "https://meet.example.com/abc"})
    assert db(app, "SELECT meeting_link FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "https://meet.example.com/abc"


def test_stranger_cannot_lock_out_the_owner(client, app):
    attacker = app.test_client()
    attacker.environ_base["REMOTE_ADDR"] = "203.0.113.9"
    for _ in range(6):
        login(attacker, "admin@test.io", "wrong-password")
    assert login(attacker, "admin@test.io", "Admin12345!").status_code == 429     # attacker's connection is locked
    client.environ_base["REMOTE_ADDR"] = "198.51.100.7"
    assert login(client, "admin@test.io", "Admin12345!").status_code == 302       # the real admin still gets in


def test_forgot_password_is_rate_limited(client, app):
    register_customer(client, app)
    logout(client)
    client.get("/forgot-password")
    for _ in range(6):
        post(client, "/forgot-password", {"email": "maria@test.io"})
    sent = db(app, "SELECT COUNT(*) FROM email_log WHERE to_email='maria@test.io' AND template_key='password_reset'", one=True)[0]
    assert sent == 3


def test_resend_verification_is_rate_limited(client, app):
    register_customer(client, app, verify=False)
    for _ in range(5):
        post(client, "/verify-email", {})
    n = db(app, "SELECT COUNT(*) FROM email_log WHERE to_email='maria@test.io' AND template_key='verify_email'", one=True)[0]
    assert n == 4   # 1 at sign-up + 3 resends


def test_password_change_cancels_old_reset_links(client, app):
    register_customer(client, app)
    logout(client)
    post(client, "/forgot-password", {"email": "maria@test.io"})
    old_link = delivered_link(app, "maria@test.io", "reset-password")
    login(client, "maria@test.io", "Secret12345")
    post(client, "/account/password", {"current_password": "Secret12345", "password": "Newer12345x",
                                       "confirm_password": "Newer12345x"})
    logout(client)
    r = client.get(old_link)
    assert r.status_code == 302 and "/forgot-password" in r.headers["Location"]
