"""Outgoing email: editable templates, branded HTML layout, SMTP delivery and the email log."""
import re
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import make_msgid

from flask import current_app, g, has_request_context
from markupsafe import escape

from .core import (APPT_TYPES, NON_AFFILIATION_TEXT, audit, fmt_date, fmt_datetime, fmt_time, full_name, get_settings,
                   medicare_disclaimer, render_text, strip_text, theme_vars)
from .db import connect, execute, query, utcnow_str


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
def get_template(key):
    return query("SELECT * FROM email_templates WHERE key = ?", (key,), one=True)


def fill(text, values):
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value if value is not None else ""))
    return text


def base_values(user=None):
    s = get_settings()
    cfg = current_app.config
    values = {
        "agency_name": s.get("agency_name", ""),
        "agency_phone": s.get("contact_phone", ""),
        "agency_email": s.get("contact_email", ""),
        "portal_link": cfg["PUBLIC_BASE_URL"] + "/portal",
    }
    if user:
        values.update(first_name=user["first_name"] or "there", customer_name=full_name(user),
                      customer_email=user["email"])
        if user["role"] == "customer" and user["is_guest"]:
            # Guests have no portal: link to their latest appointment's private page instead.
            from datetime import datetime, timedelta, timezone
            from .core import DB_FMT, get_setting
            days = int(get_setting("guest_link_days", 30) or 30)
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(DB_FMT)
            row = query("SELECT manage_token FROM appointments WHERE customer_id=? AND manage_token IS NOT NULL"
                        " AND end_at >= ? ORDER BY id DESC LIMIT 1", (user["id"], cutoff), one=True)
            values["portal_link"] = (f"{cfg['PUBLIC_BASE_URL']}/appointment/{row['manage_token']}" if row
                                     else f"{cfg['PUBLIC_BASE_URL']}/register")
    if has_request_context() and g.get("user") and g.user["role"] != "customer":
        values["staff_name"] = full_name(g.user)
    else:
        values.setdefault("staff_name", s.get("agency_name", ""))
    return values


def appointment_values(appt, customer=None, broker=None):
    s = get_settings()
    cfg = current_app.config
    customer = customer or query("SELECT * FROM users WHERE id = ?", (appt["customer_id"],), one=True)
    if broker is None and appt["broker_id"]:
        broker = query("SELECT * FROM users WHERE id = ?", (appt["broker_id"],), one=True)
    if appt["appt_type"] == "in_person":
        location = appt["location"] or s.get("office_location", "")
    elif appt["appt_type"] == "phone":
        location = f"We will call you at {customer['phone'] or 'the number on file'}"
    else:
        location = appt["meeting_link"] or "A video link will be sent before your meeting"
    values = base_values(customer)
    values.update(
        appointment_date=fmt_date(appt["start_at"]),
        appointment_time=fmt_time(appt["start_at"]),
        appointment_type=APPT_TYPES.get(appt["appt_type"], appt["appt_type"]),
        broker_name=full_name(broker) if broker else "Our team",
        location=location,
        comments=appt["customer_comments"] or "None",
        staff_message=appt["staff_message"] or "",
        staff_link=f"{cfg['PUBLIC_BASE_URL']}/staff/appointments/{appt['id']}",
        portal_link=f"{cfg['PUBLIC_BASE_URL']}/portal/appointments",
    )
    if customer["is_guest"] and appt["manage_token"]:
        values["portal_link"] = f"{cfg['PUBLIC_BASE_URL']}/appointment/{appt['manage_token']}"
    return values


def render_template_email(key, values, subject=None, body=None):
    tpl = get_template(key)
    subject = fill(subject if subject is not None else tpl["subject"], values)
    body = fill(body if body is not None else tpl["body"], values)
    return subject, body


