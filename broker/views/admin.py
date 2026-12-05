"""Administrator portal: users & permissions, audit log, email log, website CMS, themes, settings."""
import csv
import io
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request,
                   url_for)
from werkzeug.utils import secure_filename

from .. import marketing
from ..core import (DEFAULT_STAFF_PERMISSIONS, HEX_RE, PERMISSIONS, PLAN_CATALOG, PLAN_GROUPS, PORTAL_SCHEMES, THEMES,
                    agency_tz, audit, full_name, get_page, get_settings, save_settings)
from ..db import DEFAULT_HOURS, execute, query, scalar, utcnow_str
from ..security import (generate_temp_password, get_user, hash_password, password_problems, perm_required,
                        role_required)
from .auth import send_reset, send_verification

bp = Blueprint("admin", __name__, url_prefix="/admin")
admin_required = role_required("admin")

IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "svg"}


def _can_manage(target):
    """Admins manage everyone; staff with 'users' permission manage customers only."""
    if g.user["role"] == "admin":
        return True
    return target["role"] == "customer"


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------
@bp.route("/users")
@perm_required("users")
def users():
    role = request.args.get("role", "")
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    where, args = [], []
    if g.user["role"] != "admin":
        where.append("role='customer'")
    if role in ("customer", "staff", "admin"):
        where.append("role=?"); args.append(role)
    if status == "active":
        where.append("is_active=1")
    elif status == "disabled":
        where.append("is_active=0")
    if q:
        where.append("(first_name || ' ' || last_name LIKE ? OR email LIKE ? OR phone LIKE ?)")
        args += [f"%{q}%"] * 3
    sql = "SELECT * FROM users" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY created_at DESC LIMIT 500"
    counts = {r["role"]: r["n"] for r in query("SELECT role, COUNT(*) AS n FROM users GROUP BY role")}
    roles = ["staff", "admin", "customer"] if g.user["role"] == "admin" else ["customer"]
    return render_template("admin/users.html", rows=query(sql, args), role=role, status=status, q=q, counts=counts,
                           invite_roles=roles)


@bp.route("/users/<int:uid>/role", methods=["POST"])
@role_required("admin")
def user_role(uid):
    """Change a member's role straight from the Members list (admins only)."""
    user = get_user(uid)
    if not user:
        abort(404)
    role = request.form.get("role", "")
    if role not in ("staff", "admin", "customer"):
        abort(400)
    if uid == g.user["id"]:
        flash("You cannot change your own role.", "error")
        return redirect(url_for("admin.users"))
    if role != user["role"]:
        perms = user["permissions"]
        if role == "staff" and user["role"] != "staff":
            perms = ",".join(DEFAULT_STAFF_PERMISSIONS)
        elif role != "staff":
            perms = ""
        execute("UPDATE users SET role=?, permissions=?, session_version=session_version+1 WHERE id=?", (role, perms, uid))
        audit("permissions_changed", "user", f"{user['email']}: role {user['role']} → {role}")
        flash(f"{user['first_name']} {user['last_name']} is now {ROLE_LABELS[role]}.", "success")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("admin.users"))


ROLE_LABELS = {"customer": "Customer", "staff": "Broker / staff", "admin": "Admin"}


