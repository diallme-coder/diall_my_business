"""Broker / staff portal: dashboard, appointments, customers, email, calendar connections."""
import secrets
from datetime import datetime, timedelta, timezone

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

import json

from .. import analytics
from .. import appointments as svc
from .. import calendar_sync
from ..core import (APPT_STATUSES, DOC_CATEGORIES, ENROLLMENT_STATUSES, PLAN_CATALOG, SOA_PRODUCTS, agency_tz, audit,
                    compliance_warnings, full_name, notify, set_enrollment, to_db)
from ..db import execute, query, scalar, utcnow_str
from ..emails import appointment_values, base_values, get_template, render_template_email, send_email
from ..security import has_perm, perm_required, role_required
from .customer import save_upload

bp = Blueprint("staff", __name__, url_prefix="/staff")
staff_required = role_required("staff", "admin")


def sees_all_appointments():
    """Admins and staff with 'all_appointments' see every broker's appointments."""
    return g.user["role"] == "admin" or has_perm("all_appointments")


def scope_sql(alias="a"):
    """SQL filter limiting a broker to their own and still-unassigned appointments."""
    if sees_all_appointments():
        return "", []
    return f" AND ({alias}.broker_id = ? OR {alias}.broker_id IS NULL)", [g.user["id"]]


def can_open(appt_row):
    return sees_all_appointments() or appt_row["broker_id"] in (None, g.user["id"])


def _brokers():
    if not sees_all_appointments():   # a broker can only assign appointments to themselves
        return [g.user]
    rows = query("SELECT * FROM users WHERE role IN ('staff','admin') AND is_active=1 ORDER BY first_name, last_name")
    return [r for r in rows if r["role"] == "admin" or "appointments" in r["permissions"].split(",")]


def _check_assignee(broker_id):
    if broker_id and not sees_all_appointments() and str(broker_id) != str(g.user["id"]):
        raise svc.BookingError("You can only assign appointments to yourself.")


def _local_day_bounds(offset_days=0, span_days=1):
    tz = agency_tz()
    today = datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=offset_days)
    start = datetime.combine(today, datetime.min.time(), tz)
    return to_db(start), to_db(start + timedelta(days=span_days))


APPT_SELECT = ("SELECT a.*, c.first_name AS c_first, c.last_name AS c_last, c.email AS c_email, c.phone AS c_phone,"
               " b.first_name AS b_first, b.last_name AS b_last FROM appointments a"
               " JOIN users c ON c.id=a.customer_id LEFT JOIN users b ON b.id=a.broker_id")


DASHBOARD_WIDGETS = {
    "kpis": "Key numbers", "insights": "Smart insights", "charts": "Charts",
    "today": "Today's appointments", "pending": "Pending requests", "upcoming": "Upcoming consultations",
    "mine": "My next appointments", "activity": "Recent customer activity",
}


def user_prefs(user=None):
    user = user or g.user
    try:
        prefs = json.loads(user["dashboard_prefs"] or "{}")
    except (ValueError, TypeError, KeyError, IndexError):
        prefs = {}
    hidden = [w for w in prefs.get("hidden", []) if w in DASHBOARD_WIDGETS]
    return {"hidden": hidden, "density": "compact" if prefs.get("density") == "compact" else "comfortable"}


@bp.route("/dashboard/layout", methods=["POST"])
@staff_required
def dashboard_layout():
    if request.form.get("reset"):
        prefs = {}
    else:
        shown = set(request.form.getlist("show"))
        prefs = {"hidden": [w for w in DASHBOARD_WIDGETS if w not in shown],
                 "density": "compact" if request.form.get("density") == "compact" else "comfortable"}
    execute("UPDATE users SET dashboard_prefs=? WHERE id=?", (json.dumps(prefs), g.user["id"]))
    flash("Dashboard layout saved.", "success")
    return redirect(url_for("staff.dashboard"))