# ---------------------------------------------------------------------------
# HTML layout
# ---------------------------------------------------------------------------
def wrap_html(subject, body_markdown):
    s = get_settings()
    t = theme_vars(s)
    link_style = f"color:{t['primary']};font-weight:600;"
    content = str(render_text(body_markdown, link_style=link_style))
    content = content.replace("<p>", '<p style="margin:0 0 14px;line-height:1.55;">')
    content = content.replace("<ul>", '<ul style="margin:0 0 14px;padding-left:20px;line-height:1.7;">')
    content = content.replace("<h2>", f'<h2 style="margin:18px 0 8px;font-size:18px;color:{t["primary_dark"]};">')
    content = content.replace("<h3>", f'<h3 style="margin:14px 0 6px;font-size:16px;color:{t["primary_dark"]};">')
    address = str(escape(s.get("contact_address", ""))).replace("\n", "<br>")
    # Medicare rules require the disclaimer in electronic communications too.
    legal = escape(" ".join(x for x in (medicare_disclaimer(s), NON_AFFILIATION_TEXT, s.get("license_text", "")) if x))
    return f"""<!DOCTYPE html><html><body style="margin:0;background:#f1f3f7;font-family:Segoe UI,Arial,sans-serif;color:#1e2433;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f3f7;padding:24px 0;"><tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:10px;overflow:hidden;">
<tr><td style="background:{t['primary']};padding:20px 28px;color:#ffffff;font-size:20px;font-weight:700;">{escape(s.get('agency_name', ''))}</td></tr>
<tr><td style="padding:28px;font-size:15px;">{content}</td></tr>
<tr><td style="padding:18px 28px;background:#f7f8fb;color:#6b7385;font-size:12px;line-height:1.5;">
{escape(s.get('agency_name', ''))} &middot; {escape(s.get('contact_phone', ''))} &middot; {escape(s.get('contact_email', ''))}<br>{address}
<p style="margin:10px 0 0;">{legal}</p></td></tr>
</table></td></tr></table></body></html>"""


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
def _deliver(config, log_id, to_email, subject, html, text, attachments):
    conn = connect(config["DATABASE"])
    try:
        if config["MAIL_MODE"] != "smtp":
            print(f"\n=== EMAIL (console mode) to {to_email}: {subject}\n{text}\n===\n", flush=True)
            conn.execute("UPDATE email_log SET status='logged', sent_at=? WHERE id=?", (utcnow_str(), log_id))
            conn.commit()
            return
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = config["MAIL_FROM"]
        msg["To"] = to_email
        msg["Message-ID"] = make_msgid()
        msg.set_content(text)
        msg.add_alternative(html, subtype="html")
        for filename, data, mime in attachments or []:
            maintype, subtype = mime.split("/", 1)
            msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
        if config["SMTP_SSL"]:
            server = smtplib.SMTP_SSL(config["SMTP_HOST"], config["SMTP_PORT"], timeout=20,
                                      context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(config["SMTP_HOST"], config["SMTP_PORT"], timeout=20)
            if config["SMTP_STARTTLS"]:
                server.starttls(context=ssl.create_default_context())
        with server:
            if config["SMTP_USER"]:
                server.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
            server.send_message(msg)
        conn.execute("UPDATE email_log SET status='sent', sent_at=? WHERE id=?", (utcnow_str(), log_id))
        conn.commit()
    except Exception as exc:  # never crash a request because email failed
        conn.execute("UPDATE email_log SET status='failed', error=? WHERE id=?", (str(exc)[:500], log_id))
        conn.execute(
            "INSERT INTO audit_log(username, action, category, details, ip_address, created_at)"
            " VALUES ('system','email_failed','email',?,?,?)",
            (f"To {to_email}: {subject} ({exc})"[:2000], "system", utcnow_str()),
        )
        conn.commit()
    finally:
        conn.close()


# One-time links (verification, password reset, account setup) work like passwords.
# They are delivered to the recipient but never stored in the email log, which staff can read.
SECRET_LINK_RE = re.compile(r"/(verify-email|reset-password)/[A-Za-z0-9_\-]{16,}")


def redact_secret_links(value):
    return SECRET_LINK_RE.sub(lambda m: f"/{m.group(1)}/[hidden-one-time-link]", value)


def send_email(to_email, subject, body_markdown, template_key="", user_id=None, attachments=None,
               log_action=True):
    """Queue an email, record it (with one-time links hidden) in the email log and audit log, deliver it."""
    html = wrap_html(subject, body_markdown)
    legal = " ".join(x for x in (medicare_disclaimer(), NON_AFFILIATION_TEXT) if x)
    text = strip_text(body_markdown) + ("\n\n--\n" + legal if legal else "")
    if current_app.config.get("TESTING"):  # tests read real links from an in-memory outbox
        current_app.extensions.setdefault("outbox", []).append(
            {"to": to_email, "subject": subject, "text": text, "template": template_key})
    sender = g.get("user") if has_request_context() else None
    log_id = execute(
        "INSERT INTO email_log(to_email, subject, body_html, body_text, template_key, status, user_id, sent_by, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (to_email, subject, redact_secret_links(html), redact_secret_links(text), template_key, "queued", user_id,
         sender["id"] if sender else None, utcnow_str()),
    )
    if log_action:
        audit("email_sent", "email", f"To {to_email}: {subject}" + (f" [{template_key}]" if template_key else ""))
    config = {k: current_app.config[k] for k in (
        "DATABASE", "MAIL_MODE", "MAIL_FROM", "SMTP_HOST", "SMTP_PORT", "SMTP_USER",
        "SMTP_PASSWORD", "SMTP_STARTTLS", "SMTP_SSL")}
    args = (config, log_id, to_email, subject, html, text, attachments)
    if current_app.config["MAIL_ASYNC"] and not current_app.config.get("TESTING"):
        threading.Thread(target=_deliver, args=args, daemon=True).start()
    else:
        _deliver(*args)
    return log_id


def send_template(key, to_email, values, user_id=None, attachments=None):
    subject, body = render_template_email(key, values)
    return send_email(to_email, subject, body, template_key=key, user_id=user_id, attachments=attachments)


# ---------------------------------------------------------------------------
# Calendar invite attachment (.ics) — works with Outlook, Gmail, Apple Mail
# ---------------------------------------------------------------------------
def build_ics(appt, values, method="REQUEST"):
    from .core import parse_utc
    start = parse_utc(appt["start_at"]).strftime("%Y%m%dT%H%M%SZ")
    end = parse_utc(appt["end_at"]).strftime("%Y%m%dT%H%M%SZ")
    stamp = parse_utc(utcnow_str()).strftime("%Y%m%dT%H%M%SZ")

    def esc(v):
        return str(v).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    status = "CANCELLED" if method == "CANCEL" else "CONFIRMED"
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Health Insurance Broker Portal//EN", f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:appointment-{appt['id']}@health-broker-portal",
        f"DTSTAMP:{stamp}", f"DTSTART:{start}", f"DTEND:{end}",
        f"SUMMARY:{esc('Health insurance consultation - ' + values.get('agency_name', ''))}",
        f"DESCRIPTION:{esc(values.get('appointment_type', '') + ' with ' + values.get('broker_name', ''))}",
        f"LOCATION:{esc(values.get('location', ''))}",
        f"STATUS:{status}", "SEQUENCE:" + str(int(parse_utc(utcnow_str()).timestamp()) // 60),
        "END:VEVENT", "END:VCALENDAR",
    ]
    return ("\r\n".join(lines) + "\r\n").encode()


def recent_emails_for(user_id, limit=20):
    return query("SELECT * FROM email_log WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))


__all__ = ["send_email", "send_template", "appointment_values", "base_values", "render_template_email",
           "build_ics", "fmt_datetime"]
