"""Backup, export, import (restore) and schedule screens, plus the cron endpoint."""
import hmac
import os
from datetime import datetime, timezone

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request,
                   send_file, url_for)

from .. import backup as bk
from ..core import audit, get_settings, notify, save_settings
from ..db import query
from ..security import _policy, role_required, verify_password

bp = Blueprint("backups", __name__)
admin_required = role_required("admin")
CONFIRM_WORD = "RESTORE"


def _status():
    items = bk.list_backups()
    s = get_settings()
    usage = __import__("shutil").disk_usage(bk.backup_dir())
    return {
        "items": items,
        "last": items[0] if items else None,
        "next_run": bk.next_run_label(s),
        "free_gb": usage.free / 1024 ** 3,
        "used_bytes": sum(i["size"] for i in items),
        "cron_enabled": bool(current_app.config["BACKUP_CRON_TOKEN"]),
        "cron_url": f"{current_app.config['PUBLIC_BASE_URL']}/api/backups/cron",
        "max_upload_mb": current_app.config["BACKUP_MAX_UPLOAD_MB"],
    }


@bp.route("/admin/backups")
@admin_required
def index():
    return render_template("admin/backups.html", **_status(), confirm_word=CONFIRM_WORD)


@bp.route("/admin/backups/create", methods=["POST"])
@admin_required
def create():
    """Save a backup on the server."""
    try:
        with bk.operation_lock(timeout=5):
            info = bk.create_backup("manual", bool(request.form.get("include_documents")), g.user["email"])
            bk.prune("manual", 10)
    except bk.BackupError as exc:
        flash(str(exc), "error")
        return redirect(url_for("backups.index"))
    audit("backup_created", "cms", f"Manual backup {info['name']} ({info['size'] // 1024} KB) saved on the server")
    flash(f"Backup {info['name']} saved on the server.", "success")
    return redirect(url_for("backups.index"))


@bp.route("/admin/backups/export", methods=["POST"])
@admin_required
def export():
    """Create a backup and send it to the browser (to save on an external disk)."""
    try:
        with bk.operation_lock(timeout=5):
            info = bk.create_backup("manual", bool(request.form.get("include_documents")), g.user["email"])
            bk.prune("manual", 10)
    except bk.BackupError as exc:
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify({"error": str(exc)}), 409
        flash(str(exc), "error")
        return redirect(url_for("backups.index"))
    audit("backup_exported", "cms", f"Backup {info['name']} ({info['size'] // 1024} KB) downloaded for external storage")
    resp = send_file(os.path.join(bk.backup_dir(), info["name"]), mimetype="application/zip",
                     as_attachment=True, download_name=info["name"])
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Backup-Name"] = info["name"]
    return resp


@bp.route("/admin/backups/<name>/download")
@admin_required
def download(name):
    path = bk.backup_path(name)
    if not path:
        abort(404)
    audit("backup_downloaded", "cms", f"Backup {name} downloaded")
    resp = send_file(path, mimetype="application/zip", as_attachment=True, download_name=name)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/admin/backups/<name>/delete", methods=["POST"])
@admin_required
def delete(name):
    try:
        bk.delete_backup(name)
    except bk.BackupError as exc:
        flash(str(exc), "error")
    else:
        audit("backup_deleted", "cms", f"Backup {name} deleted")
        flash("Backup deleted.", "success")
    return redirect(url_for("backups.index"))


def _confirmed():
    """Restoring replaces all data: require the word RESTORE and the admin's password."""
    if request.form.get("confirm", "").strip() != CONFIRM_WORD:
        flash(f"Type {CONFIRM_WORD} in capital letters to confirm.", "error")
        return False
    if not verify_password(g.user["password_hash"], request.form.get("password", "")):
        flash("Your password is incorrect.", "error")
        return False
    return True


