"""Customer enrollment lifecycle: statuses, dates, filters, audit log, backups."""
import csv
import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone

import pytest

from broker import backup as bk
from test_app import (app, client, create_staff, db, guest_book, login, logout, post,  # noqa: F401
                      register_customer)
from test_backup import _rezip, path_of


def today(app):
    with app.app_context():
        from broker.core import agency_tz
        return datetime.now(timezone.utc).astimezone(agency_tz()).date()


def status_of(app, email):
    return db(app, "SELECT enrollment_status, enrolled_at FROM users WHERE email=?", (email,), one=True)[:]


def setup_customers(client, app):
    create_staff(client, app)
    maria = register_customer(client, app)
    logout(client)
    guest_book(client, email="guest@test.io")
    login(client, "broker@test.io", "Broker12345")
    return maria


def change(client, cid, status, date=""):
    return post(client, f"/staff/customers/{cid}", {"action": "enrollment", "enrollment_status": status,
                                                    "enrolled_at": date}, follow_redirects=True)


def test_new_customers_and_guests_start_not_enrolled(client, app):
    setup_customers(client, app)
    assert status_of(app, "maria@test.io") == ("not_enrolled", None)
    assert status_of(app, "guest@test.io") == ("not_enrolled", None)


def test_status_rules_and_audit(client, app):
    maria = setup_customers(client, app)
    cid = maria["id"]
    # Enrolled without a date -> today
    change(client, cid, "enrolled")
    assert status_of(app, "maria@test.io") == ("enrolled", today(app).isoformat())
    # Saving Enrolled again without a date keeps the existing date
    change(client, cid, "enrolled")
    assert status_of(app, "maria@test.io")[1] == today(app).isoformat()
    # Staff can set the exact date
    change(client, cid, "enrolled", "2026-11-15")
    assert status_of(app, "maria@test.io") == ("enrolled", "2026-11-15")
    # Processing clears the date
    change(client, cid, "processing")
    assert status_of(app, "maria@test.io") == ("processing", None)
    # A date sent with a non-enrolled status is ignored
    change(client, cid, "not_enrolled", "2026-11-01")
    assert status_of(app, "maria@test.io") == ("not_enrolled", None)
    # Bad input is refused and changes nothing
    for bad_status, bad_date in [("cancelled", ""), ("enrolled", "2026-13-40"), ("enrolled", "12/01/2026"),
                                 ("enrolled", (today(app) + timedelta(days=400)).isoformat()), ("enrolled", "1980-01-01")]:
        r = change(client, cid, bad_status, bad_date)
        assert status_of(app, "maria@test.io") == ("not_enrolled", None), (bad_status, bad_date)
    entries = [r["details"] for r in db(app, "SELECT details FROM audit_log WHERE action='enrollment_status_changed' ORDER BY id")]
    assert len(entries) == 4
    assert "Not Enrolled → Enrolled" in entries[0] and "Nov 15, 2026" in entries[1] and "Enrolled → Processing" in entries[2]
    assert all(f"(customer #{cid})" in e for e in entries)
    assert db(app, "SELECT username FROM audit_log WHERE action='enrollment_status_changed'", one=True)[0] == "broker@test.io"
    page = client.get(f"/staff/customers/{cid}").data
    assert b"Enrollment history (4)" in page


def test_customers_list_badges_dates_and_filters(client, app):
    maria = setup_customers(client, app)
    guest = db(app, "SELECT id FROM users WHERE email='guest@test.io'", one=True)[0]
    change(client, maria["id"], "enrolled", "2026-12-04")
    change(client, guest, "processing")
    page = client.get("/staff/customers").data.decode()
    assert 'badge-enr-enrolled">Enrolled<' in page and ">Dec 4, 2026</td>" in page
    assert 'badge-enr-processing">Processing<' in page
    assert "Enrolled since" in page
    assert 'pill-all on' in page and 'All <span class="pill-count">2</span>' in page
    assert 'Enrolled <span class="pill-count">1</span>' in page and 'Processing <span class="pill-count">1</span>' in page
    assert 'Not Enrolled <span class="pill-count">0</span>' in page
    enrolled_only = client.get("/staff/customers?enrollment=enrolled").data.decode()
    assert "maria@test.io" in enrolled_only and "guest@test.io" not in enrolled_only
    processing_only = client.get("/staff/customers?enrollment=processing").data.decode()
    assert "guest@test.io" in processing_only and "maria@test.io" not in processing_only
    assert "No customers match" in client.get("/staff/customers?enrollment=not_enrolled").data.decode()
    # Counts follow the search box
    searched = client.get("/staff/customers?q=Gina").data.decode()
    assert 'All <span class="pill-count">1</span>' in searched and 'Enrolled <span class="pill-count">0</span>' in searched
    # Unknown filter value is ignored
    assert client.get("/staff/customers?enrollment=bogus").status_code == 200