@bp.route("/")
@staff_required
def dashboard():
    day_start, day_end = _local_day_bounds()
    week_start, week_end = _local_day_bounds(1, 7)
    if not has_perm("appointments") and not has_perm("customers"):
        # e.g. a website editor: no customer data on the dashboard
        return render_template("staff/dashboard.html", today=[], upcoming=[], pending=[], activity=[], mine=[],
                               stats=None, data=None, prefs=user_prefs(), widgets=DASHBOARD_WIDGETS)
    scope, sargs = scope_sql()
    today = query(APPT_SELECT + " WHERE a.status IN ('confirmed','completed') AND a.start_at >= ? AND a.start_at < ?"
                  + scope + " ORDER BY a.start_at", (day_start, day_end, *sargs))
    upcoming = query(APPT_SELECT + " WHERE a.status='confirmed' AND a.start_at >= ? AND a.start_at < ?"
                     + scope + " ORDER BY a.start_at LIMIT 12", (week_start, week_end, *sargs))
    pending = query(APPT_SELECT + " WHERE a.status='pending'" + scope + " ORDER BY a.start_at LIMIT 12", sargs)
    activity = query("SELECT * FROM audit_log WHERE role='customer' ORDER BY id DESC LIMIT 12")
    stats = {
        "today": len(today),
        "pending": scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending'" + scope, sargs),
        "week": scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='confirmed' AND a.start_at >= ? AND a.start_at < ?"
                       + scope, (day_start, week_end, *sargs)),
        "customers": scalar("SELECT COUNT(*) FROM users WHERE role='customer'"),
        "new_docs": scalar("SELECT COUNT(*) FROM documents WHERE created_at >= ?",
                           (to_db(datetime.now(timezone.utc) - timedelta(days=7)),)),
    }
    mine = query(APPT_SELECT + " WHERE a.broker_id=? AND a.status='confirmed' AND a.start_at >= ? ORDER BY a.start_at LIMIT 5",
                 (g.user["id"], utcnow_str()))
    warnings = compliance_warnings() if g.user["role"] == "admin" else []
    if not has_perm("appointments"):
        today, upcoming, pending, mine = [], [], [], []
    if not has_perm("customers"):
        activity = []
    data = analytics.build(scope, sargs, see_appointments=has_perm("appointments"),
                           see_customers=has_perm("customers"), is_admin=g.user["role"] == "admin")
    return render_template("staff/dashboard.html", today=today, upcoming=upcoming, pending=pending,
                           activity=activity, stats=stats, mine=mine, warnings=warnings, data=data,
                           prefs=user_prefs(), widgets=DASHBOARD_WIDGETS)


# ---------------------------------------------------------------------------
# Appointments
# ---------------------------------------------------------------------------
@bp.route("/appointments")
@perm_required("appointments")
def appointments():
    status = request.args.get("status", "")
    scope = request.args.get("scope", "upcoming")
    q = request.args.get("q", "").strip()
    where, args = [], []
    if status in APPT_STATUSES:
        where.append("a.status=?"); args.append(status)
    if scope == "upcoming":
        where.append("a.start_at >= ?"); args.append(_local_day_bounds()[0])
    elif scope == "past":
        where.append("a.start_at < ?"); args.append(utcnow_str())
    if request.args.get("mine"):
        where.append("a.broker_id=?"); args.append(g.user["id"])
    if not sees_all_appointments():
        where.append("(a.broker_id = ? OR a.broker_id IS NULL)"); args.append(g.user["id"])
    if q:
        where.append("(c.first_name || ' ' || c.last_name LIKE ? OR c.email LIKE ? OR c.phone LIKE ?)")
        args += [f"%{q}%"] * 3
    order = "ASC" if scope == "upcoming" else "DESC"
    sql = APPT_SELECT + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY a.start_at {order} LIMIT 300"
    return render_template("staff/appointments.html", rows=query(sql, args), status=status, scope=scope, q=q)


def _appt_or_404(appt_id):
    appt = query(APPT_SELECT + " WHERE a.id=?", (appt_id,), one=True)
    if not appt or not can_open(appt):   # another broker's appointment: behave as if it doesn't exist
        abort(404)
    return appt


@bp.route("/appointments/<int:appt_id>")
@perm_required("appointments")
def appointment(appt_id):
    appt = _appt_or_404(appt_id)
    notes = query("SELECT n.*, u.first_name, u.last_name FROM appointment_notes n LEFT JOIN users u ON u.id=n.author_id"
                  " WHERE n.appointment_id=? ORDER BY n.id DESC", (appt_id,))
    history = query("SELECT * FROM audit_log WHERE category IN ('appointment','email') AND"
                    " (details LIKE ? OR details LIKE ? OR details LIKE ?) ORDER BY id DESC LIMIT 30",
                    (f"#{appt_id} %", f"%appointment #{appt_id} %", f"%appointment #{appt_id}"))
    customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
    docs = query("SELECT * FROM documents WHERE customer_id=? ORDER BY id DESC", (appt["customer_id"],))
    other = query("SELECT * FROM appointments WHERE customer_id=? AND id<>? ORDER BY start_at DESC LIMIT 5",
                  (appt["customer_id"], appt_id))
    local = datetime.fromisoformat(appt["start_at"]).replace(tzinfo=timezone.utc).astimezone(agency_tz())
    soa = [SOA_PRODUCTS.get(k, k) for k in (appt["soa_products"] or "").split(",") if k]
    return render_template("staff/appointment.html", appt=appt, soa=soa, notes=notes, history=history, customer=customer,
                           docs=docs, other=other, brokers=_brokers(),
                           local_value=local.strftime("%Y-%m-%dT%H:%M"),
                           connections=query("SELECT provider FROM calendar_connections WHERE user_id=?",
                                             (appt["broker_id"] or 0,)))


