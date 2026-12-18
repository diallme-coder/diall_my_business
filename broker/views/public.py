"""Public website pages (editable from the admin CMS) and booking without an account."""
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, flash, g, jsonify, make_response, redirect, render_template, request, url_for

from .. import appointments as svc
from .. import privacy as privacy_ctl
from ..core import DB_FMT, DOC_CATEGORIES, audit, full_name, get_page, get_setting, notify_staff
from ..db import execute, query, scalar, utcnow_str
from ..emails import appointment_values
from ..security import public

bp = Blueprint("public", __name__)

GUEST_BOOKINGS_PER_IP_PER_HOUR = 5
GUEST_ACTIVE_APPOINTMENTS_PER_EMAIL = 3


def _page(slug):
    page = get_page(slug)
    if not page:
        abort(404)
    return page


@bp.route("/")
@public
def home():
    return render_template("public/home.html", page=_page("home"), services=_page("services"))


@bp.route("/about")
@public
def about():
    return render_template("public/about.html", page=_page("about"))


@bp.route("/services")
@public
def services():
    return render_template("public/services.html", page=_page("services"))


@bp.route("/faq")
@public
def faq():
    return render_template("public/faq.html", page=_page("faq"))


@bp.route("/contact")
@public
def contact():
    return render_template("public/contact.html", page=_page("contact"))


@bp.route("/privacy")
@public
def privacy():
    return render_template("public/privacy.html", page=_page("privacy"))


@bp.route("/accessibility")
@public
def accessibility():
    return render_template("public/accessibility.html")


@bp.route("/privacy-choices", methods=["GET", "POST"])
@public
def privacy_choices():
    """'Your Privacy Choices': works without JavaScript, an account, an email or any verification."""
    st = privacy_ctl.state()
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "accept_all":
            wanted = {k: True for k in privacy_ctl.OPTIONAL}
        elif action in ("reject_all", "gpc"):
            wanted = {k: False for k in privacy_ctl.OPTIONAL}
        else:
            wanted = {k: request.form.get(k) == "1" for k in privacy_ctl.OPTIONAL}
        blocked = st["gpc"] or action == "gpc"
        if blocked:   # Global Privacy Control always wins for sale, sharing and targeted advertising
            for k in privacy_ctl.OPTIONAL:
                if privacy_ctl.CATEGORIES[k]["sale_share"]:
                    wanted[k] = False
        sale_share = [k for k in privacy_ctl.OPTIONAL if privacy_ctl.CATEGORIES[k]["sale_share"]]
        user = g.get("user")
        if user:
            if not any(wanted[k] for k in sale_share):
                if not user["privacy_opt_out"]:
                    privacy_ctl.record_account_opt_out(user["id"], "gpc" if blocked else "choices")
            elif user["privacy_opt_out"] and not blocked:
                privacy_ctl.clear_account_opt_out(user["id"])
        resp = make_response("", 204) if action == "gpc" else redirect(url_for("public.privacy_choices", saved=1))
        resp.set_cookie(privacy_ctl.CHOICE_COOKIE, privacy_ctl.cookie_value(wanted), max_age=privacy_ctl.CHOICE_MAX_AGE,
                        secure=request.is_secure, httponly=False, samesite="Lax")
        # Opting out stops optional tags now and deletes what they stored.
        for script in privacy_ctl.SCRIPTS:
            if not wanted.get(script["category"]):
                for name in script.get("cookies", []):
                    resp.delete_cookie(name)
        return resp
    return render_template("public/privacy_choices.html", st=st, saved=request.args.get("saved") == "1")


@bp.route("/.well-known/gpc.json")
@public
def gpc_json():
    """Global Privacy Control support resource (https://privacycg.github.io/gpc-spec/)."""
    return jsonify({"gpc": True, "lastUpdate": privacy_ctl.POLICY_UPDATED.isoformat()})


@bp.route("/healthz")
@public
def healthz():
    return {"status": "ok"}


