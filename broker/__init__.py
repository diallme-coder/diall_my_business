"""Health Insurance Broker web application."""
import os

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, send_from_directory, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import Config


def create_app(overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
        if "DATA_DIR" in overrides:
            for key, sub in (("DATABASE", "broker.db"), ("UPLOAD_DIR", "documents"), ("MEDIA_DIR", "media")):
                if key not in overrides:
                    app.config[key] = os.path.join(overrides["DATA_DIR"], sub)

    for key in ("DATA_DIR", "UPLOAD_DIR", "MEDIA_DIR"):
        os.makedirs(app.config[key], exist_ok=True)

    if app.config["SECRET_KEY"].startswith("dev-only") and not app.debug and not app.config.get("TESTING"):
        app.logger.warning("SECRET_KEY is not set. Set it before going to production.")

    if app.config["PROXY_COUNT"]:
        n = app.config["PROXY_COUNT"]
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)

    from . import db
    db.init_app(app)

    from . import appointments, core, privacy, security
    from .emails import get_template  # noqa: F401

    @app.before_request
    def _before():
        if request.endpoint == "backups.import_backup":   # backup files can be large
            request.max_content_length = app.config["BACKUP_MAX_UPLOAD_MB"] * 1024 * 1024
        security.load_current_user()
        privacy.apply_gpc_to_account()   # Sec-GPC: 1 from a signed-in person also opts out their account
        if g.get("idle_timeout"):
            msg = f"You were signed out after {g.idle_timeout} minutes of inactivity. Please sign in again."
            if request.endpoint in security.BACKGROUND_ENDPOINTS or request.accept_mimetypes.best == "application/json" \
                    or request.endpoint == "auth.keep_alive":
                return {"signed_out": True, "message": msg}, 401
            if request.endpoint != "auth.login":
                flash(msg, "warning")
                nxt = request.full_path.rstrip("?") if request.method == "GET" else None
                return redirect(url_for("auth.login", next=nxt))
            flash(msg, "warning")
        security.check_csrf()
        return security.enforce_route_policy()

    def csp():
        # Third-party hosts appear only when this visitor allowed their category (privacy.py), so a tracker
        # added outside the consent gate is blocked by the browser.
        extra = " ".join(privacy.csp_hosts()) if request.endpoint and request.endpoint != "static" else ""
        extra = (" " + extra) if extra else ""
        return ("default-src 'self'; script-src 'self'" + extra + "; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:" + extra + "; font-src 'self'; connect-src 'self'" + extra + "; "
                "frame-src 'self'" + extra + "; frame-ancestors 'self'; object-src 'none'; "
                "base-uri 'self'; form-action 'self' https://accounts.google.com https://login.microsoftonline.com")

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")   # page addresses never leave the site
        resp.headers.setdefault("Content-Security-Policy", csp())   # files/media set their own stricter policy
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.path.startswith(("/portal", "/staff", "/admin", "/account")):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def _inject():
        settings = core.get_settings()
        user = g.get("user")
        unread = 0
        nav_counts = {"pending": None}
        if user:
            unread = db.scalar("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (user["id"],))
            if user["role"] != "customer" and security.has_perm("appointments") and request.blueprint in ("staff", "admin", "backups", "auth"):
                from .views.staff import scope_sql
                scope, sargs = scope_sql()
                nav_counts["pending"] = db.scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending'" + scope, sargs)
        return {
            "site": settings,
            "theme": core.theme_vars(settings),
            "current_user": user,
            "csrf_token": security.csrf_token,
            "has_perm": security.has_perm,
            "unread_count": unread,
            "nav_counts": nav_counts,
            "settings_home_url": _settings_home_url,
            "APPT_TYPES": core.APPT_TYPES,
            "APPT_STATUSES": core.APPT_STATUSES,
            "DOC_CATEGORIES": core.DOC_CATEGORIES,
            "PERMISSIONS": core.PERMISSIONS,
            "full_name": core.full_name,
        }

    # Globals are also visible inside imported macros.
    app.jinja_env.globals.update(
        csrf_token=security.csrf_token, has_perm=security.has_perm, full_name=core.full_name,
        APPT_TYPES=core.APPT_TYPES, APPT_STATUSES=core.APPT_STATUSES, DOC_CATEGORIES=core.DOC_CATEGORIES,
        PERMISSIONS=core.PERMISSIONS, SOA_PRODUCTS=core.SOA_PRODUCTS, MEDICARE_TOPICS=core.MEDICARE_TOPICS,
        medicare_disclaimer=core.medicare_disclaimer, NON_AFFILIATION_TEXT=core.NON_AFFILIATION_TEXT,
        CONTACT_CONSENT_TEXT=core.CONTACT_CONSENT_TEXT, ENROLLMENT_STATUSES=core.ENROLLMENT_STATUSES,
        portal_palette=core.portal_palette, PORTAL_SCHEMES=core.PORTAL_SCHEMES,
        idle_seconds_left=security.idle_seconds_left, idle_minutes=security.idle_minutes,
        calendar_months=appointments.calendar_months, timezone_label=appointments.timezone_label,
        offered_plans=core.offered_plans, carrier_disclosure=core.carrier_disclosure, plan_name=core.plan_name,
        booking_topics=core.booking_topics, is_medicare_topic=core.is_medicare_topic, medicare_plan_names=core.medicare_plan_names,
        PLAN_CATALOG=core.PLAN_CATALOG, PLAN_GROUPS=core.PLAN_GROUPS, NYSOH_CONTACT=core.NYSOH_CONTACT,
        field_errors=core.field_errors, privacy_state=privacy.state, privacy_scripts=privacy.scripts_for_page, show_privacy_banner=privacy.show_banner,
        privacy_storage_to_clear=privacy.storage_to_clear, PRIVACY_CATEGORIES=privacy.CATEGORIES,
        PRIVACY_INVENTORY=privacy.INVENTORY, PRIVACY_SCRIPTS=privacy.SCRIPTS,
    )
    app.jinja_env.filters.update(
        md=core.render_text, date=core.fmt_date, short_date=core.fmt_short_date, time=core.fmt_time,
        datetime=core.fmt_datetime, ago=core.time_ago,
        plain_date=core.fmt_plain_date,
        safe_url=lambda v: v if isinstance(v, str) and v.lower().startswith(("https://", "http://")) else "",
        mon=lambda v: core.to_local(v).strftime("%b") if v else "",
        dom=lambda v: str(core.to_local(v).day) if v else "",
        time_sec=lambda v: core.to_local(v).strftime("%H:%M:%S %Z") if v else "",
        weekday=lambda v: core.to_local(v).strftime("%a") if v else "",
        plain_date_iso=lambda v: _local_iso(core, v),
        long_day=lambda v: _long_day(v),
        filesize=lambda n: f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB",
    )

    @app.route("/media/<path:filename>")
    @security.public
    def media(filename):
        if "/" in filename or filename.startswith("."):
            abort(404)
        resp = send_from_directory(app.config["MEDIA_DIR"], filename, max_age=86400)
        if filename.lower().endswith(".svg"):
            resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        return resp

    from .views import admin, auth, backups, customer, public, staff
    app.register_blueprint(public.bp)
    app.register_blueprint(auth.bp)
    app.register_blueprint(customer.bp)
    app.register_blueprint(staff.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(backups.bp)

    for code, title, text in (
        (400, "Bad request", "Something about that request was not right."),
        (403, "Access denied", "You do not have permission to view this page."),
        (404, "Page not found", "We could not find the page you were looking for."),
        (413, "File too large", "That file is larger than the upload limit."),
        (500, "Something went wrong", "An unexpected error occurred. Please try again."),
    ):
        app.register_error_handler(code, _error_handler(code, title, text))

    missing = security.unguarded_endpoints(app)
    if missing:  # a route without an access policy is a bug: refuse to start
        raise RuntimeError("Routes without an access policy: " + ", ".join(missing))

    _register_cli(app)
    _bootstrap_admin(app)

    from .scheduler import init_scheduler
    init_scheduler(app)
    return app


def _error_handler(code, title, text):
    def handler(err):
        message = getattr(err, "description", None) if code == 400 else None
        return render_template("error.html", code=code, title=title, text=message or text), code
    return handler


def _bootstrap_admin(app):
    """Make sure the ADMIN_EMAIL account is an administrator when no administrator exists yet.

    - No account with that email: create it as an admin.
    - The email already belongs to a customer (e.g. it was registered on the website first):
      promote it to admin and reset its password to ADMIN_PASSWORD. Resetting the password and
      ending its sessions means someone else who registered that email cannot keep using it.
    The starting password must be replaced at first sign-in.
    """
    email, password = (app.config["ADMIN_EMAIL"] or "").strip().lower(), app.config["ADMIN_PASSWORD"]
    if not (email and password):
        return
    from .db import connect, utcnow_str
    from .security import hash_password
    conn = connect(app.config["DATABASE"])
    try:
        if conn.execute("SELECT COUNT(*) FROM users WHERE role='admin'").fetchone()[0] == 0:
            existing = conn.execute("SELECT id, role FROM users WHERE email=?", (email,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE users SET role='admin', permissions='', password_hash=?, email_verified=1, is_active=1,"
                    " must_change_password=1, session_version=session_version+1, last_login_at=NULL WHERE id=?",
                    (hash_password(password), existing["id"]))
                conn.execute(
                    "INSERT INTO audit_log(user_id, username, role, action, category, details, ip_address, created_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (existing["id"], email, "admin", "user_promoted_admin", "user",
                     f"{email} promoted from {existing['role']} to administrator from server settings (ADMIN_EMAIL)",
                     "system", utcnow_str()))
            else:
                conn.execute(
                    "INSERT INTO users(email, password_hash, role, first_name, last_name, email_verified,"
                    " must_change_password, created_at) VALUES (?,?,?,?,?,1,1,?)",
                    (email, hash_password(password), "admin", "Site", "Administrator", utcnow_str()))
            conn.commit()
        # The starting password comes from server settings, so it must be replaced at first sign-in.
        conn.execute("UPDATE users SET must_change_password=1 WHERE email=? AND role='admin' AND last_login_at IS NULL",
                     (email,))
        conn.commit()
    finally:
        conn.close()


def _register_cli(app):
    @app.cli.command("create-admin")
    @click.option("--email", prompt=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--first-name", default="Site")
    @click.option("--last-name", default="Administrator")
    def create_admin(email, password, first_name, last_name):
        """Create an administrator account."""
        from .db import execute, query, utcnow_str
        from .security import hash_password, password_problems
        problems = password_problems(password)
        if problems:
            raise click.ClickException("Password needs " + ", ".join(problems))
        if query("SELECT id FROM users WHERE email=?", (email.lower(),), one=True):
            raise click.ClickException("A user with that email already exists.")
        execute("INSERT INTO users(email, password_hash, role, first_name, last_name, email_verified, created_at)"
                " VALUES (?,?,'admin',?,?,1,?)",
                (email.strip().lower(), hash_password(password), first_name, last_name, utcnow_str()))
        click.echo(f"Administrator {email} created.")

    @app.cli.command("send-reminders")
    def send_reminders():
        """Send due 24-hour appointment reminders (for cron)."""
        from .appointments import send_due_reminders
        click.echo(f"Sent {send_due_reminders()} reminder(s).")

    @app.cli.command("seed-demo")
    def seed_demo():
        """Create demo staff and customer accounts with sample appointments."""
        from .demo import seed
        for line in seed():
            click.echo(line)


def _local_iso(core, value):
    """UTC timestamp -> agency-local calendar date 'YYYY-MM-DD' ('' if not a timestamp)."""
    try:
        return core.to_local(value).date().isoformat() if value else ""
    except (ValueError, TypeError, AttributeError):
        return ""


def _long_day(iso):
    """'2026-12-09' -> 'Wednesday, December 9, 2026'."""
    from datetime import date as _date
    try:
        d = _date.fromisoformat(iso)
    except (ValueError, TypeError):
        return ""
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


def _settings_home_url():
    """First Settings page the signed-in staff member may open (None if none)."""
    from flask import url_for
    from . import security
    user = g.get("user")
    if not user or user["role"] == "customer":
        return None
    if user["role"] == "admin" or security.has_perm("cms"):
        return url_for("admin.branding")
    if security.has_perm("users"):
        return url_for("admin.users")
    if security.has_perm("audit"):
        return url_for("admin.audit_log")
    return None
