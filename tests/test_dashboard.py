"""Dashboards: KPIs, charts, smart insights, live counts, layout preferences, customer progress."""
import json
from datetime import datetime, timedelta, timezone

from test_app import (app, book, client, create_staff, db, login, logout, post,  # noqa: F401
                      register_customer)


def write(app, sql, args=()):
    with app.app_context():
        from broker.db import execute
        execute(sql, args)


def ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).strftime("%Y-%m-%d %H:%M:%S")


def test_admin_dashboard_has_kpis_charts_and_insights(client, app):
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/staff/").data.decode()
    assert 'class="kpis"' in page and 'data-kpi="requests"' in page and 'data-kpi="enrolled"' in page
    assert "Appointment requests" in page and 'class="donut"' in page and "Enrollment" in page
    assert "Smart insights" in page and 'role="img"' in page            # charts have a text summary
    assert "No backup has been made yet." in page                        # admin-only system check

    # A request older than 24 hours is flagged
    write(app, "UPDATE appointments SET created_at=? WHERE id=?", (ago(hours=30), appt_id))
    assert "waiting more than 24 hours" in client.get("/staff/").data.decode()

    # Failed emails are flagged for admins
    write(app, "UPDATE email_log SET status='failed'")
    assert "failed to send this week" in client.get("/staff/").data.decode()


def test_broker_dashboard_is_scoped_and_has_no_admin_checks(client, app):
    other = create_staff(client, app, email="other@test.io")
    create_staff(client, app)
    register_customer(client, app)
    appt_id, _ = book(client)
    logout(client)
    write(app, "UPDATE appointments SET broker_id=? WHERE id=?", (other["id"], appt_id))   # someone else's
    login(client, "broker@test.io", "Broker12345")
    page = client.get("/staff/").data.decode()
    assert "No backup" not in page and "failed to send" not in page
    assert client.get("/account/live").get_json()["pending"] == 0       # the other broker's request is not counted
    logout(client)
    login(client, "other@test.io", "Broker12345")
    assert client.get("/account/live").get_json()["pending"] == 1


def test_live_endpoint(client, app):
    r = client.get("/account/live")
    assert r.status_code in (302, 401)                                  # signed out: nothing leaks
    register_customer(client, app)
    r = client.get("/account/live")
    data = r.get_json()
    assert r.headers["Cache-Control"] == "no-store"
    assert set(data) == {"unread"}                                       # customers only see their own count
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    data = client.get("/account/live").get_json()
    assert {"unread", "pending", "today"} <= set(data)
    page = client.get("/staff/").data.decode()
    assert "data-live-config" in page and 'data-live="pending"' in page


def test_dashboard_layout_preferences(client, app):
    login(client, "admin@test.io", "Admin12345!")
    post(client, "/staff/dashboard/layout", {"show": ["kpis", "today"], "density": "compact"})
    prefs = json.loads(db(app, "SELECT dashboard_prefs FROM users WHERE email='admin@test.io'", one=True)[0])
    assert "charts" in prefs["hidden"] and "kpis" not in prefs["hidden"] and prefs["density"] == "compact"
    page = client.get("/staff/").data.decode()
    assert 'class="kpis"' in page and 'class="insights"' not in page and 'class="donut"' not in page
    assert "density-compact" in page
    assert "density-compact" in client.get("/staff/appointments").data.decode()   # applies to every table page
    post(client, "/staff/dashboard/layout", {"reset": "1"})
    page = client.get("/staff/").data.decode()
    assert 'class="insights"' in page and "density-compact" not in page
    # Unknown widget names are ignored
    post(client, "/staff/dashboard/layout", {"show": ["<script>", "kpis"]})
    prefs = json.loads(db(app, "SELECT dashboard_prefs FROM users WHERE email='admin@test.io'", one=True)[0])
    assert "<script>" not in json.dumps(prefs)


def test_layout_requires_staff_and_csrf(client, app):
    register_customer(client, app)
    assert post(client, "/staff/dashboard/layout", {"show": ["kpis"]}).status_code in (302, 403, 404)
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    assert client.post("/staff/dashboard/layout", data={"show": ["kpis"]}).status_code in (400, 403)


def test_customer_progress_and_next_steps(client, app):
    register_customer(client, app)
    page = client.get("/portal/").data.decode()
    assert "Your progress" in page and "Book your free consultation." in page
    book(client)
    page = client.get("/portal/").data.decode()
    assert "Your next appointment" in page and "Your request is being reviewed." in page
    assert "Still needed: Government ID, Proof of New York address, Income verification" in page
    assert 'aria-valuenow="' in page


def test_tables_are_sortable(client, app):
    register_customer(client, app)
    book(client)
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    for url in ["/staff/appointments", "/staff/customers", "/admin/audit"]:
        assert b"data-table" in client.get(url).data, url
    assert b'class="member-list"' in client.get("/admin/users").data
    page = client.get("/staff/").data.decode()
    assert "data-side-collapse" in page


def test_company_name_can_be_changed_everywhere(client, app):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/admin/branding").data.decode()
    assert 'id="company"' in page and 'name="agency_name"' in page and "Company &amp; branding" in page
    assert page.index('id="company"') < page.index("Dashboard colour scheme")        # first thing on the page
    post(client, "/admin/branding", {"agency_name": "  Diall   Health  Partners ", "theme": "corporate_blue"})
    with app.app_context():
        from broker.core import get_settings
        assert get_settings()["agency_name"] == "Diall Health Partners"
    row = db(app, "SELECT details FROM audit_log WHERE action='company_name_changed'", one=True)
    assert "Diall Health Partners" in row["details"]
    for url in ["/", "/about", "/contact", "/book", "/staff/"]:
        assert b"Diall Health Partners" in client.get(url).data, url
    # Emails use the new name
    logout(client)
    assert b"Diall Health Partners" in client.get("/login").data
    register_customer(client, app, email="new@test.io")
    mail = db(app, "SELECT subject, body_html FROM email_log WHERE to_email='new@test.io' ORDER BY id DESC", one=True)
    assert "Diall Health Partners" in mail["subject"] + mail["body_html"]
    assert b"Diall Health Partners" in client.get("/portal/").data
    # An empty name is refused
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    post(client, "/admin/branding", {"agency_name": "   ", "theme": "corporate_blue"})
    with app.app_context():
        from broker.core import get_settings
        assert get_settings()["agency_name"] == "Diall Health Partners"