@bp.route("/users/new", methods=["GET", "POST"])
@perm_required("users")
def user_new():
    allowed_roles = ["staff", "admin", "customer"] if g.user["role"] == "admin" else ["customer"]
    form = request.form
    if request.method == "POST":
        email = form.get("email", "").strip().lower()
        role = form.get("role", "staff")
        errors = []
        if role not in allowed_roles:
            abort(403)
        if not form.get("first_name", "").strip() or not form.get("last_name", "").strip():
            errors.append("First and last name are required.")
        if "@" not in email:
            errors.append("Enter a valid email address.")
        elif query("SELECT id FROM users WHERE email=?", (email,), one=True):
            errors.append("A user with that email already exists.")
        setup = form.get("setup", "email")
        password = form.get("password", "")
        if setup == "password" and password_problems(password):
            errors.append("Password needs " + ", ".join(password_problems(password)) + ".")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("admin/user_form.html", form=form, user=None, roles=allowed_roles,
                                   perms=set(form.getlist("permissions"))), 400
        perms = [p for p in form.getlist("permissions") if p in PERMISSIONS] if role == "staff" else []
        if role == "staff" and form.get("invite") and not form.getlist("permissions"):
            perms = list(DEFAULT_STAFF_PERMISSIONS)       # quick invite: standard broker permissions
        temp = password if setup == "password" else generate_temp_password()
        uid = execute(
            "INSERT INTO users(email, password_hash, role, first_name, last_name, phone, title, permissions,"
            " email_verified, must_change_password, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (email, hash_password(temp), role, form["first_name"].strip(), form["last_name"].strip(),
             form.get("phone", "").strip(), form.get("title", "").strip(), ",".join(perms),
             1, 1 if setup == "password" and form.get("force_change") else 0, utcnow_str()),
        )
        user = get_user(uid)
        audit("user_created", "user", f"Created {role} account {email}" + (f" with permissions: {', '.join(perms)}" if perms else ""))
        if setup == "email":
            send_reset(user, template="account_setup", hours=72)
            flash(f"Account created. A setup link was emailed to {email}.", "success")
        else:
            flash(f"Account created for {email}.", "success")
        if form.get("invite"):
            return redirect(url_for("admin.users", role=role if role != "customer" else "customer"))
        return redirect(url_for("admin.user_edit", uid=uid))
    return render_template("admin/user_form.html", form={"role": "staff"}, user=None, roles=allowed_roles,
                           perms=set(DEFAULT_STAFF_PERMISSIONS))


@bp.route("/users/<int:uid>", methods=["GET", "POST"])
@perm_required("users")
def user_edit(uid):
    user = get_user(uid)
    if not user:
        abort(404)
    if not _can_manage(user):
        abort(403)
    allowed_roles = ["staff", "admin", "customer"] if g.user["role"] == "admin" else ["customer"]
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "save":
            f = request.form
            email = f.get("email", "").strip().lower()
            role = f.get("role", user["role"])
            if role not in allowed_roles:
                abort(403)
            if uid == g.user["id"] and role != "admin":
                flash("You cannot remove your own administrator role.", "error")
                return redirect(url_for("admin.user_edit", uid=uid))
            if email != user["email"] and query("SELECT id FROM users WHERE email=? AND id<>?", (email, uid), one=True):
                flash("Another user already uses that email.", "error")
                return redirect(url_for("admin.user_edit", uid=uid))
            perms = [p for p in f.getlist("permissions") if p in PERMISSIONS] if role == "staff" else []
            changes = []
            if role != user["role"]:
                changes.append(f"role {user['role']} → {role}")
            if ",".join(perms) != user["permissions"] and (role == "staff" or user["role"] == "staff"):
                changes.append(f"permissions: {', '.join(perms) or 'none'}")
            if email != user["email"]:
                changes.append(f"email {user['email']} → {email}")
            execute("UPDATE users SET email=?, role=?, first_name=?, last_name=?, phone=?, title=?, permissions=?,"
                    " email_verified=?, session_version=session_version+? WHERE id=?",
                    (email, role, f.get("first_name", "").strip(), f.get("last_name", "").strip(),
                     f.get("phone", "").strip(), f.get("title", "").strip(), ",".join(perms),
                     1 if f.get("email_verified") else 0, 1 if role != user["role"] else 0, uid))
            audit("user_updated", "user", f"Updated {email}" + (": " + "; ".join(changes) if changes else ""))
            if any(c.startswith("permissions") or c.startswith("role") for c in changes):
                audit("permissions_changed", "user", f"{email}: " + "; ".join(changes))
            flash("User saved.", "success")
        elif action in ("disable", "enable"):
            if uid == g.user["id"]:
                flash("You cannot disable your own account.", "error")
            else:
                active = 1 if action == "enable" else 0
                execute("UPDATE users SET is_active=?, session_version=session_version+1 WHERE id=?", (active, uid))
                audit("user_enabled" if active else "user_disabled", "user", f"{user['email']}")
                flash(f"Account {'enabled' if active else 'disabled'}.", "success")
        elif action == "reset_email":
            send_reset(user, hours=24)
            audit("password_reset_by_admin", "user", f"Reset link emailed to {user['email']}")
            flash(f"Password reset link emailed to {user['email']}.", "success")
        elif action == "reset_temp":
            temp = generate_temp_password()
            execute("UPDATE users SET password_hash=?, must_change_password=1, session_version=session_version+1 WHERE id=?",
                    (hash_password(temp), uid))
            from ..security import end_pending_tokens
            end_pending_tokens(uid)
            audit("password_reset_by_admin", "user", f"Temporary password set for {user['email']}")
            flash(f"Temporary password for {user['email']}: {temp} — share it securely. "
                  "They must change it at next sign-in.", "success")
        elif action == "resend_verify":
            send_verification(user)
            flash("Verification email sent.", "success")
        return redirect(url_for("admin.user_edit", uid=uid))
    activity = query("SELECT * FROM audit_log WHERE user_id=? OR details LIKE ? ORDER BY id DESC LIMIT 25",
                     (uid, f"%{user['email']}%"))
    return render_template("admin/user_form.html", form=user, user=user, roles=allowed_roles,
                           perms=set(user["permissions"].split(",")), activity=activity)