def _calendar_flash(results):
    for provider, ok, err in results or []:
        name = calendar_sync.PROVIDERS[provider]["name"]
        if ok:
            flash(f"Synced to {name}.", "info")
        else:
            flash(f"Could not sync to {name}: {err[:120]}", "warning")


@bp.route("/appointments/<int:appt_id>/action", methods=["POST"])
@perm_required("appointments")
def appointment_action(appt_id):
    _appt_or_404(appt_id)
    action = request.form.get("action")
    msg = request.form.get("message", "")
    try:
        if action == "approve":
            broker_id = request.form.get("broker_id") or g.user["id"]
            _check_assignee(broker_id)
            _calendar_flash(svc.approve(appt_id, broker_id, request.form.get("location", ""),
                                        request.form.get("meeting_link", ""), msg))
            flash("Appointment confirmed. The customer was emailed a confirmation with a calendar invite.", "success")
        elif action == "reject":
            svc.reject(appt_id, msg)
            flash("Request declined and the customer was notified.", "success")
        elif action == "reschedule":
            try:
                local = datetime.strptime(request.form.get("new_start", ""), "%Y-%m-%dT%H:%M")
            except ValueError:
                raise svc.BookingError("Please enter the new date and time.")
            new_start = local.replace(tzinfo=agency_tz())
            broker_id = request.form.get("broker_id") or None
            _check_assignee(broker_id)
            _calendar_flash(svc.reschedule(appt_id, new_start, broker_id, msg))
            flash("Appointment rescheduled and the customer was notified.", "success")
        elif action == "cancel":
            svc.cancel(appt_id, msg)
            flash("Appointment cancelled and the customer was notified.", "success")
        elif action == "complete":
            svc.complete(appt_id, request.form.get("note", ""), g.user["id"])
            flash("Marked as completed.", "success")
        elif action == "note":
            body = request.form.get("note", "").strip()
            if not body:
                raise svc.BookingError("The note is empty.")
            svc.add_note(appt_id, body, g.user["id"])
            flash("Consultation note saved.", "success")
        elif action == "remind":
            appt = query("SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)
            if appt["status"] != "confirmed":
                raise svc.BookingError("Reminders can only be sent for confirmed appointments.")
            customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
            subject, body = render_template_email("appointment_reminder", appointment_values(appt, customer))
            send_email(customer["email"], subject, body, "appointment_reminder", user_id=customer["id"])
            flash("Reminder emailed to the customer.", "success")
        elif action == "sync":
            _calendar_flash(svc.calendar_sync.sync_appointment(appt_id, "upsert"))
        else:
            abort(400)
    except svc.BookingError as exc:
        flash(str(exc), "error")
    return redirect(url_for("staff.appointment", appt_id=appt_id))


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------
@bp.route("/customers")
@perm_required("customers")
def customers():
    q = request.args.get("q", "").strip()
    status = request.args.get("enrollment", "")
    if status not in ENROLLMENT_STATUSES:
        status = ""
    plan = request.args.get("plan", "")
    if plan not in PLAN_CATALOG:
        plan = ""
    where, args = ["u.role='customer'"], []
    if plan:
        where.append("u.enrolled_plan = ?")
        args.append(plan)
    if q:
        where.append("(u.first_name || ' ' || u.last_name LIKE ? OR u.email LIKE ? OR u.phone LIKE ?)")
        args += [f"%{q}%"] * 3
    # Live counts for the filter pills (they follow the search box, not the selected pill)
    counts = {r["enrollment_status"]: r["n"] for r in query(
        "SELECT u.enrollment_status, COUNT(*) AS n FROM users u WHERE " + " AND ".join(where)
        + " GROUP BY u.enrollment_status", args)}
    counts["all"] = sum(counts.values())
    if status:
        where.append("u.enrollment_status = ?")
        args.append(status)
    sql = ("SELECT u.*, (SELECT COUNT(*) FROM documents d WHERE d.customer_id=u.id AND d.removed_at IS NULL) AS doc_count,"
           " (SELECT MAX(start_at) FROM appointments a WHERE a.customer_id=u.id) AS last_appt"
           " FROM users u WHERE " + " AND ".join(where) + " ORDER BY u.created_at DESC LIMIT 500")
    return render_template("staff/customers.html", rows=query(sql, args), q=q, status=status, counts=counts, plan=plan)


def _customer_or_404(cid):
    c = query("SELECT * FROM users WHERE id=? AND role='customer'", (cid,), one=True)
    if not c:
        abort(404)
    return c


@bp.route("/customers/<int:cid>", methods=["GET", "POST"])
@perm_required("customers")
def customer(cid):
    c = _customer_or_404(cid)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "enrollment":
            try:
                changed, message = set_enrollment(c, request.form.get("enrollment_status", ""),
                                                  request.form.get("enrolled_at", ""),
                                                  request.form.get("enrolled_plan") if "enrolled_plan" in request.form else None)
                flash(message, "success" if changed else "info")
            except ValueError as exc:
                flash(str(exc), "error")
        elif action == "note":
            body = request.form.get("note", "").strip()
            if body:
                execute("INSERT INTO customer_notes(customer_id, author_id, body, created_at) VALUES (?,?,?,?)",
                        (cid, g.user["id"], body[:5000], utcnow_str()))
                audit("customer_note_added", "customer", f"Note added for {full_name(c)} (customer #{cid})")
                flash("Note saved.", "success")
        elif action == "invite" and c["is_guest"] and has_perm("email"):
            from .auth import send_reset
            send_reset(c, template="account_claim", hours=72)
            audit("guest_invited", "customer", f"Invited guest {c['email']} to create an account")
            flash(f"Invitation to create an account emailed to {c['email']}.", "success")
        elif action == "upload" and has_perm("documents"):
            doc_id, err = save_upload(cid, request.files.get("file"), request.form.get("category", ""),
                                      request.form.get("description", ""), g.user["id"])
            flash(err or "Document added to the customer's file.", "error" if err else "success")
            if doc_id:
                notify(cid, "A document was added to your file", DOC_CATEGORIES.get(request.form.get("category"), ""),
                       "/portal/documents")
        return redirect(url_for("staff.customer", cid=cid))
    audit("customer_viewed", "customer", f"Viewed profile of {full_name(c)} (customer #{cid})")
    appts = query("SELECT a.*, b.first_name AS b_first, b.last_name AS b_last FROM appointments a"
                  " LEFT JOIN users b ON b.id=a.broker_id WHERE a.customer_id=? ORDER BY a.start_at DESC", (cid,))
    docs = query("SELECT * FROM documents WHERE customer_id=? ORDER BY id DESC", (cid,)) if has_perm("documents") else []
    notes = query("SELECT n.*, u.first_name, u.last_name FROM customer_notes n LEFT JOIN users u ON u.id=n.author_id"
                  " WHERE n.customer_id=? ORDER BY n.id DESC", (cid,))
    emails = query("SELECT * FROM email_log WHERE user_id=? ORDER BY id DESC LIMIT 15", (cid,))
    have = {d["category"] for d in docs if not d["removed_at"]}
    enrollment_history = query("SELECT * FROM audit_log WHERE action='enrollment_status_changed' AND details LIKE ?"
                               " ORDER BY id DESC LIMIT 10", (f"%(customer #{cid}):%",))
    return render_template("staff/customer.html", c=c, appts=appts, docs=docs, notes=notes, emails=emails, have=have,
                           can_open=can_open, enrollment_history=enrollment_history)


@bp.route("/customers/<int:cid>/email", methods=["GET", "POST"])
@perm_required("customers", "email")
def email_customer(cid):
    c = _customer_or_404(cid)
    templates = query("SELECT * FROM email_templates WHERE staff_can_send=1 ORDER BY name")
    key = request.values.get("template", "")
    tpl = get_template(key) if key else None
    if tpl is not None and not tpl["staff_can_send"]:   # e.g. password reset / verification templates
        key, tpl = "", None
    values = base_values(c)
    values["staff_name"] = full_name(g.user)
    next_appt = query("SELECT * FROM appointments WHERE customer_id=? AND status='confirmed' AND start_at>=? ORDER BY start_at",
                      (cid, utcnow_str()), one=True)
    if next_appt:
        values.update(appointment_values(next_appt, c))
        values["staff_name"] = full_name(g.user)
    if request.method == "POST":
        subject = request.form.get("subject", "").strip()
        body = request.form.get("body", "").strip()
        missing = request.form.getlist("missing")
        if missing:
            values["missing_documents"] = "\n".join(f"- {DOC_CATEGORIES.get(m, m)}" for m in missing)
        elif "{{missing_documents}}" in body:
            values["missing_documents"] = "- (see list from your broker)"
        if not subject or not body:
            flash("Subject and message are required.", "error")
        elif "{{appointment_date}}" in body and not next_appt:
            flash("This customer has no upcoming confirmed appointment for the reminder.", "error")
        else:
            from ..emails import fill
            send_email(c["email"], fill(subject, values), fill(body, values), template_key=key or "custom",
                       user_id=cid)
            notify(cid, "New message from your broker", fill(subject, values), "/portal/")
            flash(f"Email sent to {c['email']}.", "success")
            return redirect(url_for("staff.customer", cid=cid))
        subject_val, body_val = subject, body
    else:
        subject_val = tpl["subject"] if tpl else ""
        body_val = tpl["body"] if tpl else f"Hi {c['first_name']},\n\n\n\nBest regards,\n{full_name(g.user)}"
        # Fill everything except the missing-document list, which depends on the checkboxes.
        from ..emails import fill
        preview_values = {k: v for k, v in values.items() if k != "missing_documents"}
        subject_val, body_val = fill(subject_val, preview_values), fill(body_val, preview_values)
    have = {d["category"] for d in query("SELECT category FROM documents WHERE customer_id=?", (cid,))}
    return render_template("staff/email.html", c=c, templates=templates, key=key, subject=subject_val,
                           body=body_val, next_appt=next_appt, have=have)


# ---------------------------------------------------------------------------
# Calendar connections
# ---------------------------------------------------------------------------
@bp.route("/calendar")
@staff_required
def calendar():
    conns = {r["provider"]: r for r in query("SELECT * FROM calendar_connections WHERE user_id=?", (g.user["id"],))}
    providers = [(key, p["name"], calendar_sync.is_configured(key), conns.get(key))
                 for key, p in calendar_sync.PROVIDERS.items()]
    return render_template("staff/calendar.html", providers=providers,
                           redirect_uris={k: calendar_sync.redirect_uri(k) for k in calendar_sync.PROVIDERS})


@bp.route("/calendar/connect/<provider>", methods=["POST"])
@staff_required
def calendar_connect(provider):
    if provider not in calendar_sync.PROVIDERS or not calendar_sync.is_configured(provider):
        abort(404)
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = f"{provider}:{state}"
    return redirect(calendar_sync.authorization_url(provider, state))


@bp.route("/calendar/callback/<provider>")
@staff_required
def calendar_callback(provider):
    expected = session.pop("oauth_state", "")
    if provider not in calendar_sync.PROVIDERS or expected != f"{provider}:{request.args.get('state', '')}":
        flash("Calendar connection failed: invalid or expired request. Please try again.", "error")
        return redirect(url_for("staff.calendar"))
    if request.args.get("error"):
        flash(f"Calendar connection was cancelled ({request.args.get('error')}).", "warning")
        return redirect(url_for("staff.calendar"))
    try:
        account = calendar_sync.exchange_code(provider, request.args.get("code", ""), g.user["id"])
    except calendar_sync.CalendarError as exc:
        flash(f"Calendar connection failed: {exc}", "error")
        return redirect(url_for("staff.calendar"))
    audit("calendar_connected", "user", f"{calendar_sync.PROVIDERS[provider]['name']} connected ({account})")
    # Put already-confirmed future appointments on the new calendar.
    for row in query("SELECT id FROM appointments WHERE broker_id=? AND status='confirmed' AND start_at>=?",
                     (g.user["id"], utcnow_str())):
        calendar_sync.sync_appointment(row["id"], "upsert")
    flash(f"{calendar_sync.PROVIDERS[provider]['name']} connected. Approved appointments will appear automatically.",
          "success")
    return redirect(url_for("staff.calendar"))


@bp.route("/calendar/disconnect/<provider>", methods=["POST"])
@staff_required
def calendar_disconnect(provider):
    execute("DELETE FROM calendar_connections WHERE user_id=? AND provider=?", (g.user["id"], provider))
    audit("calendar_disconnected", "user", f"{calendar_sync.PROVIDERS.get(provider, {}).get('name', provider)} disconnected")
    flash("Calendar disconnected.", "success")
    return redirect(url_for("staff.calendar"))
