"""Database backup, export, import (restore) and scheduled backups.

A backup is one .zip file:
    manifest.json     what is inside, when, by whom, checksums
    database.sqlite   consistent snapshot of the whole database (SQLite online-backup API)
    data.json         readable export of every table (passwords and login tokens left out)
    documents/...     customer documents (optional)
    media/...         website images and logo

Restoring ("import") happens in ONE database transaction: if anything fails, nothing changes.
A safety backup of the current data is always taken first.
"""
import csv
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from flask import current_app

from .db import connect

APP_NAME = "diall_my_business"
FORMAT_VERSION = 1
NAME_RE = re.compile(r"^broker-backup-\d{8}-\d{6}-(manual|scheduled|pre-restore|upload)(-\d+)?\.zip$")

# Insert order respects foreign keys (parents first).
TABLES = ["users", "settings", "marketing_reviews", "pages", "email_templates", "appointments", "tokens", "appointment_notes",
          "customer_notes", "documents", "notifications", "email_log", "calendar_connections", "audit_log"]
# Left out of the readable data.json (still inside database.sqlite, which is needed to restore logins).
SECRET_COLUMNS = {"users": {"password_hash"}, "tokens": {"token_hash"},
                  "calendar_connections": {"access_token", "refresh_token"}}
ALLOWED_ENTRY = re.compile(r"^(manifest\.json|database\.sqlite|data\.json|customers\.csv|(documents|media)/[A-Za-z0-9_./-]+)$")
ENROLLMENT_VALUES = ("not_enrolled", "processing", "enrolled")
CUSTOMER_CSV_FIELDS = ["id", "first_name", "last_name", "email", "phone", "preferred_language", "enrollment_status",
                       "enrolled_at", "enrolled_plan", "enrolled_plan_name", "is_guest", "email_verified", "is_active",
                       "created_at"]


def _customers_csv(users):
    """Spreadsheet-friendly customer list (with enrollment stage and date) inside each backup."""
    from .core import csv_safe, plan_name
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(CUSTOMER_CSV_FIELDS)
    for u in users:
        if u.get("role") == "customer":
            row = dict(u, enrolled_plan_name=plan_name(u.get("enrolled_plan") or ""))
            w.writerow([csv_safe(row.get(k, "")) for k in CUSTOMER_CSV_FIELDS])
    return buf.getvalue()


def _validate_enrollment(conn):
    """Refuse a backup whose enrollment data is invalid (checked on the backup copy before anything changes)."""
    cols = {r[1] for r in conn.execute("PRAGMA bk.table_info(users)")}
    if "enrollment_status" not in cols:
        return   # older backup: customers restore as Not Enrolled
    marks = ",".join("?" for _ in ENROLLMENT_VALUES)
    bad = conn.execute(f"SELECT COUNT(*) FROM bk.users WHERE enrollment_status NOT IN ({marks})",
                       ENROLLMENT_VALUES).fetchone()[0]
    if bad:
        raise BackupError(f"The backup has {bad} customer(s) with an unknown enrollment status.")
    if "enrolled_at" in cols:
        bad_dates = conn.execute(
            "SELECT COUNT(*) FROM bk.users WHERE enrolled_at IS NOT NULL AND enrolled_at <> ''"
            " AND (length(enrolled_at) <> 10 OR date(enrolled_at) IS NULL OR date(enrolled_at) <> enrolled_at)"
        ).fetchone()[0]
        if bad_dates:
            raise BackupError(f"The backup has {bad_dates} customer(s) with an invalid enrollment date.")
    if "enrolled_plan" in cols:
        from .core import PLAN_CATALOG
        keys = list(PLAN_CATALOG) + [""]
        marks = ",".join("?" for _ in keys)
        bad_plans = conn.execute(f"SELECT COUNT(*) FROM bk.users WHERE enrolled_plan NOT IN ({marks})", keys).fetchone()[0]
        if bad_plans:
            raise BackupError(f"The backup has {bad_plans} customer(s) with an unknown plan.")
MAX_ENTRIES = 200_000


class BackupError(Exception):
    pass


def backup_dir():
    path = current_app.config.get("BACKUP_DIR") or os.path.join(current_app.config["DATA_DIR"], "backups")
    os.makedirs(path, exist_ok=True)
    return path


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _tree_size(path):
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


