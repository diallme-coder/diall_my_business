"""Backup, export, import (restore with rollback), scheduling and cron endpoint."""
import hashlib
import io
import json
import os
import sqlite3
import zipfile

import pytest

from broker import backup as bk
from test_app import app, book, client, create_staff, db, login, logout, post, register_customer  # noqa: F401


def admin(client):
    login(client, "admin@test.io", "Admin12345!")


def seed_data(client, app):
    create_staff(client, app)
    c = register_customer(client, app)
    appt_id, _ = book(client)
    post(client, "/portal/documents", {"category": "income", "files": [(io.BytesIO(b"%PDF-1.4 w2"), "w2.pdf")]},
         content_type="multipart/form-data")
    logout(client)
    return c, appt_id


def counts(app):
    return {t: db(app, f"SELECT COUNT(*) FROM {t}", one=True)[0] for t in ("users", "appointments", "documents")}


def make_backup(app, include_documents=True, kind="manual"):
    with app.app_context():
        return bk.create_backup(kind, include_documents, "test")


def path_of(app, name):
    with app.app_context():
        return os.path.join(bk.backup_dir(), name)


def test_backup_contents(client, app):
    seed_data(client, app)
    admin(client)
    r = post(client, "/admin/backups/create", {"include_documents": "1"})
    assert r.status_code == 302
    with app.app_context():
        items = bk.list_backups()
    assert len(items) == 1 and items[0]["kind"] == "manual" and items[0]["includes_documents"]
    with zipfile.ZipFile(path_of(app, items[0]["name"])) as zf:
        names = zf.namelist()
        assert "database.sqlite" in names and "manifest.json" in names and "data.json" in names
        assert any(n.startswith("documents/") and n.endswith(".pdf") for n in names)
        data = json.loads(zf.read("data.json"))
        assert "password_hash" not in data["users"][0] and "tokens" not in data or all("token_hash" not in t for t in data["tokens"])
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["tables"]["appointments"] == 1
        assert hashlib.sha256(zf.read("database.sqlite")).hexdigest() == manifest["database_sha256"]
    assert db(app, "SELECT COUNT(*) FROM audit_log WHERE action='backup_created'", one=True)[0] == 1


def test_export_downloads_zip_for_external_disk(client, app):
    seed_data(client, app)
    admin(client)
    r = post(client, "/admin/backups/export", {"include_documents": "1"})
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert "attachment" in r.headers["Content-Disposition"] and r.headers["X-Backup-Name"].endswith("-manual.zip")
    with zipfile.ZipFile(io.BytesIO(r.data)) as zf:
        assert json.loads(zf.read("manifest.json"))["app"] == "diall_my_business"
    name = r.headers["X-Backup-Name"]
    assert client.get(f"/admin/backups/{name}/download").status_code == 200
    assert client.get("/admin/backups/..%2F..%2Fbroker.db/download").status_code == 404


def test_restore_round_trip(client, app):
    c, appt_id = seed_data(client, app)
    before = counts(app)
    info = make_backup(app)
    # Change data after the backup
    register_customer(client, app, email="later@test.io")
    logout(client)
    with app.app_context():
        from broker.db import execute
        execute("UPDATE appointments SET status='cancelled' WHERE id=?", (appt_id,))
        doc = query_one("SELECT * FROM documents LIMIT 1")
        os.remove(os.path.join(app.config["UPLOAD_DIR"], doc["stored_name"]))
    admin(client)
    r = post(client, f"/admin/backups/{info['name']}/restore", {"confirm": "RESTORE", "password": "Admin12345!"},
             follow_redirects=True)
    assert b"Restore complete" in r.data
    assert counts(app) == before
    assert db(app, "SELECT status FROM appointments WHERE id=?", (appt_id,), one=True)[0] == "pending"
    assert db(app, "SELECT COUNT(*) FROM users WHERE email='later@test.io'", one=True)[0] == 0
    doc = db(app, "SELECT * FROM documents LIMIT 1", one=True)
    assert os.path.exists(os.path.join(app.config["UPLOAD_DIR"], doc["stored_name"]))     # file is back
    with app.app_context():
        kinds = [b["kind"] for b in bk.list_backups()]
    assert "pre-restore" in kinds                                                          # safety copy made
    actions = {r["action"] for r in db(app, "SELECT action FROM audit_log")}
    assert {"backup_restored", "register"} <= actions                                      # audit trail kept


def query_one(sql):
    from broker.db import query
    return query(sql, one=True)


def test_restore_rolls_back_on_error(client, app):
    seed_data(client, app)
    info = make_backup(app)
    register_customer(client, app, email="after@test.io")
    logout(client)
    before = counts(app)
    with app.app_context():
        with pytest.raises(bk.BackupError):
            bk.restore_backup(path_of(app, info["name"]), fail_after_table="appointments")
    assert counts(app) == before                                   # nothing changed
    assert db(app, "SELECT COUNT(*) FROM users WHERE email='after@test.io'", one=True)[0] == 1


def _rezip(src, dst, mutate_db=None, extra=None, manifest_edit=None):
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "database.sqlite" and mutate_db:
                tmp = dst + ".db"
                open(tmp, "wb").write(data)
                conn = sqlite3.connect(tmp)
                mutate_db(conn)
                conn.commit(); conn.close()
                data = open(tmp, "rb").read()
                os.remove(tmp)
            if item.filename == "manifest.json" and manifest_edit:
                m = json.loads(data); manifest_edit(m); data = json.dumps(m).encode()
            zout.writestr(item.filename, data)
        for name, data in (extra or {}).items():
            zout.writestr(name, data)


