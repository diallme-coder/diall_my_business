"""Authentication, sessions, CSRF protection, roles and permissions, one-time tokens."""
import hashlib
import hmac
import secrets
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
    g.user = user


def home_for(user):
    if not user:
        return url_for("public.home")
    if user["role"] == "customer":
        return url_for("customer.dashboard")
    if user["role"] == "admin":
        return url_for("staff.dashboard")
    return url_for("staff.dashboard")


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
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def perm_required(perm):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] == "customer" or not has_perm(perm):
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# CSRF: every POST must carry the session token (form field or header).
# ---------------------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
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
    cfg = current_app.config
    since = (datetime.now(timezone.utc) - timedelta(minutes=cfg["LOGIN_LOCK_MINUTES"])).strftime(DB_FMT)
    by_email = scalar(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'login_failed' AND username = ? AND created_at > ?",
        (email.lower(), since),
    )
    by_ip = scalar(
        "SELECT COUNT(*) FROM audit_log WHERE action = 'login_failed' AND ip_address = ? AND created_at > ?",
        (ip, since),
    )
    return by_email >= cfg["LOGIN_MAX_ATTEMPTS"] or by_ip >= cfg["LOGIN_MAX_ATTEMPTS"] * 4


def safe_next(target):
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None