@contextmanager
def operation_lock(timeout=0):
    """Only one backup or restore at a time, across all web workers."""
    lock = os.path.join(backup_dir(), ".lock")
    deadline = time.time() + timeout
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            # A lock older than 2 hours was left by a crashed process.
            if time.time() - os.path.getmtime(lock) > 7200:
                os.remove(lock)
                continue
            if time.time() >= deadline:
                raise BackupError("Another backup or restore is already running. Please try again in a few minutes.")
            time.sleep(1)
    try:
        yield
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Create / export
# ---------------------------------------------------------------------------
def create_backup(kind="manual", include_documents=True, created_by="system"):
    """Create a backup zip in the backups folder and return its metadata."""
    if kind not in ("manual", "scheduled", "pre-restore", "upload"):
        raise BackupError("Unknown backup type.")
    cfg = current_app.config
    folder = backup_dir()
    needed = os.path.getsize(cfg["DATABASE"]) * 2 + _tree_size(cfg["MEDIA_DIR"])
    if include_documents:
        needed += _tree_size(cfg["UPLOAD_DIR"])
    if shutil.disk_usage(folder).free < needed + 50 * 1024 * 1024:
        raise BackupError("Not enough free disk space for a backup. Delete old backups or enlarge the disk.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    name = f"broker-backup-{stamp}-{kind}.zip"
    n = 1
    while os.path.exists(os.path.join(folder, name)):
        n += 1
        name = f"broker-backup-{stamp}-{kind}-{n}.zip"
    final = os.path.join(folder, name)

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        snap = os.path.join(tmp, "database.sqlite")
        src = connect(cfg["DATABASE"])
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)            # consistent copy even while the site is in use
        finally:
            dst.close()
            src.close()
        check = sqlite3.connect(snap)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise BackupError("The database snapshot failed its integrity check.")
            check.row_factory = sqlite3.Row
            counts, data = {}, {}
            for table in TABLES:
                try:
                    rows = check.execute(f"SELECT * FROM {table}").fetchall()
                except sqlite3.OperationalError:
                    continue
                hidden = SECRET_COLUMNS.get(table, set())
                counts[table] = len(rows)
                data[table] = [{k: r[k] for k in r.keys() if k not in hidden} for r in rows]
        finally:
            check.close()

        files = 0
        part = final + ".part"
        with zipfile.ZipFile(part, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.write(snap, "database.sqlite")
            zf.writestr("data.json", json.dumps(data, default=str))
            zf.writestr("customers.csv", _customers_csv(data.get("users", [])))
            folders = [("media", cfg["MEDIA_DIR"])] + ([("documents", cfg["UPLOAD_DIR"])] if include_documents else [])
            for prefix, base in folders:
                for root, _dirs, fnames in os.walk(base):
                    for f in fnames:
                        full = os.path.join(root, f)
                        rel = os.path.relpath(full, base).replace(os.sep, "/")
                        zf.write(full, f"{prefix}/{rel}", compress_type=zipfile.ZIP_STORED)
                        files += 1
            manifest = {
                "app": APP_NAME, "format_version": FORMAT_VERSION, "kind": kind,
                "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "created_by": created_by, "includes_documents": include_documents,
                "database_sha256": _sha256(snap), "tables": counts, "files": files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        os.replace(part, final)   # appears only when complete
    manifest["name"] = name
    manifest["size"] = os.path.getsize(final)
    return manifest


def read_manifest(path):
    try:
        with zipfile.ZipFile(path) as zf:
            return json.loads(zf.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, OSError):
        return None


def list_backups():
    folder = backup_dir()
    out = []
    for name in sorted(os.listdir(folder), reverse=True):
        if not NAME_RE.match(name):
            continue
        path = os.path.join(folder, name)
        m = read_manifest(path) or {}
        out.append({"name": name, "size": os.path.getsize(path), "kind": m.get("kind", "?"),
                    "created_at": m.get("created_at", ""), "created_by": m.get("created_by", ""),
                    "includes_documents": m.get("includes_documents"), "tables": m.get("tables", {}),
                    "valid": bool(m)})
    return out


def backup_path(name):
    """Safe path to a stored backup, or None (blocks ../ and unknown names)."""
    if not name or not NAME_RE.match(name):
        return None
    path = os.path.join(backup_dir(), name)
    return path if os.path.isfile(path) else None


def delete_backup(name):
    path = backup_path(name)
    if not path:
        raise BackupError("Backup not found.")
    os.remove(path)


def prune(kind, keep):
    """Keep the newest `keep` backups of one kind; delete older ones. Returns deleted names."""
    items = [b for b in list_backups() if b["kind"] == kind]
    removed = []
    for b in items[max(int(keep), 1):]:
        os.remove(os.path.join(backup_dir(), b["name"]))
        removed.append(b["name"])
    return removed


# ---------------------------------------------------------------------------
# Import / restore
# ---------------------------------------------------------------------------
def _extract(zip_path, dest):
    """Extract a backup safely: known file names only, no ../ paths, size and count limits."""
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise BackupError("This file is not a valid backup (.zip) file.")
    with zf:
        entries = zf.infolist()
        if len(entries) > MAX_ENTRIES:
            raise BackupError("The backup contains too many files.")
        names = {e.filename for e in entries}
        if "manifest.json" not in names or "database.sqlite" not in names:
            raise BackupError("This zip file is not a backup from this application.")
        total = sum(e.file_size for e in entries)
        if shutil.disk_usage(dest).free < total + 50 * 1024 * 1024:
            raise BackupError("Not enough free disk space to restore this backup.")
        for e in entries:
            name = e.filename
            if e.is_dir():
                continue
            if (not ALLOWED_ENTRY.match(name) or ".." in name.split("/") or name.startswith("/")
                    or "\\" in name):
                raise BackupError(f"The backup contains an unexpected file: {name[:80]}")
            target = os.path.realpath(os.path.join(dest, name))
            if not target.startswith(os.path.realpath(dest) + os.sep):
                raise BackupError("The backup contains an unsafe file path.")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(e) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
    try:
        manifest = json.loads(open(os.path.join(dest, "manifest.json"), encoding="utf-8").read())
    except (OSError, json.JSONDecodeError):
        raise BackupError("The backup's manifest is unreadable.")
    if manifest.get("app") != APP_NAME:
        raise BackupError("This backup was made by a different application.")
    if int(manifest.get("format_version", 0)) > FORMAT_VERSION:
        raise BackupError("This backup was made by a newer version of the application. Update the app first.")
    db_file = os.path.join(dest, "database.sqlite")
    if _sha256(db_file) != manifest.get("database_sha256"):
        raise BackupError("The backup's database does not match its checksum; the file may be damaged.")
    check = sqlite3.connect(db_file)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("The backup's database is damaged (integrity check failed).")
    finally:
        check.close()
    return manifest, db_file


def _columns(conn, schema, table):
    return [r[1] for r in conn.execute(f"PRAGMA {schema}.table_info({table})")]


def restore_backup(zip_path, created_by="system", fail_after_table=None):
    """Replace all data with the backup's data in one transaction. Rolls back on any error.

    Returns a summary dict. `fail_after_table` exists only so tests can prove the rollback.
    """
    cfg = current_app.config
    with operation_lock(timeout=5):
        with tempfile.TemporaryDirectory(dir=cfg["DATA_DIR"]) as tmp:
            manifest, db_file = _extract(zip_path, tmp)

            # Safety net: snapshot the current data before touching anything.
            safety = _create_backup_unlocked("pre-restore", True, created_by)

            conn = connect(cfg["DATABASE"])
            conn.isolation_level = None          # we control the transaction ourselves
            restored = {}
            try:
                conn.execute("ATTACH DATABASE ? AS bk", (db_file,))
                backup_tables = {r[0] for r in conn.execute("SELECT name FROM bk.sqlite_master WHERE type='table'")}
                _validate_enrollment(conn)
                keep_audit = conn.execute("SELECT COUNT(*) FROM main.audit_log").fetchone()[0] > 0
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute("PRAGMA defer_foreign_keys = ON")
                    for table in reversed(TABLES):
                        if table == "audit_log" and keep_audit:
                            continue   # the audit trail is never rolled back
                        if table in backup_tables:
                            conn.execute(f"DELETE FROM main.{table}")
                    for table in TABLES:
                        if table not in backup_tables or (table == "audit_log" and keep_audit):
                            continue
                        cols = [c for c in _columns(conn, "main", table) if c in set(_columns(conn, "bk", table))]
                        col_sql = ", ".join(f'"{c}"' for c in cols)
                        conn.execute(f"INSERT INTO main.{table} ({col_sql}) SELECT {col_sql} FROM bk.{table}")
                        restored[table] = conn.execute(f"SELECT COUNT(*) FROM main.{table}").fetchone()[0]
                        if fail_after_table == table:
                            raise BackupError("Simulated failure (test)")
                    conn.execute("UPDATE main.users SET enrolled_at = NULL WHERE enrollment_status <> 'enrolled'"
                                 " AND enrolled_at IS NOT NULL")
                    conn.execute("UPDATE main.users SET enrolled_at = NULL WHERE enrolled_at = ''")
                    if not conn.execute("SELECT COUNT(*) FROM main.users WHERE role='admin' AND is_active=1").fetchone()[0]:
                        raise BackupError("The backup has no active administrator; restoring it would lock everyone out.")
                    problems = conn.execute("PRAGMA main.foreign_key_check").fetchall()
                    if problems:
                        raise BackupError(f"The backup has {len(problems)} broken record links.")
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            finally:
                try:
                    conn.execute("DETACH DATABASE bk")
                except sqlite3.Error:
                    pass
                conn.close()

            # Database committed: now swap in the files (documents only if the backup has them).
            swaps = [("media", cfg["MEDIA_DIR"])]
            if manifest.get("includes_documents"):
                swaps.append(("documents", cfg["UPLOAD_DIR"]))
            for prefix, live in swaps:
                incoming = os.path.join(tmp, prefix)
                os.makedirs(incoming, exist_ok=True)
                old = f"{live}.before-restore-{int(time.time())}"
                os.replace(live, old)
                try:
                    os.replace(incoming, live)
                except OSError:
                    os.replace(old, live)
                    raise BackupError("Files could not be swapped in; the previous files were kept. "
                                      f"Your data before the restore is saved as {safety['name']}.")
                shutil.rmtree(old, ignore_errors=True)
    return {"restored": restored, "safety_backup": safety["name"], "manifest": manifest}


def _create_backup_unlocked(kind, include_documents, created_by):
    return create_backup(kind=kind, include_documents=include_documents, created_by=created_by)


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------
def run_scheduled_backup(created_by="scheduler"):
    """Create a scheduled backup and delete old ones beyond the 'keep' setting."""
    from .core import get_settings
    s = get_settings()
    with operation_lock(timeout=60):
        info = create_backup("scheduled", bool(s.get("backup_include_documents", True)), created_by)
        info["pruned"] = prune("scheduled", int(s.get("backup_keep", 7) or 7))
        prune("pre-restore", 5)
    return info


def scheduled_backup_due(now_local, settings):
    if not settings.get("backup_schedule_enabled"):
        return False
    try:
        hh, mm = map(int, str(settings.get("backup_time", "02:00")).split(":"))
    except ValueError:
        hh, mm = 2, 0
    if (now_local.hour, now_local.minute) < (hh, mm):
        return False
    return settings.get("backup_last_run_date") != now_local.date().isoformat()


def claim_scheduled_run(date_str):
    """Atomically mark today's run as taken, so only one worker runs it."""
    from .db import get_db
    db = get_db()
    row = db.execute("SELECT value FROM settings WHERE key='backup_last_run_date'").fetchone()
    old = row[0] if row else None
    new = json.dumps(date_str)
    if old is None:
        cur = db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('backup_last_run_date', ?)", (new,))
    else:
        cur = db.execute("UPDATE settings SET value=? WHERE key='backup_last_run_date' AND value=?", (new, old))
    db.commit()
    from flask import g
    g.pop("settings", None)
    return cur.rowcount == 1 and old != new


def next_run_label(settings):
    from .core import agency_tz
    if not settings.get("backup_schedule_enabled"):
        return "Off"
    now = datetime.now(timezone.utc).astimezone(agency_tz())
    hh, mm = map(int, str(settings.get("backup_time", "02:00")).split(":"))
    nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if nxt <= now and settings.get("backup_last_run_date") == now.date().isoformat():
        nxt += timedelta(days=1)
    elif nxt <= now:
        return "Within the next few minutes"
    return f"{nxt.strftime('%a %b')} {nxt.day}, {nxt.hour % 12 or 12}:{nxt.minute:02d} {'AM' if nxt.hour < 12 else 'PM'} {nxt.tzname()}"
