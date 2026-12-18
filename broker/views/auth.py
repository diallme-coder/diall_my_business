"""Registration, sign in/out, email verification, password reset and account settings."""
from flask import Blueprint, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from ..core import audit, form_error, full_name
from ..db import execute, query, utcnow_str
from ..emails import base_values, send_template
from ..security import (consume_token, create_token, end_pending_tokens, get_user, hash_password, home_for, idle_minutes,
                        login_locked, too_many,
                        login_required, login_user, public, logout_user, password_problems, peek_token, safe_next,
                        verify_password)

bp = Blueprint("auth", __name__)

PROFILE_FIELDS = ("first_name", "last_name", "phone", "date_of_birth", "address", "city", "state", "zip",
                  "preferred_language", "preferred_contact", "household_size", "current_coverage")


def send_verification(user):
    token = create_token(user["id"], "verify", hours=48)
    values = base_values(user)
    values["verify_link"] = f"{current_app.config['PUBLIC_BASE_URL']}{url_for('auth.verify_email', token=token)}"
    send_template("verify_email", user["email"], values, user_id=user["id"])


def send_reset(user, template="password_reset", hours=2):
    token = create_token(user["id"], "reset", hours=hours)
    values = base_values(user)
    values["reset_link"] = f"{current_app.config['PUBLIC_BASE_URL']}{url_for('auth.reset_password', token=token)}"
    values["expires_hours"] = hours
    send_template(template, user["email"], values, user_id=user["id"])


@bp.route("/register", methods=["GET", "POST"])
@public
def register():
    if g.user:
        return redirect(home_for(g.user))
    form = request.form
    if request.method == "POST":
        email = form.get("email", "").strip().lower()
        password = form.get("password", "")
        errors = []
        if too_many(("register", "guest_account_claim_requested"), 60, 5, ip=request.remote_addr or ""):
            flash("Too many sign-ups from your connection. Please try again later or call us.", "error")
            return render_template("auth/register.html", form=form), 429
        if not form.get("first_name", "").strip() or not form.get("last_name", "").strip():
            errors.append(("first_name" if not form.get("first_name", "").strip() else "last_name",
                           "Please enter your first and last name."))
        if "@" not in email or "." not in email.split("@")[-1]:
            errors.append(("email", "Enter an email address like name@example.com."))
        problems = password_problems(password)
        if problems:
            errors.append(("password", "Password needs " + ", ".join(problems) + "."))
        if password != form.get("confirm_password"):
            errors.append(("confirm_password", "Passwords do not match. Type the same password in both boxes."))
        if not form.get("consent"):
            errors.append(("consent", "Please agree to the privacy notice to create an account."))
        existing = query("SELECT * FROM users WHERE email = ?", (email,), one=True) if not errors else None
        if existing and existing["role"] == "customer" and existing["is_guest"] and existing["is_active"]:
            # They booked before without an account. Prove email ownership before showing their history.
            send_reset(existing, template="account_claim", hours=24)
            audit("guest_account_claim_requested", "auth", "Guest asked to create an account", user=existing)
            flash("You've booked with us before using this email. We sent you a link to finish creating your "
                  "account; your earlier appointments will be in it.", "success")
            return redirect(url_for("auth.login"))
        if existing:
            errors.append(("email", "An account with that email already exists. Try signing in or resetting your password."))
        if errors:
            for field, e in errors:
                form_error(field, e)
            return render_template("auth/register.html", form=form), 400
        user_id = execute(
            "INSERT INTO users(email, password_hash, role, first_name, last_name, phone, preferred_language, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (email, hash_password(password), "customer", form["first_name"].strip(), form["last_name"].strip(),
             form.get("phone", "").strip(), form.get("preferred_language", "English"), utcnow_str()),
        )
        user = get_user(user_id)
        audit("register", "auth", "Customer account created", user=user)
        send_verification(user)
        login_user(user)
        flash("Welcome! We sent a confirmation link to your email. Please verify it to book appointments.", "success")
        return redirect(url_for("customer.dashboard"))
    return render_template("auth/register.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
@public
def login():
    if g.user:
        return redirect(home_for(g.user))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        ip = request.remote_addr or ""
        if login_locked(email, ip):
            flash("Too many failed sign-in attempts. Please wait 15 minutes or reset your password.", "error")
            return render_template("auth/login.html", email=email), 429
        user = query("SELECT * FROM users WHERE email = ?", (email,), one=True)
        if not user or not verify_password(user["password_hash"], password):
            audit("login_failed", "auth", "Wrong email or password", user={"id": user["id"] if user else None,
                                                                            "email": email, "role": user["role"] if user else ""})
            form_error("password", "Incorrect email or password.")
            return render_template("auth/login.html", email=email), 401
        if not user["is_active"]:
            audit("login_blocked", "auth", "Sign-in attempt on a disabled account", user=user)
            flash("This account has been disabled. Please contact the agency.", "error")
            return render_template("auth/login.html", email=email), 403
        login_user(user)
        g.user = get_user(user["id"])
        audit("login", "auth", f"Signed in as {user['role']}")
        target = safe_next(request.args.get("next"))
        return redirect(target or home_for(user))
    return render_template("auth/login.html", email="")


@bp.route("/logout", methods=["POST"])
@public
def logout():
    if request.form.get("reason") == "timeout" and g.user:
        # The page's inactivity timer ran out (the server enforces the same limit on its own).
        minutes = idle_minutes(g.user)
        audit("session_timeout", "auth", f"Signed out after {minutes} minutes of inactivity")
        logout_user()
        flash(f"You were signed out after {minutes} minutes of inactivity. Please sign in again.", "warning")
        return redirect(url_for("auth.login", next=safe_next(request.form.get("next")) or None))
    if g.user:
        audit("logout", "auth", "Signed out")
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("public.home"))


