"""Sign-out after inactivity: customers 30 min, staff 30 min, admins 60 min."""
import pytest

from broker import security
from test_app import app, client, create_staff, db, login, logout, post, register_customer  # noqa: F401


class Clock:
    def __init__(self):
        self.now = 1_800_000_000

    def __call__(self):
        return self.now

    def advance(self, minutes):
        self.now += int(minutes * 60)


@pytest.fixture()
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(security.time, "time", c)
    return c


def signed_in(client, url):
    r = client.get(url)
    return r.status_code == 200


@pytest.mark.parametrize("role, url, limit", [("customer", "/portal/", 30), ("staff", "/staff/", 30),
                                              ("admin", "/staff/", 60)])
def test_signed_out_after_role_limit(client, app, clock, role, url, limit):
    if role == "customer":
        register_customer(client, app)
        login(client, "maria@test.io", "Secret12345")
    elif role == "staff":
        create_staff(client, app)
        login(client, "broker@test.io", "Broker12345")
    else:
        login(client, "admin@test.io", "Admin12345!")
    assert signed_in(client, url)
    clock.advance(limit - 1)
    assert signed_in(client, url)                 # activity resets the timer
    clock.advance(limit - 1)
    assert signed_in(client, url)
    clock.advance(limit + 1)
    r = client.get(url)
    assert r.status_code == 302 and "/login" in r.headers["Location"] and "next=" in r.headers["Location"]
    page = client.get(r.headers["Location"]).data.decode()
    assert f"signed out after {limit} minutes of inactivity" in page
    assert not signed_in(client, url)
    row = db(app, "SELECT details FROM audit_log WHERE action='session_timeout'", one=True)
    assert f"{limit} minutes" in row["details"]


def test_background_polling_does_not_keep_session_alive(client, app, clock):
    login(client, "admin@test.io", "Admin12345!")
    client.get("/staff/")
    for _ in range(7):                       # an open dashboard polling every 10 minutes for 70 minutes
        clock.advance(10)
        r = client.get("/account/live", headers={"Accept": "application/json"})
    assert r.status_code == 401 and r.get_json()["signed_out"] is True
    assert client.get("/staff/").status_code == 302


def test_keep_alive_extends_session(client, app, clock):
    register_customer(client, app)
    login(client, "maria@test.io", "Secret12345")
    page = client.get("/portal/").data.decode()
    assert 'data-total="1800"' in page and "data-idle-dialog" in page and "Stay signed in" in page
    for _ in range(4):                       # typing a long message: pings every 20 minutes
        clock.advance(20)
        r = post(client, "/account/keep-alive", headers={"Accept": "application/json"})
        assert r.status_code == 200 and r.get_json()["seconds_left"] == 1800
    assert client.get("/portal/").status_code == 200
    clock.advance(31)
    assert post(client, "/account/keep-alive", headers={"Accept": "application/json"}).status_code == 401


def test_page_timer_sign_out(client, app, clock):
    login(client, "admin@test.io", "Admin12345!")
    page = client.get("/staff/customers").data.decode()
    assert 'data-total="3600"' in page and 'name="reason" value="timeout"' in page
    r = post(client, "/logout", {"reason": "timeout", "next": "/staff/customers"})
    assert r.status_code == 302 and "/login" in r.headers["Location"] and "staff" in r.headers["Location"]
    assert "60 minutes of inactivity" in client.get(r.headers["Location"]).data.decode()
    assert client.get("/staff/").status_code == 302


def test_form_post_after_timeout_goes_to_login_not_error(client, app, clock):
    create_staff(client, app)
    maria = register_customer(client, app)
    logout(client)
    login(client, "broker@test.io", "Broker12345")
    client.get(f"/staff/customers/{maria['id']}")
    clock.advance(45)
    r = post(client, f"/staff/customers/{maria['id']}", {"action": "note", "note": "hello"})
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert db(app, "SELECT COUNT(*) FROM customer_notes", one=True)[0] == 0