def test_damaged_or_unsafe_backups_are_refused(client, app, tmp_path):
    seed_data(client, app)
    info = make_backup(app)
    src = path_of(app, info["name"])
    before = counts(app)
    cases = {
        "not-a-zip": None,
        "path-traversal": dict(extra={"../../evil.py": b"x"}),
        "tampered-db": dict(mutate_db=lambda c: c.execute("UPDATE users SET first_name='X'")),
        "no-admin": dict(mutate_db=lambda c: c.execute("UPDATE users SET role='customer' WHERE role='admin'"),
                         manifest_edit=None),
    }
    for label, opts in cases.items():
        bad = str(tmp_path / f"{label}.zip")
        if opts is None:
            open(bad, "wb").write(b"hello")
        else:
            _rezip(src, bad, **opts)
            if label == "no-admin":   # make the checksum valid so the admin check itself is tested
                with zipfile.ZipFile(bad) as zf:
                    sha = hashlib.sha256(zf.read("database.sqlite")).hexdigest()
                _rezip(bad, bad + "2", manifest_edit=lambda m: m.update(database_sha256=sha))
                bad = bad + "2"
        with app.app_context():
            with pytest.raises(bk.BackupError):
                bk.restore_backup(bad)
        assert counts(app) == before, label


def test_older_backup_missing_new_columns_still_restores(client, app, tmp_path):
    seed_data(client, app)
    info = make_backup(app)
    old = str(tmp_path / "old.zip")
    _rezip(path_of(app, info["name"]), old,
           mutate_db=lambda c: (c.execute("DROP INDEX IF EXISTS ix_appt_manage_token"),
                                c.execute("ALTER TABLE appointments DROP COLUMN soa_products")))
    with zipfile.ZipFile(old) as zf:
        sha = hashlib.sha256(zf.read("database.sqlite")).hexdigest()
    fixed = old + "2"
    _rezip(old, fixed, manifest_edit=lambda m: m.update(database_sha256=sha))
    with app.app_context():
        result = bk.restore_backup(fixed)
    assert result["restored"]["appointments"] == 1
    assert db(app, "SELECT soa_products FROM appointments", one=True)[0] == ""


def test_restore_requires_confirmation_and_password(client, app):
    seed_data(client, app)
    info = make_backup(app)
    register_customer(client, app, email="keep@test.io")
    logout(client)
    admin(client)
    post(client, f"/admin/backups/{info['name']}/restore", {"confirm": "restore", "password": "Admin12345!"})
    post(client, f"/admin/backups/{info['name']}/restore", {"confirm": "RESTORE", "password": "wrong"})
    assert db(app, "SELECT COUNT(*) FROM users WHERE email='keep@test.io'", one=True)[0] == 1


def test_import_upload_from_external_disk(client, app):
    seed_data(client, app)
    admin(client)
    exported = post(client, "/admin/backups/export", {"include_documents": "1"}).data
    logout(client)
    register_customer(client, app, email="gone@test.io")
    logout(client)
    admin(client)
    r = post(client, "/admin/backups/import", {"backup": (io.BytesIO(exported), "my-backup.zip"), "confirm": "RESTORE",
                                               "password": "Admin12345!"}, content_type="multipart/form-data",
             follow_redirects=True)
    assert b"Restore complete" in r.data
    assert db(app, "SELECT COUNT(*) FROM users WHERE email='gone@test.io'", one=True)[0] == 0
    r = post(client, "/admin/backups/import", {"backup": (io.BytesIO(b"PK\x03\x04junk"), "x.zip"), "confirm": "RESTORE",
                                               "password": "Admin12345!"}, content_type="multipart/form-data",
             follow_redirects=True)
    assert b"not a backup" in r.data


def test_cron_endpoint(client, app):
    seed_data(client, app)
    url = "/api/backups/cron"
    assert client.post(url).status_code == 404                       # off until a token is configured
    app.config["BACKUP_CRON_TOKEN"] = "s3cret-token-value-1234567890"
    assert client.post(url, headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = {"Authorization": "Bearer s3cret-token-value-1234567890"}
    with app.app_context():
        from broker.core import save_settings
        with app.test_request_context():
            save_settings({"backup_keep": 2})
    for _ in range(3):
        r = client.post(url, headers=ok)
        assert r.status_code == 200 and r.get_json()["status"] == "ok"
    with app.app_context():
        scheduled = [b for b in bk.list_backups() if b["kind"] == "scheduled"]
    assert len(scheduled) == 2                                         # pruned to "keep"


def test_in_app_schedule_runs_once_per_day(client, app):
    from datetime import datetime
    from broker.scheduler import run_backup_if_due
    seed_data(client, app)
    with app.app_context():
        from broker.core import agency_tz, get_settings
        s = dict(get_settings(), backup_time="00:00")
        assert bk.scheduled_backup_due(datetime.now(agency_tz()), s)
    with app.test_request_context():
        from broker.core import save_settings
        save_settings({"backup_time": "00:00", "backup_schedule_enabled": True})
    with app.app_context():
        first = run_backup_if_due()
    with app.app_context():
        second = run_backup_if_due()
    assert first and second is None
    with app.app_context():
        assert len([b for b in bk.list_backups() if b["kind"] == "scheduled"]) == 1


def test_only_admins_can_use_backups(client, app):
    create_staff(client, app, perms=("appointments", "all_appointments", "customers", "documents", "email", "users",
                                     "cms", "audit"))
    login(client, "broker@test.io", "Broker12345")
    assert client.get("/admin/backups").status_code == 403
    assert post(client, "/admin/backups/export", {}).status_code == 403
    logout(client)
    assert client.get("/admin/backups").status_code == 302
    register_customer(client, app)
    assert client.get("/admin/backups").status_code == 403