def test_only_staff_with_customer_permission_can_change(client, app):
    maria = setup_customers(client, app)
    logout(client)
    create_staff(client, app, email="cal@test.io", perms=("appointments",))
    login(client, "cal@test.io", "Broker12345")
    r = post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "enrolled"})
    assert r.status_code == 403 and status_of(app, "maria@test.io")[0] == "not_enrolled"
    logout(client)
    login(client, "maria@test.io", "Secret12345")
    r = post(client, f"/staff/customers/{maria['id']}", {"action": "enrollment", "enrollment_status": "enrolled"})
    assert r.status_code == 403


def test_backup_includes_enrollment_json_and_csv(client, app):
    maria = setup_customers(client, app)
    change(client, maria["id"], "enrolled", "2026-10-01")
    with app.app_context():
        info = bk.create_backup("manual", True, "test")
    with zipfile.ZipFile(path_of(app, info["name"])) as zf:
        users = json.loads(zf.read("data.json"))["users"]
        m = next(u for u in users if u["email"] == "maria@test.io")
        assert m["enrollment_status"] == "enrolled" and m["enrolled_at"] == "2026-10-01"
        rows = list(csv.DictReader(io.StringIO(zf.read("customers.csv").decode())))
        r = next(x for x in rows if x["email"] == "maria@test.io")
        assert r["enrollment_status"] == "enrolled" and r["enrolled_at"] == "2026-10-01"
        assert all(x["email"] != "admin@test.io" for x in rows)          # customers only
    # Round trip keeps the stage and date
    change(client, maria["id"], "processing")
    with app.app_context():
        bk.restore_backup(path_of(app, info["name"]))
    assert status_of(app, "maria@test.io") == ("enrolled", "2026-10-01")


def _broken_backup(app, tmp_path, sql):
    with app.app_context():
        info = bk.create_backup("manual", True, "test")
    out = str(tmp_path / "bad.zip")
    _rezip(path_of(app, info["name"]), out, mutate_db=lambda c: c.execute(sql))
    with zipfile.ZipFile(out) as zf:
        sha = hashlib.sha256(zf.read("database.sqlite")).hexdigest()
    fixed = out + "2"
    _rezip(out, fixed, manifest_edit=lambda m: m.update(database_sha256=sha))
    return fixed


@pytest.mark.parametrize("sql, message", [
    ("UPDATE users SET enrollment_status='cancelled' WHERE role='customer'", "unknown enrollment status"),
    ("UPDATE users SET enrollment_status='enrolled', enrolled_at='2026-02-31' WHERE role='customer'", "invalid enrollment date"),
    ("UPDATE users SET enrollment_status='enrolled', enrolled_at='Dec 4' WHERE role='customer'", "invalid enrollment date"),
])
def test_restore_validates_enrollment(client, app, tmp_path, sql, message):
    maria = setup_customers(client, app)
    change(client, maria["id"], "processing")
    bad = _broken_backup(app, tmp_path, sql)
    with app.app_context():
        with pytest.raises(bk.BackupError, match=message):
            bk.restore_backup(bad)
    assert status_of(app, "maria@test.io") == ("processing", None)        # nothing changed


def test_restore_normalises_stray_dates_and_old_backups(client, app, tmp_path):
    maria = setup_customers(client, app)
    stray = _broken_backup(app, tmp_path, "UPDATE users SET enrollment_status='processing', enrolled_at='2026-01-05'"
                                          " WHERE role='customer'")
    with app.app_context():
        bk.restore_backup(stray)
    assert status_of(app, "maria@test.io") == ("processing", None)
    # A backup from before enrollment tracking existed restores everyone as Not Enrolled
    old = _broken_backup(app, tmp_path, "ALTER TABLE users DROP COLUMN enrolled_at")
    old2 = str(tmp_path / "older.zip")
    _rezip(old, old2, mutate_db=lambda c: (c.execute("DROP INDEX IF EXISTS ix_users_enrollment"),
                                           c.execute("ALTER TABLE users DROP COLUMN enrollment_status")))
    with zipfile.ZipFile(old2) as zf:
        sha = hashlib.sha256(zf.read("database.sqlite")).hexdigest()
    old3 = old2 + "3"
    _rezip(old2, old3, manifest_edit=lambda m: m.update(database_sha256=sha))
    with app.app_context():
        bk.restore_backup(old3)
    assert status_of(app, "maria@test.io") == ("not_enrolled", None)


def test_existing_database_gets_enrollment_columns(tmp_path):
    from broker import create_app
    base = {"TESTING": True, "DATA_DIR": str(tmp_path), "SECRET_KEY": "t", "ENABLE_SCHEDULER": False}
    create_app(dict(base))
    conn = sqlite3.connect(tmp_path / "broker.db")
    conn.execute("DROP INDEX ix_users_enrollment")
    conn.execute("ALTER TABLE users DROP COLUMN enrolled_at")
    conn.execute("ALTER TABLE users DROP COLUMN enrollment_status")
    conn.commit(); conn.close()
    create_app(dict(base))
    cols = {r[1] for r in sqlite3.connect(tmp_path / "broker.db").execute("PRAGMA table_info(users)")}
    assert {"enrollment_status", "enrolled_at"} <= cols
