"""Customer portal: dashboard, booking, appointments, documents."""
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request,
                   send_file, url_for)
from werkzeug.utils import secure_filename

from .. import analytics
from .. import appointments as svc
from ..core import DOC_CATEGORIES, agency_tz, audit, get_page, notify_staff, full_name, to_db
from ..db import execute, query, utcnow_str
from ..emails import appointment_values, build_ics
from ..security import has_perm, login_required, role_required

bp = Blueprint("customer", __name__, url_prefix="/portal")

# Customer documents: PDF, PNG and JPG only. The file's first bytes must match its type,
# so a renamed file (e.g. a program saved as ".pdf") is refused.
ALLOWED_EXT = {"pdf", "png", "jpg", "jpeg"}
FILE_SIGNATURES = {
    "pdf": (b"%PDF",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
}
ACCEPTED_LABEL = "PDF, PNG or JPG"
INLINE_EXT = {"pdf", "jpg", "jpeg", "png", "gif", "webp"}   # older uploads of other image types still display
customer_required = role_required("customer")


def verified_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user["email_verified"]:
            flash("Please verify your email address first. Check your inbox for the confirmation link.", "warning")
            return redirect(url_for("auth.verify_notice"))
        return view(*args, **kwargs)
    return wrapped


@bp.route("/")
@customer_required
def dashboard():
    uid = g.user["id"]
    now = utcnow_str()
    upcoming = query("SELECT a.*, b.first_name AS b_first, b.last_name AS b_last FROM appointments a"
                     " LEFT JOIN users b ON b.id = a.broker_id WHERE a.customer_id=? AND a.status IN ('pending','confirmed')"
                     " AND a.start_at >= ? ORDER BY a.start_at", (uid, now))
    history = query("SELECT * FROM appointments WHERE customer_id=? AND (status NOT IN ('pending','confirmed') OR start_at < ?)"
                    " ORDER BY start_at DESC LIMIT 5", (uid, now))
    docs = query("SELECT * FROM documents WHERE customer_id=? AND removed_at IS NULL ORDER BY id DESC", (uid,))
    have = {d["category"] for d in docs}
    notes = query("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 6", (uid,))
    overview = analytics.customer_overview(g.user, upcoming, have)
    return render_template("customer/dashboard.html", upcoming=upcoming, history=history, docs=docs[:5],
                           doc_count=len(docs), have=have, notes=notes, ov=overview)


# ---------------------------------------------------------------------------
# Booking
# ---------------------------------------------------------------------------
@bp.route("/book", methods=["GET", "POST"])
@customer_required
@verified_required
def book():
    page = get_page("booking")
    if request.method == "POST":
        try:
            appt_id = svc.request_appointment(
                g.user, request.form.get("start", ""), request.form.get("appt_type", ""),
                request.form.get("topic", ""), request.form.get("comments", ""),
                soa_products=request.form.getlist("soa_products"), soa_agreed=bool(request.form.get("soa_agree")))
        except svc.BookingError as exc:
            flash(str(exc), "error")
            return render_template("customer/book.html", page=page, form=request.form, days=_open_days()), 400
        flash("Your request was sent! We emailed you a summary and will confirm shortly.", "success")
        return redirect(url_for("customer.appointment", appt_id=appt_id))
    return render_template("customer/book.html", page=page, form={"topic": request.args.get("topic", "")[:200]},
                           days=_open_days())


def _open_days():
    """Next days with at least one free slot (for the date picker)."""
    tz = agency_tz()
    today = datetime.now(timezone.utc).astimezone(tz).date()
    _, latest = svc.booking_window()
    days = []
    d = today
    while d <= latest and len(days) < 60:
        slots = svc.day_slots(d)
        if slots:
            days.append({"value": d.isoformat(), "weekday": d.strftime("%a"), "day": d.day,
                         "month": d.strftime("%b"), "count": len(slots)})
        d += timedelta(days=1)
    return days


@bp.route("/api/slots")
@login_required
def api_slots():
    try:
        day = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        return jsonify({"slots": []})
    return jsonify({"date": day.isoformat(), "slots": [{"value": s["value"], "label": s["label"]}
                                                      for s in svc.day_slots(day)]})


# ---------------------------------------------------------------------------
# Appointments
# ---------------------------------------------------------------------------
def _own_appt(appt_id):
    appt = query("SELECT a.*, b.first_name AS b_first, b.last_name AS b_last, b.title AS b_title FROM appointments a"
                 " LEFT JOIN users b ON b.id=a.broker_id WHERE a.id=? AND a.customer_id=?",
                 (appt_id, g.user["id"]), one=True)
    if not appt:
        abort(404)
    return appt


@bp.route("/appointments")
@customer_required
def appointments():
    now = utcnow_str()
    rows = query("SELECT a.*, b.first_name AS b_first, b.last_name AS b_last FROM appointments a LEFT JOIN users b"
                 " ON b.id=a.broker_id WHERE a.customer_id=? ORDER BY a.start_at DESC", (g.user["id"],))
    upcoming = [r for r in rows if r["status"] in ("pending", "confirmed") and r["start_at"] >= now]
    upcoming.reverse()
    past = [r for r in rows if r not in upcoming]
    return render_template("customer/appointments.html", upcoming=upcoming, past=past)


@bp.route("/appointments/<int:appt_id>")
@customer_required
def appointment(appt_id):
    appt = _own_appt(appt_id)
    values = appointment_values(appt, g.user)
    can_cancel = appt["status"] in ("pending", "confirmed") and appt["start_at"] > utcnow_str()
    return render_template("customer/appointment.html", appt=appt, values=values, can_cancel=can_cancel)


@bp.route("/appointments/<int:appt_id>/cancel", methods=["POST"])
@customer_required
def cancel_appointment(appt_id):
    appt = _own_appt(appt_id)
    if appt["start_at"] <= utcnow_str():
        flash("Past appointments cannot be cancelled.", "error")
        return redirect(url_for("customer.appointment", appt_id=appt_id))
    try:
        svc.cancel(appt_id, request.form.get("reason", ""), by_customer=True)
        flash("Your appointment was cancelled. We sent you a confirmation email.", "success")
    except svc.BookingError as exc:
        flash(str(exc), "error")
    return redirect(url_for("customer.appointment", appt_id=appt_id))


@bp.route("/appointments/<int:appt_id>/calendar.ics")
@customer_required
def appointment_ics(appt_id):
    appt = _own_appt(appt_id)
    if appt["status"] != "confirmed":
        abort(404)
    from io import BytesIO
    data = build_ics(appt, appointment_values(appt, g.user), "PUBLISH")
    return send_file(BytesIO(data), mimetype="text/calendar", as_attachment=True,
                     download_name=f"appointment-{appt_id}.ics")


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def save_upload(customer_id, file, category, description, uploaded_by, appointment_id=None):
    """Validate and store one uploaded file. Returns (doc_id, error)."""
    if category not in DOC_CATEGORIES:
        return None, "Please choose a document type."
    if not file or not file.filename:
        return None, "Please choose a file to upload."
    original = secure_filename(file.filename) or "document"
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in ALLOWED_EXT:
        return None, f"{file.filename}: file type not allowed. Please upload a {ACCEPTED_LABEL} file."
    head = file.stream.read(16)
    file.stream.seek(0)
    if not head.startswith(FILE_SIGNATURES[ext]):
        return None, f"{file.filename} doesn't look like a real {ext.upper()} file. Please upload a {ACCEPTED_LABEL} file."
    folder = os.path.join(current_app.config["UPLOAD_DIR"], str(customer_id))
    os.makedirs(folder, exist_ok=True)
    stored = f"{customer_id}/{uuid.uuid4().hex}.{ext}"
    path = os.path.join(current_app.config["UPLOAD_DIR"], stored)
    file.save(path)
    size = os.path.getsize(path)
    if size == 0:
        os.remove(path)
        return None, f"{file.filename} is empty."
    doc_id = execute(
        "INSERT INTO documents(customer_id, category, original_name, stored_name, content_type, size_bytes, description,"
        " uploaded_by, appointment_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (customer_id, category, original, stored, file.mimetype or "", size, description.strip()[:300],
         uploaded_by, appointment_id, utcnow_str()),
    )
    audit("document_uploaded", "document",
          f"{DOC_CATEGORIES[category]}: {original} (customer #{customer_id})")
    return doc_id, None