# ---------------------------------------------------------------------------
# Audit log & email log
# ---------------------------------------------------------------------------
AUDIT_CATEGORIES = {
    "auth": "Login & security", "appointment": "Appointments", "user": "User management",
    "customer": "Customer records", "document": "Documents", "email": "Email activity",
    "cms": "Website & settings",
}


def _audit_filters():
    where, args = [], []
    a = request.args
    if a.get("category") in AUDIT_CATEGORIES:
        where.append("category=?"); args.append(a["category"])
    if a.get("user"):
        where.append("username LIKE ?"); args.append(f"%{a['user'].strip()}%")
    if a.get("ip"):
        where.append("ip_address LIKE ?"); args.append(f"{a['ip'].strip()}%")
    if a.get("action"):
        where.append("action LIKE ?"); args.append(f"%{a['action'].strip()}%")
    tz = agency_tz()
    for key, op, extra in (("from", ">=", 0), ("to", "<", 1)):
        if a.get(key):
            try:
                d = datetime.strptime(a[key], "%Y-%m-%d").replace(tzinfo=tz) + timedelta(days=extra)
                where.append(f"created_at {op} ?"); args.append(d.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
            except ValueError:
                pass
    return (" WHERE " + " AND ".join(where) if where else ""), args


@bp.route("/audit")
@perm_required("audit")
def audit_log():
    where, args = _audit_filters()
    page = max(int(request.args.get("page", 1) or 1), 1)
    per = 50
    total = scalar("SELECT COUNT(*) FROM audit_log" + where, args)
    rows = query("SELECT * FROM audit_log" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                 (*args, per, (page - 1) * per))
    return render_template("admin/audit.html", rows=rows, total=total, page=page, pages=max((total + per - 1) // per, 1),
                           categories=AUDIT_CATEGORIES)


from ..core import csv_safe  # noqa: E402  (shared with the backup CSV export)


@bp.route("/audit/export.csv")
@perm_required("audit")
def audit_export():
    from ..core import to_local
    where, args = _audit_filters()
    rows = query("SELECT * FROM audit_log" + where + " ORDER BY id DESC LIMIT 50000", args)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Username", "Role", "Date", "Time", "IP address", "Action", "Category", "Details", "User agent"])
    for r in rows:
        local = to_local(r["created_at"])
        w.writerow([csv_safe(v) for v in (r["username"], r["role"], local.strftime("%Y-%m-%d"),
                    local.strftime("%H:%M:%S %Z"), r["ip_address"], r["action"], r["category"], r["details"],
                    r["user_agent"])])
    audit("audit_exported", "auth", f"Exported {len(rows)} audit entries")
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=audit-log.csv"})


@bp.route("/emails")
@perm_required("audit")
def email_log():
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    where, args = [], []
    if status:
        where.append("status=?"); args.append(status)
    if q:
        where.append("(to_email LIKE ? OR subject LIKE ?)"); args += [f"%{q}%"] * 2
    rows = query("SELECT e.*, u.email AS sender FROM email_log e LEFT JOIN users u ON u.id=e.sent_by"
                 + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY e.id DESC LIMIT 300", args)
    return render_template("admin/emails.html", rows=rows, status=status, q=q,
                           mail_mode=current_app.config["MAIL_MODE"])


@bp.route("/emails/<int:eid>")
@perm_required("audit")
def email_view(eid):
    row = query("SELECT * FROM email_log WHERE id=?", (eid,), one=True)
    if not row:
        abort(404)
    return render_template("admin/email_view.html", e=row)


# ---------------------------------------------------------------------------
# Website CMS
# ---------------------------------------------------------------------------
PAGE_SCHEMAS = {
    "home": [
        ("hero_title", "Hero headline", "text"), ("hero_subtitle", "Hero text", "textarea"),
        ("hero_image", "Hero image", "image"), ("cta_text", "Button text", "text"),
        ("highlights", "Highlight cards", "list:title=Title,text=Text"),
        ("body", "Main content", "markdown"),
    ],
    "about": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"), ("image", "Image", "image"),
              ("body", "Content", "markdown")],
    "services": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"),
                 ("items", "Services", "list:title=Service name,text=Description")],
    "contact": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"),
                ("body", "Additional information", "markdown")],
    "faq": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"),
            ("items", "Questions", "list:q=Question,a=Answer")],
    "booking": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"),
                ("body", "Instructions shown on the booking page", "markdown")],
    "privacy": [("heading", "Heading", "text"), ("intro", "Introduction", "textarea"),
                ("body", "Privacy notice & disclosures", "markdown")],
}
PAGE_URLS = {"home": "public.home", "about": "public.about", "services": "public.services",
             "contact": "public.contact", "faq": "public.faq", "booking": "public.book", "privacy": "public.privacy"}