@bp.route("/api/slots")
@public
def api_slots():
    """Open time slots for a date. Public so visitors can book without an account."""
    try:
        day = date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        return jsonify({"slots": []})
    return jsonify({"date": day.isoformat(),
                    "slots": [{"value": s["value"], "label": s["label"]} for s in svc.day_slots(day)]})


# ---------------------------------------------------------------------------
# Booking: with an account (portal) or as a guest (no account)
# ---------------------------------------------------------------------------
def _open_days():
    from .customer import _open_days as days
    return days()


def _render_book(page, form, status=200):
    allowed = bool(get_setting("allow_guest_booking", True))
    return render_template("public/book.html", page=page, guest_allowed=allowed,
                           days=_open_days() if allowed else [], form=form), status


@bp.route("/book", methods=["GET", "POST"])
@public
def book():
    if g.user and g.user["role"] == "customer":
        return redirect(url_for("customer.book", topic=request.args.get("topic") or None))
    page = _page("booking")
    if request.method == "POST":
        if not get_setting("allow_guest_booking", True):
            abort(403)
        return _guest_booking(page)
    return _render_book(page, {"topic": request.args.get("topic", "")[:200]})


def _guest_booking(page):
    f = request.form
    errors = []
    if f.get("website"):  # hidden honeypot field: only bots fill it
        abort(400)
    first, last = f.get("first_name", "").strip()[:80], f.get("last_name", "").strip()[:80]
    email = f.get("email", "").strip().lower()[:200]
    phone = f.get("phone", "").strip()[:40]
    if not first or not last:
        errors.append("Please enter your first and last name.")
    if "@" not in email or "." not in email.split("@")[-1]:
        errors.append("Please enter a valid email address so we can confirm your appointment.")
    if len([c for c in phone if c.isdigit()]) < 7:
        errors.append("Please enter a phone number we can reach you at.")
    if not f.get("consent"):
        errors.append("Please agree to the privacy notice.")
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(DB_FMT)
    if scalar("SELECT COUNT(*) FROM audit_log WHERE action='guest_booking' AND ip_address=? AND created_at>?",
              (request.remote_addr or "", since)) >= GUEST_BOOKINGS_PER_IP_PER_HOUR:
        errors.append("Too many booking requests from your connection. Please call us or try again later.")

    user = query("SELECT * FROM users WHERE email=?", (email,), one=True) if email else None
    if user and not (user["role"] == "customer" and user["is_guest"]):
        errors.append("An account already uses this email. Please sign in to book, or use “Forgot password”.")
    elif user and scalar("SELECT COUNT(*) FROM appointments WHERE customer_id=? AND status IN ('pending','confirmed')"
                         " AND start_at>=?", (user["id"], utcnow_str())) >= GUEST_ACTIVE_APPOINTMENTS_PER_EMAIL:
        errors.append("You already have several upcoming appointments. Please use the link in your confirmation "
                      "email to manage them, or call us.")
    if errors:
        for e in errors:
            flash(e, "error")
        return _render_book(page, f, 400)

    if not user:
        uid = execute(
            "INSERT INTO users(email, password_hash, role, first_name, last_name, phone, preferred_language,"
            " is_guest, created_at) VALUES (?,?,?,?,?,?,?,1,?)",
            (email, "!guest-no-password", "customer", first, last, phone,
             f.get("preferred_language", "English")[:40], utcnow_str()))
        user = query("SELECT * FROM users WHERE id=?", (uid,), one=True)
    elif not user["phone"]:
        execute("UPDATE users SET phone=? WHERE id=?", (phone, user["id"]))
        user = query("SELECT * FROM users WHERE id=?", (user["id"],), one=True)

    g.actor = {"id": user["id"], "email": user["email"], "role": "guest"}
    try:
        appt_id = svc.request_appointment(user, f.get("start", ""), f.get("appt_type", ""),
                                          f.get("topic", ""), f.get("comments", ""),
                                          soa_products=f.getlist("soa_products"), soa_agreed=bool(f.get("soa_agree")))
    except svc.BookingError as exc:
        flash(str(exc), "error")
        return _render_book(page, f, 400)
    audit("guest_booking", "appointment", f"Guest booking #{appt_id} by {full_name(user)}")
    token = scalar("SELECT manage_token FROM appointments WHERE id=?", (appt_id,))
    flash("Your request was sent! We emailed you a summary and will confirm shortly. "
          "Bookmark this page to check, cancel or add documents later.", "success")
    return redirect(url_for("public.manage_appointment", token=token))