@bp.route("/documents", methods=["GET", "POST"])
@customer_required
@verified_required
def documents():
    if request.method == "POST":
        category = request.form.get("category", "")
        files = request.files.getlist("files")
        saved, errors = 0, []
        for f in files:
            doc_id, err = save_upload(g.user["id"], f, category, request.form.get("description", ""), g.user["id"])
            if err:
                errors.append(err)
            else:
                saved += 1
        for e in errors:
            flash(e, "error")
        if saved:
            flash(f"{saved} document{'s' if saved > 1 else ''} uploaded securely.", "success")
            notify_staff("New documents uploaded", f"{full_name(g.user)} · {DOC_CATEGORIES.get(category, '')}",
                         f"/staff/customers/{g.user['id']}")
        return redirect(url_for("customer.documents"))
    docs = query("SELECT * FROM documents WHERE customer_id=? AND removed_at IS NULL ORDER BY id DESC",
                 (g.user["id"],))
    have = {d["category"] for d in docs}
    return render_template("customer/documents.html", docs=docs, have=have)


@bp.route("/documents/<int:doc_id>/delete", methods=["POST"])
@customer_required
def delete_document(doc_id):
    doc = query("SELECT * FROM documents WHERE id=? AND customer_id=? AND removed_at IS NULL",
                (doc_id, g.user["id"]), one=True)
    if not doc:
        abort(404)
    # Brokers must keep enrollment records (NY State of Health agreement, item 8), so the file is
    # hidden from the customer's list but kept. An admin can delete it after the retention period.
    execute("UPDATE documents SET removed_at=? WHERE id=?", (utcnow_str(), doc_id))
    audit("document_removed_by_customer", "document", f"{doc['original_name']} removed from list by customer")
    flash("Document removed from your list. We keep a copy only as long as the law requires.", "success")
    return redirect(url_for("customer.documents"))