@bp.route("/account/keep-alive", methods=["POST"])
@login_required
def keep_alive():
    """The person is active on an open page: keep the session alive (the request itself does that)."""
    from ..security import idle_seconds_left
    resp = jsonify({"seconds_left": idle_seconds_left()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/forgot-password", methods=["GET", "POST"])
@public
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:200]
        ip = request.remote_addr or ""
        limited = (too_many(("password_reset_form",), 60, 5, ip=ip)
                   or too_many(("password_reset_form",), 60, 3, username=email))
        audit("password_reset_form", "auth", "Reset requested" + (" (rate limited, nothing sent)" if limited else ""),
              user={"id": None, "email": email, "role": ""})
        user = None if limited else query("SELECT * FROM users WHERE email = ? AND is_active = 1", (email,), one=True)
        if user:
            send_reset(user)
            audit("password_reset_requested", "auth", "Reset link emailed", user=user)
        # Same message either way so the form cannot be used to discover accounts.
        flash("If an account exists for that email, a reset link is on its way.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html")


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
@public
def reset_password(token):
    row = peek_token(token, "reset")
    if not row:
        flash("That reset link is invalid or has expired. Please request a new one.", "error")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "POST":
        password = request.form.get("password", "")
        problems = password_problems(password)
        if problems or password != request.form.get("confirm_password"):
            if problems:
                form_error("password", "Password needs " + ", ".join(problems) + ".")
            else:
                form_error("confirm_password", "Passwords do not match. Type the same password in both boxes.")
            return render_template("auth/reset.html", token=token), 400
        user_id = consume_token(token, "reset")
        end_pending_tokens(user_id)
        execute("UPDATE users SET password_hash=?, session_version=session_version+1, must_change_password=0,"
                " email_verified=1, is_guest=0 WHERE id=?", (hash_password(password), user_id))
        user = get_user(user_id)
        audit("password_reset", "auth", "Password changed with reset link", user=user)
        flash("Your password was updated. Please sign in.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/reset.html", token=token)


@bp.route("/verify-email/<token>")
@public
def verify_email(token):
    user_id = consume_token(token, "verify")
    if not user_id:
        flash("That verification link is invalid or has expired.", "error")
        return redirect(url_for("auth.verify_notice") if g.user else url_for("auth.login"))
    execute("UPDATE users SET email_verified = 1 WHERE id = ?", (user_id,))
    audit("email_verified", "auth", "Email address verified", user=get_user(user_id))
    flash("Thank you! Your email address is verified.", "success")
    return redirect(home_for(g.user) if g.user else url_for("auth.login"))


@bp.route("/verify-email", methods=["GET", "POST"])
@login_required
def verify_notice():
    if request.method == "POST":
        if not g.user["email_verified"]:
            if too_many(("verification_resent",), 60, 3, username=g.user["email"]):
                flash("We've already sent several links. Please check your spam folder or try again in an hour.", "error")
            else:
                send_verification(g.user)
                audit("verification_resent", "auth", "Verification link resent")
                flash("A new verification link was sent to " + g.user["email"] + ".", "success")
        return redirect(url_for("auth.verify_notice"))
    return render_template("auth/verify_notice.html")


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    user = g.user
    if request.method == "POST":
        values = {f: request.form.get(f, "").strip()[:200] for f in PROFILE_FIELDS}
        if not values["first_name"] or not values["last_name"]:
            flash("First and last name are required.", "error")
            return render_template("auth/account.html", form=request.form), 400
        if user["role"] != "customer":
            values = {k: values[k] for k in ("first_name", "last_name", "phone")}
            values["title"] = request.form.get("title", "").strip()[:100]
        sets = ", ".join(f"{k}=?" for k in values)
        execute(f"UPDATE users SET {sets} WHERE id=?", (*values.values(), user["id"]))
        audit("profile_updated", "user", "Updated own profile")
        flash("Your profile was saved.", "success")
        return redirect(url_for("auth.account"))
    return render_template("auth/account.html", form=user)


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("password", "")
        if not verify_password(g.user["password_hash"], current):
            form_error("current_password", "Your current password is incorrect.")
        elif password_problems(new):
            form_error("password", "New password needs " + ", ".join(password_problems(new)) + ".")
        elif new != request.form.get("confirm_password"):
            form_error("confirm_password", "New passwords do not match. Type the same password in both boxes.")
        elif new == current:
            form_error("password", "Choose a password different from your current one.")
        else:
            execute("UPDATE users SET password_hash=?, session_version=session_version+1, must_change_password=0 WHERE id=?",
                    (hash_password(new), g.user["id"]))
            end_pending_tokens(g.user["id"])
            user = get_user(g.user["id"])
            login_user(user)   # keep this session, end all others
            audit("password_changed", "auth", "Changed own password", user=user)
            flash("Password updated. Other devices have been signed out.", "success")
            return redirect(home_for(user))
        return render_template("auth/password.html"), 400
    return render_template("auth/password.html")


@bp.route("/notifications", methods=["GET", "POST"])
@login_required
def notifications():
    if request.method == "POST":
        execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (g.user["id"],))
        return redirect(url_for("auth.notifications"))
    items = query("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 100", (g.user["id"],))
    return render_template("auth/notifications.html", items=items)


@bp.route("/account/live")
@login_required
def live():
    """Small JSON snapshot polled by open portal pages, so counts update without reloading.
    Only numbers the user may already see on their own pages are returned."""
    from ..db import scalar
    from ..security import has_perm
    data = {"unread": scalar("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (g.user["id"],))}
    if g.user["role"] != "customer" and has_perm("appointments"):
        from .staff import _local_day_bounds, scope_sql
        scope, sargs = scope_sql()
        t0, t1 = _local_day_bounds()
        data["pending"] = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending'" + scope, sargs)
        data["today"] = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status IN ('confirmed','completed')"
                               " AND a.start_at >= ? AND a.start_at < ?" + scope, (t0, t1, *sargs))
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/notifications/<int:nid>")
@login_required
def open_notification(nid):
    item = query("SELECT * FROM notifications WHERE id=? AND user_id=?", (nid, g.user["id"]), one=True)
    if not item:
        return redirect(url_for("auth.notifications"))
    execute("UPDATE notifications SET is_read=1 WHERE id=?", (nid,))
    return redirect(safe_next(item["link"]) or url_for("auth.notifications"))


__all__ = ["bp", "send_reset", "send_verification", "full_name"]
