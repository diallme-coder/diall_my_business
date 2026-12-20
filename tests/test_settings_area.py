"""Settings area: grouped navigation, breadcrumbs, Members page with invite bar and inline roles."""
from test_app import app, client, create_staff, db, login, logout, post, register_customer  # noqa: F401


def test_admin_sees_settings_area_with_groups_and_breadcrumb(client):
    login(client, "admin@test.io", "Admin12345!")
    dash = client.get("/staff/").data.decode()
    assert ">Settings<" in dash and "Administration" not in dash          # one Settings entry, no long admin menu
    page = client.get("/admin/carrier").data.decode()
    for group in ["Agency", "Team", "Compliance &amp; security", "Data"]:
        assert f'settings-nav-label">{group}<' in page
    for label in ["General", "Carrier &amp; plans", "Booking &amp; hours", "Website pages", "Email templates", "Members",
                  "Marketing review", "Audit log", "Email log", "Backups"]:
        assert f"<span>{label}</span>" in page, label
    assert 'class="crumb"' in page and 'aria-current="page"' in page


def test_staff_settings_menu_only_shows_allowed_pages(client, app):
    create_staff(client, app, perms=("appointments", "customers", "audit"))
    login(client, "broker@test.io", "Broker12345")
    page = client.get("/admin/audit").data.decode()
    assert "<span>Audit log</span>" in page and "<span>Backups</span>" not in page and "<span>Members</span>" not in page
    logout(client)
    create_staff(client, app, email="plain@test.io", perms=("appointments",))
    login(client, "plain@test.io", "Broker12345")
    assert ">Settings<" not in client.get("/staff/").data.decode()        # nothing to configure: no Settings link


def test_pending_count_badge(client, app):
    from test_app import book
    register_customer(client, app)
    book(client)
    logout(client)
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/staff/").data.decode()
    assert 'class="side-count" data-live="pending"' in page and 'aria-label="1 waiting">1<' in page


def test_invite_bar_creates_broker_with_standard_permissions(client, app):
    from broker.core import DEFAULT_STAFF_PERMISSIONS
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/admin/users").data.decode()
    assert "Send invite" in page and 'class="member-list"' in page
    r = post(client, "/admin/users/new", {"invite": "1", "setup": "email", "first_name": "Ana", "last_name": "Diaz",
                                         "email": "ana@test.io", "role": "staff"})
    assert r.status_code == 302 and "/admin/users" in r.headers["Location"]
    u = db(app, "SELECT role, permissions FROM users WHERE email='ana@test.io'", one=True)
    assert u["role"] == "staff" and set(u["permissions"].split(",")) == set(DEFAULT_STAFF_PERMISSIONS)
    assert "Invite pending" in client.get("/admin/users?role=staff").data.decode()


def test_inline_role_change(client, app):
    create_staff(client, app)
    login(client, "admin@test.io", "Admin12345!")
    uid = db(app, "SELECT id FROM users WHERE email='broker@test.io'", one=True)[0]
    me = db(app, "SELECT id FROM users WHERE email='admin@test.io'", one=True)[0]
    post(client, f"/admin/users/{uid}/role", {"role": "admin"})
    assert db(app, "SELECT role, permissions FROM users WHERE id=?", (uid,), one=True)["role"] == "admin"
    post(client, f"/admin/users/{uid}/role", {"role": "staff"})
    row = db(app, "SELECT role, permissions FROM users WHERE id=?", (uid,), one=True)
    assert row["role"] == "staff" and row["permissions"]
    assert db(app, "SELECT COUNT(*) FROM audit_log WHERE action='permissions_changed'", one=True)[0] >= 2
    post(client, f"/admin/users/{me}/role", {"role": "customer"})           # cannot demote yourself
    assert db(app, "SELECT role FROM users WHERE id=?", (me,), one=True)[0] == "admin"
    assert post(client, f"/admin/users/{uid}/role", {"role": "owner"}).status_code == 400
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    assert post(client, f"/admin/users/{me}/role", {"role": "staff"}).status_code in (302, 403)
    assert db(app, "SELECT role FROM users WHERE id=?", (me,), one=True)[0] == "admin"


def test_my_account_section_menu(client, app):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/account").data.decode()
    assert 'aria-label="My account"' in page and 'class="crumb" href="/account">My account</a>' in page
    for label in ("Profile", "Password", "Notifications", "Calendar sync"):
        assert f"<span>{label}" in page, label
    side = page[page.index('aria-label="Portal menu"'):page.index("</nav>", page.index('aria-label="Portal menu"'))]
    assert "My account" in side and "Settings" in side and "Calendar sync" not in side and ">Password<" not in side
    assert client.get("/staff/calendar").data.decode().count('aria-label="My account"') == 1


def test_customer_account_menu_has_no_staff_links(client, app):
    from test_app import register_customer
    register_customer(client, app)
    page = client.get("/account/password").data.decode()
    assert 'aria-label="My account"' in page and "Calendar sync" not in page and 'aria-label="Settings"' not in page