@bp.route("/documents/<int:doc_id>/file")
@login_required
def document_file(doc_id):
    """Serve a private document to its owner or to staff with the documents permission."""
    doc = query("SELECT * FROM documents WHERE id=?", (doc_id,), one=True)
    if not doc:
        abort(404)
    is_owner = g.user["role"] == "customer" and doc["customer_id"] == g.user["id"] and not doc["removed_at"]
    is_staff = g.user["role"] in ("staff", "admin") and has_perm("documents")
    if not (is_owner or is_staff):
        abort(403)
    path = os.path.join(current_app.config["UPLOAD_DIR"], doc["stored_name"])
    if not os.path.isfile(path):
        abort(404)
    if is_staff:
        audit("document_viewed", "document", f"{doc['original_name']} (customer #{doc['customer_id']})")
    ext = doc["stored_name"].rsplit(".", 1)[-1].lower()
    download = request.args.get("download") == "1" or ext not in INLINE_EXT
    resp = send_file(path, as_attachment=download, download_name=doc["original_name"])
    resp.headers["Cache-Control"] = "no-store"
    if ext != "pdf":  # browsers' built-in PDF viewers do not work inside a sandbox
        resp.headers["Content-Security-Policy"] = "sandbox"
    return resp


__all__ = ["bp", "save_upload", "to_db"]