# ---------------------------------------------------------------------------
# Private appointment page (link sent by email) — works without signing in
# ---------------------------------------------------------------------------
def guest_link_expired(appt):
    """Private links stop working N days after the appointment (setting 'guest_link_days')."""
    from ..core import parse_utc
    days = int(get_setting("guest_link_days", 30) or 30)
    return parse_utc(appt["end_at"]) + timedelta(days=days) < datetime.now(timezone.utc)


@bp.route("/appointment/<token>", methods=["GET", "POST"])
@public
def manage_appointment(token):
    if len(token) < 20:
        abort(404)
    appt = query("SELECT a.*, b.first_name AS b_first, b.last_name AS b_last FROM appointments a"
                 " LEFT JOIN users b ON b.id=a.broker_id WHERE a.manage_token=?", (token,), one=True)
    if not appt:
        abort(404)
    customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
    if not customer["is_guest"]:
        # Account holders manage everything in their portal.
        if g.user and g.user["id"] == customer["id"]:
            return redirect(url_for("customer.appointment", appt_id=appt["id"]))
        flash("Please sign in to manage this appointment.", "info")
        return redirect(url_for("auth.login", next=url_for("customer.appointment", appt_id=appt["id"])))
    if guest_link_expired(appt):
        return render_template("public/link_expired.html"), 410
    g.actor = {"id": customer["id"], "email": customer["email"], "role": "guest"}
    if request.method == "POST":
        action = request.form.get("action")
        if action == "cancel":
            if appt["start_at"] <= utcnow_str():
                flash("Past appointments cannot be cancelled.", "error")
            else:
                try:
                    svc.cancel(appt["id"], request.form.get("reason", ""), by_customer=True)
                    flash("Your appointment was cancelled. We sent you a confirmation email.", "success")
                except svc.BookingError as exc:
                    flash(str(exc), "error")
        elif action == "upload":
            from .customer import save_upload
            saved = 0
            for file in request.files.getlist("files")[:10]:
                doc_id, err = save_upload(customer["id"], file, request.form.get("category", ""),
                                          request.form.get("description", ""), customer["id"], appointment_id=appt["id"])
                if err:
                    flash(err, "error")
                else:
                    saved += 1
            if saved:
                flash(f"{saved} document{'s' if saved > 1 else ''} uploaded securely.", "success")
                notify_staff("New documents uploaded (guest)",
                             f"{full_name(customer)} · {DOC_CATEGORIES.get(request.form.get('category'), '')}",
                             f"/staff/customers/{customer['id']}")
        return redirect(url_for("public.manage_appointment", token=token))
    # Anyone can book with any email, so a private page shows only what belongs to THIS booking:
    # no stored name or phone, and only documents uploaded through this link.
    docs = query("SELECT category, original_name, created_at FROM documents WHERE appointment_id=? AND removed_at IS NULL ORDER BY id DESC",
                 (appt["id"],))
    values = appointment_values(appt, customer)
    if appt["appt_type"] == "phone":
        values["location"] = "We will call you at the phone number on file"
    can_cancel = appt["status"] in ("pending", "confirmed") and appt["start_at"] > utcnow_str()
    return render_template("public/manage.html", appt=appt, email=customer["email"], values=values,
                           can_cancel=can_cancel, docs=docs)
