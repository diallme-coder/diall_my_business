"""Authentication, sessions, CSRF protection, roles and permissions, one-time tokens."""
import hashlib
import hmac
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import abort, current_app, flash, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .core import DB_FMT, PERMISSIONS
from .db import execute, query, scalar, utcnow_str

# ---------------------------------------------------------------------------
# Passwords
# ---------------------------------------------------------------------------
def hash_password(password):
    return generate_password_hash(password)


def verify_password(hash_, password):
    try:
        return check_password_hash(hash_, password)
    except Exception:
        return False


def password_problems(password):
    problems = []
    if len(password or "") < 10:
        problems.append("at least 10 characters")
    if not any(c.isalpha() for c in password or ""):
        problems.append("a letter")
    if not any(c.isdigit() for c in password or ""):
        problems.append("a number")
    return problems


def generate_temp_password():
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10)) + str(secrets.randbelow(10))


# ---------------------------------------------------------------------------
# Users and permissions
# ---------------------------------------------------------------------------
def get_user(user_id):
    return query("SELECT * FROM users WHERE id = ?", (user_id,), one=True)


def user_permissions(user):
    if not user:
        return set()
    if user["role"] == "admin":
        return set(PERMISSIONS)
    if user["role"] == "staff":
        return {p for p in user["permissions"].split(",") if p in PERMISSIONS}
    return set()


def has_perm(perm, user=None):
    user = user if user is not None else g.get("user")
    return perm in user_permissions(user)


def login_user(user):
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["sv"] = user["session_version"]
    session["seen"] = int(time.time())
    session["csrf"] = secrets.token_urlsafe(32)
    execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utcnow_str(), user["id"]))


def logout_user():
    session.clear()


def load_current_user():
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    user = get_user(uid)
    # Disabled accounts and password changes end every open session.
    if not user or not user["is_active"] or user["session_version"] != session.get("sv"):
        session.clear()
        return
    # Inactivity sign-out: 30 minutes for customers and staff, 60 for admins (configurable).
    now = int(time.time())
    limit = idle_minutes(user) * 60
    seen = session.get("seen") or now
    if now - seen > limit:
        from .core import audit
        g.user = user
        audit("session_timeout", "auth", f"Signed out after {idle_minutes(user)} minutes of inactivity")
        g.user = None
        session.clear()
        g.idle_timeout = idle_minutes(user)
        return
    # Background polling (live counts) must not keep an unattended session alive.
    if request.endpoint not in BACKGROUND_ENDPOINTS and now - seen >= 15:
        session["seen"] = now
    g.user = user


BACKGROUND_ENDPOINTS = {"auth.live", "static", "media"}


def idle_minutes(user):
    limits = current_app.config.get("IDLE_MINUTES") or {}
    return int(limits.get(user["role"], 30))


def idle_seconds_left():
    """Seconds before the current user is signed out for inactivity (for the page countdown)."""
    if not g.get("user"):
        return 0
    return max(0, idle_minutes(g.user) * 60 - (int(time.time()) - (session.get("seen") or int(time.time()))))


def home_for(user):
    if not user:
        return url_for("public.home")
    if user["role"] == "customer":
        return url_for("customer.dashboard")
    if user["role"] == "admin":
        return url_for("staff.dashboard")
    return url_for("staff.dashboard")


# ---------------------------------------------------------------------------
# Route access policies. Every view must declare one; the global guard below
# refuses any route that doesn't (default deny) and re-checks role by URL area.
# ---------------------------------------------------------------------------
STAFF_ROLES = ("staff", "admin")
# URL areas that only staff/admins may ever reach, whatever the view decorator says.
PROTECTED_PREFIXES = {"/staff/": STAFF_ROLES, "/admin/": STAFF_ROLES}


def _policy(view, value):
    view.access_policy = value
    return view


def public(view):
    """Mark a view as intentionally reachable without signing in."""
    return _policy(view, "public")


def enforce_route_policy():
    """Global before_request guard (defense in depth on top of the view decorators)."""
    endpoint = request.endpoint
    if endpoint is None or endpoint == "static":
        return None  # 404s and static assets
    view = current_app.view_functions.get(endpoint)
    if getattr(view, "access_policy", None) is None:
        current_app.logger.error("Route %s has no access policy; refusing (default deny)", endpoint)
        abort(403)
    for prefix, roles in PROTECTED_PREFIXES.items():
        if request.path.startswith(prefix):
            if not g.get("user"):
                return redirect(url_for("auth.login", next=request.full_path))
            if g.user["role"] not in roles:
                abort(403)
    return None