def save_image(file, prefix):
    if not file or not file.filename:
        return None, None
    name = secure_filename(file.filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in IMAGE_EXT:
        return None, "Images must be PNG, JPG, GIF, WEBP or SVG."
    data = file.read()
    if ext == "svg" and re.search(rb"<script|on\w+\s*=|javascript:", data, re.I):
        return None, "That SVG contains scripts and cannot be used."
    stored = f"{prefix}-{uuid.uuid4().hex[:12]}.{ext}"
    with open(os.path.join(current_app.config["MEDIA_DIR"], stored), "wb") as fh:
        fh.write(data)
    return f"/media/{stored}", None


def _parse_list(spec, name, form):
    keys = [k.split("=")[0] for k in spec.split(":", 1)[1].split(",")]
    indexes = sorted({int(m.group(1)) for k in form for m in [re.match(rf"^{name}-(\d+)-", k)] if m})
    items = []
    for i in indexes:
        item = {k: form.get(f"{name}-{i}-{k}", "").strip() for k in keys}
        if any(item.values()):
            items.append(item)
    return items


@bp.route("/website")
@perm_required("cms")
def website():
    pages = query("SELECT p.*, u.email AS editor FROM pages p LEFT JOIN users u ON u.id=p.updated_by ORDER BY"
                  " CASE slug WHEN 'home' THEN 1 WHEN 'about' THEN 2 WHEN 'services' THEN 3 WHEN 'contact' THEN 4"
                  " WHEN 'faq' THEN 5 ELSE 6 END")
    return render_template("admin/website.html", pages=pages, page_urls=PAGE_URLS)


@bp.route("/website/<slug>", methods=["GET", "POST"])
@perm_required("cms")
def page_edit(slug):
    page = get_page(slug)
    if not page or slug not in PAGE_SCHEMAS:
        abort(404)
    schema = PAGE_SCHEMAS[slug]
    if request.method == "POST":
        content = dict(page["content"])
        for name, label, kind in schema:
            if kind == "image":
                url, err = save_image(request.files.get(name), slug)
                if err:
                    flash(err, "error")
                elif url:
                    content[name] = url
                if request.form.get(f"{name}__remove"):
                    content[name] = ""
            elif kind.startswith("list:"):
                content[name] = _parse_list(kind, name, request.form)
            else:
                content[name] = request.form.get(name, "").strip()
        title = request.form.get("title", page["title"]).strip() or page["title"]
        execute("UPDATE pages SET title=?, content=?, updated_at=?, updated_by=? WHERE slug=?",
                (title, json.dumps(content), utcnow_str(), g.user["id"], slug))
        audit("cms_page_updated", "cms", f"Edited page: {title}")
        flash(f"“{title}” saved and published.", "success")
        if json.dumps(content) != json.dumps(page["content"]) or title != page["title"]:
            marketing.record_change(f"page:{slug}", g.user["email"])
            marketing.flash_issues("\n".join([title] + marketing._flatten(content)), flash)
        return redirect(url_for("admin.page_edit", slug=slug))
    fields = []
    for name, label, kind in schema:
        sub = []
        if kind.startswith("list:"):
            sub = [tuple(x.split("=")) for x in kind.split(":", 1)[1].split(",")]
        fields.append({"name": name, "label": label, "kind": kind.split(":")[0], "sub": sub,
                       "value": page["content"].get(name, [] if sub else "")})
    return render_template("admin/page_edit.html", page=page, fields=fields, view_url=url_for(PAGE_URLS[slug]))


@bp.route("/branding", methods=["GET", "POST"])
@perm_required("cms")
def branding():
    if request.method == "POST":
        f = request.form
        values = {k: f.get(k, "").strip() for k in (
            "agency_name", "tagline", "contact_phone", "contact_email", "contact_address", "office_hours_text",
            "license_text", "footer_text", "office_location")}
        theme = f.get("theme", "corporate_blue")
        values["theme"] = theme if theme in THEMES else "corporate_blue"
        for key in ("primary_color", "accent_color"):
            val = f.get(key, "").strip()
            values[key] = val if (f.get(f"{key}_custom") and HEX_RE.match(val)) else ""
        url, err = save_image(request.files.get("logo"), "logo")
        if err:
            flash(err, "error")
        elif url:
            values["logo"] = url
        if f.get("logo__remove"):
            values["logo"] = ""
        values["agency_name"] = " ".join(values["agency_name"].split())[:120]
        if not values["agency_name"]:
            flash("Company name is required.", "error")
            return redirect(url_for("admin.branding"))
        old_name = get_settings().get("agency_name", "")
        scheme = f.get("portal_scheme", "")
        values["portal_scheme"] = scheme if (scheme in PORTAL_SCHEMES or scheme == "brand") else get_settings().get(
            "portal_scheme", "adminlte")
        before = get_settings().get("theme")
        before_scheme = get_settings().get("portal_scheme")
        text_keys = ("agency_name", "tagline", "footer_text", "license_text")
        text_changed = any(str(get_settings().get(k, "")) != values[k] for k in text_keys)
        save_settings(values)
        if before_scheme != values["portal_scheme"]:
            label = PORTAL_SCHEMES.get(values["portal_scheme"], {}).get("name", "Match website colours")
            audit("dashboard_scheme_changed", "cms", f"Dashboard colour scheme changed to {label}")
        if old_name != values["agency_name"]:
            audit("company_name_changed", "cms", f"Company name changed from \"{old_name}\" to \"{values['agency_name']}\"")
        audit("branding_updated", "cms", "Updated logo, colors, text or contact information")
        if text_changed:
            marketing.record_change("branding", g.user["email"])
            marketing.flash_issues("\n".join(values[k] for k in text_keys), flash)
        if before != values["theme"]:
            audit("theme_changed", "cms", f"Theme changed to {THEMES[values['theme']]['name']}")
        flash("Website appearance and contact information saved.", "success")
        return redirect(url_for("admin.branding"))
    return render_template("admin/branding.html", themes=THEMES, schemes=PORTAL_SCHEMES)


# ---------------------------------------------------------------------------
# Booking & notification settings
# ---------------------------------------------------------------------------
@bp.route("/marketing-review", methods=["GET", "POST"])
@admin_required
def marketing_review():
    """Record that the compliance contact or attorney approved the current marketing text."""
    if request.method == "POST":
        reviewer = " ".join(request.form.get("reviewer", "").split())[:120]
        note = request.form.get("note", "").strip()[:500]
        known = {i["key"]: i["label"] for i in marketing.items()}
        chosen = [k for k in request.form.getlist("items") if k in known]
        if not reviewer:
            flash("Enter the name of the compliance contact or attorney who reviewed the text.", "error")
        elif not chosen:
            flash("Tick the items that were reviewed.", "error")
        else:
            for k in chosen:
                marketing.record_review(k, reviewer, note, g.user["email"])
            audit("marketing_reviewed", "cms", f"Reviewed by {reviewer}: " + "; ".join(known[k] for k in chosen)
                  + (f". Note: {note}" if note else ""))
            flash(f"Review by {reviewer} recorded for {len(chosen)} item{'s' if len(chosen) != 1 else ''}.", "success")
        return redirect(url_for("admin.marketing_review"))
    rows = marketing.statuses()
    order = {"changed": 0, "never": 1, "reviewed": 2}
    rows.sort(key=lambda r: (not any(i["level"] == "high" for i in r["issues"]), order[r["state"]], r["kind"], r["label"]))
    return render_template("admin/marketing_review.html", rows=rows,
                           pending=sum(1 for r in rows if r["state"] != "reviewed"),
                           flagged=sum(1 for r in rows if any(i["level"] == "high" for i in r["issues"])))


@bp.route("/carrier", methods=["GET", "POST"])
@admin_required
def carrier():
    """The insurance company the agency is appointed with, and which of its plans the agency offers."""
    if request.method == "POST":
        f = request.form
        name = " ".join(f.get("carrier_name", "").split())[:80]
        website = f.get("carrier_website", "").strip()[:200]
        phone = re.sub(r"[^0-9()+\-. ]", "", f.get("carrier_phone", ""))[:30].strip()
        plans = [k for k in PLAN_CATALOG if k in f.getlist("offered_plans")]
        if not name:
            flash("Enter the insurance company's name.", "error")
            return redirect(url_for("admin.carrier"))
        if website and not re.match(r"^https://[\w.-]+\.[a-z]{2,}(/\S*)?$", website, re.I):
            flash("The website must be a full https:// address.", "error")
            return redirect(url_for("admin.carrier"))
        if not plans:
            flash("Choose at least one plan you are appointed to offer.", "error")
            return redirect(url_for("admin.carrier"))
        before = get_settings()
        save_settings({"carrier_name": name, "carrier_website": website, "carrier_phone": phone, "offered_plans": plans})
        added = [PLAN_CATALOG[k]["name"] for k in plans if k not in (before.get("offered_plans") or [])]
        removed = [PLAN_CATALOG[k]["name"] for k in (before.get("offered_plans") or []) if k in PLAN_CATALOG and k not in plans]
        detail = f"Carrier: {name}. {len(plans)} plans offered."
        if added:
            detail += " Added: " + ", ".join(added) + "."
        if removed:
            detail += " Removed: " + ", ".join(removed) + "."
        audit("carrier_plans_updated", "cms", detail)
        if before.get("carrier_name") != name or sorted(before.get("offered_plans") or []) != sorted(plans):
            marketing.record_change("plans", g.user["email"])
            flash("The plan list now needs review by your compliance contact or attorney (Admin → Marketing review).", "info")
        flash("Carrier and plans saved. The website, booking form and enrollment options are updated.", "success")
        return redirect(url_for("admin.carrier"))
    return render_template("admin/carrier.html", catalog=PLAN_CATALOG, groups=PLAN_GROUPS)


@bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings():
    from zoneinfo import available_timezones
    if request.method == "POST":
        f = request.form
        hours = {}
        for day in DEFAULT_HOURS:
            if f.get(f"{day}_open_flag"):
                o, c = f.get(f"{day}_open", "09:00"), f.get(f"{day}_close", "17:00")
                if not re.match(r"^\d\d:\d\d$", o) or not re.match(r"^\d\d:\d\d$", c) or o >= c:
                    flash(f"Check the hours for {day.title()}: closing must be after opening.", "error")
                    return redirect(url_for("admin.settings"))
                hours[day] = {"open": o, "close": c}
            else:
                hours[day] = None
        tz = f.get("timezone", "America/New_York")
        closed = sorted({d.strip() for d in re.split(r"[\s,]+", f.get("closed_dates", "")) if re.match(r"^\d{4}-\d\d-\d\d$", d.strip())})
        try:
            values = {
                "business_hours": hours,
                "slot_minutes": max(10, min(240, int(f.get("slot_minutes", 30)))),
                "min_notice_hours": max(0, min(336, int(f.get("min_notice_hours", 4)))),
                "max_days_ahead": max(1, min(365, int(f.get("max_days_ahead", 60)))),
                "closed_dates": closed,
                "timezone": tz if tz in available_timezones() else "America/New_York",
                "staff_notify_email": f.get("staff_notify_email", "").strip(),
                "allow_guest_booking": bool(f.get("allow_guest_booking")),
                "guest_link_days": max(1, min(365, int(f.get("guest_link_days", 30) or 30))),
                "medicare_disclaimer_enabled": bool(f.get("medicare_disclaimer_enabled")),
                "tpmo_org_count": re.sub(r"[^0-9]", "", f.get("tpmo_org_count", ""))[:4],
                "tpmo_plan_count": re.sub(r"[^0-9]", "", f.get("tpmo_plan_count", ""))[:5],
                "tpmo_sells_all": bool(f.get("tpmo_sells_all")),
            }
        except ValueError:
            flash("Please enter whole numbers.", "error")
            return redirect(url_for("admin.settings"))
        save_settings(values)
        audit("settings_updated", "cms", "Updated booking hours and notification settings")
        flash("Settings saved.", "success")
        return redirect(url_for("admin.settings"))
    zones = sorted(z for z in available_timezones() if z.startswith(("America/", "Pacific/", "US/", "Europe/", "Africa/", "Asia/")))
    cfg = current_app.config
    integrations = {
        "mail_mode": cfg["MAIL_MODE"], "smtp_host": cfg["SMTP_HOST"],
        "google": bool(cfg["GOOGLE_CLIENT_ID"] and cfg["GOOGLE_CLIENT_SECRET"]),
        "microsoft": bool(cfg["MS_CLIENT_ID"] and cfg["MS_CLIENT_SECRET"]),
        "base_url": cfg["PUBLIC_BASE_URL"], "scheduler": cfg["ENABLE_SCHEDULER"],
    }
    return render_template("admin/settings.html", zones=zones, days=list(DEFAULT_HOURS), integrations=integrations)


# ---------------------------------------------------------------------------
# Email templates
# ---------------------------------------------------------------------------
PLACEHOLDERS = ["first_name", "customer_name", "agency_name", "agency_phone", "portal_link", "appointment_date",
                "appointment_time", "appointment_type", "broker_name", "location", "staff_message", "staff_name",
                "missing_documents", "old_appointment", "verify_link", "reset_link"]


@bp.route("/email-templates")
@admin_required
def email_templates():
    return render_template("admin/email_templates.html", rows=query("SELECT * FROM email_templates ORDER BY name"))


@bp.route("/email-templates/<key>", methods=["GET", "POST"])
@admin_required
def email_template_edit(key):
    tpl = query("SELECT * FROM email_templates WHERE key=?", (key,), one=True)
    if not tpl:
        abort(404)
    if request.method == "POST":
        subject, body = request.form.get("subject", "").strip(), request.form.get("body", "").strip()
        if not subject or not body:
            flash("Subject and body are required.", "error")
        else:
            execute("UPDATE email_templates SET subject=?, body=?, staff_can_send=?, updated_at=? WHERE key=?",
                    (subject, body, 1 if request.form.get("staff_can_send") else 0, utcnow_str(), key))
            audit("email_template_updated", "cms", f"Edited email template: {tpl['name']}")
            flash("Template saved.", "success")
            if (subject, body) != (tpl["subject"], tpl["body"]):
                marketing.record_change(f"email:{key}", g.user["email"])
                marketing.flash_issues(f"{subject}\n{body}", flash)
            return redirect(url_for("admin.email_template_edit", key=key))
    from ..emails import wrap_html, fill
    sample = {p: f"[{p}]" for p in PLACEHOLDERS}
    sample.update(first_name="Maria", customer_name="Maria Lopez", agency_name=get_settings()["agency_name"],
                  appointment_date="Tuesday, March 3, 2026", appointment_time="10:30 AM EST",
                  appointment_type="Video meeting", broker_name=full_name(g.user),
                  missing_documents="- Government ID\n- Income verification")
    preview = wrap_html(fill(tpl["subject"], sample), fill(tpl["body"], sample))
    return render_template("admin/email_template_edit.html", tpl=tpl, placeholders=PLACEHOLDERS, preview=preview)