def _do_restore(path, label):
    who = g.user["email"]
    try:
        result = bk.restore_backup(path, created_by=who)
    except bk.BackupError as exc:
        audit("backup_restore_failed", "cms", f"Restore of {label} failed and was rolled back: {exc}")
        flash(f"Restore stopped and nothing was changed: {exc}", "error")
        return redirect(url_for("backups.index"))
    except Exception as exc:  # unexpected errors also leave the data untouched (transaction rolled back)
        current_app.logger.exception("Restore failed")
        audit("backup_restore_failed", "cms", f"Restore of {label} failed and was rolled back: {exc}")
        flash("Restore stopped because of an unexpected error. Nothing was changed.", "error")
        return redirect(url_for("backups.index"))
    counts = ", ".join(f"{k}: {v}" for k, v in result["restored"].items() if k in ("users", "appointments", "documents"))
    audit("backup_restored", "cms", f"Restored {label} ({counts}). Safety backup: {result['safety_backup']}",
          user={"id": None, "email": who, "role": "admin"})
    flash(f"Restore complete ({counts}). Your previous data was saved as {result['safety_backup']}. "
          "Please sign in again if asked.", "success")
    return redirect(url_for("backups.index"))


@bp.route("/admin/backups/<name>/restore", methods=["POST"])
@admin_required
def restore(name):
    path = bk.backup_path(name)
    if not path:
        abort(404)
    if not _confirmed():
        return redirect(url_for("backups.index"))
    return _do_restore(path, name)


@bp.route("/admin/backups/import", methods=["POST"])
@admin_required
def import_backup():
    """Upload a backup file (e.g. from your external disk) and restore it."""
    file = request.files.get("backup")
    if not file or not file.filename.lower().endswith(".zip"):
        flash("Choose a backup .zip file.", "error")
        return redirect(url_for("backups.index"))
    if not _confirmed():
        return redirect(url_for("backups.index"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    saved = os.path.join(bk.backup_dir(), f"broker-backup-{stamp}-upload.zip")
    file.save(saved)
    if not bk.read_manifest(saved):
        os.remove(saved)
        flash("That file is not a backup from this application.", "error")
        return redirect(url_for("backups.index"))
    audit("backup_uploaded", "cms", f"Backup file {file.filename[:100]} uploaded for restore")
    return _do_restore(saved, file.filename[:100])


@bp.route("/admin/backups/settings", methods=["POST"])
@admin_required
def settings():
    f = request.form
    time_value = f.get("backup_time", "02:00")
    if len(time_value) != 5 or time_value[2] != ":":
        time_value = "02:00"
    try:
        keep = max(1, min(90, int(f.get("backup_keep", 7))))
    except ValueError:
        keep = 7
    save_settings({"backup_schedule_enabled": bool(f.get("backup_schedule_enabled")), "backup_time": time_value,
                   "backup_keep": keep, "backup_include_documents": bool(f.get("backup_include_documents"))})
    audit("backup_settings_updated", "cms", f"Automatic backups {'on' if f.get('backup_schedule_enabled') else 'off'}, "
          f"daily at {time_value}, keep {keep}")
    flash("Automatic backup settings saved.", "success")
    return redirect(url_for("backups.index"))


# ---------------------------------------------------------------------------
# Cron endpoint (for Render Cron Jobs or any external scheduler)
# ---------------------------------------------------------------------------
@bp.route("/api/backups/cron", methods=["POST"])
def cron():
    token = current_app.config["BACKUP_CRON_TOKEN"]
    if not token:
        abort(404)                       # disabled unless a token is configured
    sent = request.headers.get("Authorization", "")
    if not hmac.compare_digest(sent, f"Bearer {token}"):
        audit("backup_cron_denied", "auth", "Cron backup request with a wrong or missing token",
              user={"id": None, "email": "cron", "role": ""})
        return jsonify({"error": "unauthorized"}), 401
    try:
        info = run_and_report("cron")
    except bk.BackupError as exc:
        return jsonify({"status": "failed", "error": str(exc)}), 409
    return jsonify({"status": "ok", "backup": info["name"], "size": info["size"], "pruned": info["pruned"]})


_policy(cron, "token:BACKUP_CRON_TOKEN")   # declared access rule for the global route guard


def run_and_report(source):
    """Run a scheduled backup, log it, and alert admins if it fails."""
    who = {"id": None, "email": source, "role": ""}
    try:
        info = bk.run_scheduled_backup(created_by=source)
    except bk.BackupError as exc:
        audit("backup_scheduled_failed", "cms", f"Automatic backup ({source}) failed: {exc}", user=who)
        for admin in query("SELECT id FROM users WHERE role='admin' AND is_active=1"):
            notify(admin["id"], "Automatic backup failed", str(exc)[:200], "/admin/backups")
        raise
    audit("backup_scheduled", "cms", f"Automatic backup ({source}) {info['name']} "
          f"({info['size'] // 1024} KB); removed {len(info['pruned'])} old", user=who)
    return info