def unguarded_endpoints(app):
    """Endpoints without a declared policy. Must be empty; checked at start-up and in tests."""
    return sorted(ep for ep, view in app.view_functions.items()
                  if ep != "static" and getattr(view, "access_policy", None) is None)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.get("user"):
            flash("Please sign in to continue.", "info")
            return redirect(url_for("auth.login", next=request.full_path))
        if g.user["must_change_password"] and request.endpoint not in ("auth.change_password", "auth.logout"):
            flash("Please choose a new password before continuing.", "warning")
            return redirect(url_for("auth.change_password"))
        return view(*args, **kwargs)
    return _policy(wrapped, "login")


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return _policy(wrapped, "role:" + ",".join(roles))
    return decorator


def perm_required(*perms):
    """Staff/admin only, and the user must hold every listed permission."""
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in STAFF_ROLES or not all(has_perm(p) for p in perms):
                abort(403)
            return view(*args, **kwargs)
        return _policy(wrapped, "perm:" + ",".join(perms))
    return decorator


# ---------------------------------------------------------------------------
# CSRF: every POST must carry the session token (form field or header).
# ---------------------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


# Machine-to-machine endpoints authenticated by a secret token instead of a browser session.
CSRF_EXEMPT = {"backups.cron"}


def check_csrf():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE") or request.endpoint in CSRF_EXEMPT:
        return
    if current_app.config.get("TESTING") and current_app.config.get("CSRF_DISABLED"):
        return
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("csrf") or ""
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400, description="Your session expired. Please go back, refresh the page and try again.")


# ---------------------------------------------------------------------------
# One-time tokens (email verification, password reset)
# ---------------------------------------------------------------------------
def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(user_id, purpose, hours):
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime(DB_FMT)
    # Only the newest token of a purpose stays valid.
    execute("UPDATE tokens SET used_at = ? WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
            (utcnow_str(), user_id, purpose))
    execute(
        "INSERT INTO tokens(user_id, purpose, token_hash, expires_at, created_at) VALUES (?,?,?,?,?)",
        (user_id, purpose, _hash_token(token), expires, utcnow_str()),
    )
    return token


def peek_token(token, purpose):
    return query(
        "SELECT * FROM tokens WHERE token_hash = ? AND purpose = ? AND used_at IS NULL AND expires_at > ?",
        (_hash_token(token or ""), purpose, utcnow_str()), one=True,
    )


def consume_token(token, purpose):
    row = peek_token(token, purpose)
    if not row:
        return None
    execute("UPDATE tokens SET used_at = ? WHERE id = ?", (utcnow_str(), row["id"]))
    return row["user_id"]


# ---------------------------------------------------------------------------
# Brute-force protection based on the audit log
# ---------------------------------------------------------------------------
def login_locked(email, ip):
    """Lock by email *from this connection*, so a stranger can't lock the real owner out.
    A connection trying many accounts, or a flood against one account from many places, is also stopped."""
    cfg = current_app.config
    since = (datetime.now(timezone.utc) - timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"])).strftime(DB_FMT)
    q = "SELECT COUNT(*) FROM audit_log WHERE action = 'login_failed' AND created_at > ?"
    by_pair = scalar(q + " AND username = ? AND ip_address = ?", (since, email.lower(), ip))
    by_ip = scalar(q + " AND ip_address = ?", (since, ip))
    by_email = scalar(q + " AND username = ?", (since, email.lower()))
    limit = cfg["LOGIN_MAX_ATTEMPTS"]
    return by_pair >= limit or by_ip >= limit * 4 or by_email >= limit * 10


def too_many(actions, minutes, limit, ip=None, username=None):
    """True when the audit log already holds `limit` of these actions recently (per IP and/or email)."""
    since = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(DB_FMT)
    marks = ",".join("?" for _ in actions)
    sql, args = f"SELECT COUNT(*) FROM audit_log WHERE action IN ({marks}) AND created_at > ?", [*actions, since]
    if ip is not None:
        sql += " AND ip_address = ?"; args.append(ip)
    if username is not None:
        sql += " AND username = ?"; args.append(username.lower())
    return scalar(sql, args) >= limit


def end_pending_tokens(user_id):
    """Cancel every unused reset/verification link, e.g. after a password change."""
    execute("UPDATE tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL", (utcnow_str(), user_id))


def safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None
