"""Shared helpers: site settings, themes, time zones, audit log, notifications, text rendering."""
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import g, has_request_context, request
from markupsafe import Markup, escape

from .db import execute, query, utcnow_str

# ---------------------------------------------------------------------------
# Themes
# ---------------------------------------------------------------------------
THEMES = {
    "corporate_blue": {
        "name": "Corporate Blue",
        "primary": "#1f4e9c", "primary_dark": "#163a76", "accent": "#f0a531",
        "bg": "#f4f7fb", "surface": "#ffffff", "text": "#17213a", "muted": "#5b6882",
        "border": "#dfe5ef", "hero_from": "#163a76", "hero_to": "#2a6fd6",
        "radius": "10px",
        "font_body": "'Segoe UI', system-ui, -apple-system, Roboto, 'Helvetica Neue', Arial, sans-serif",
        "font_heading": "'Segoe UI', system-ui, -apple-system, Roboto, 'Helvetica Neue', Arial, sans-serif",
    },
    "modern_medical": {
        "name": "Modern Medical",
        "primary": "#0d8f8c", "primary_dark": "#0a6e6c", "accent": "#ff6f61",
        "bg": "#f2fafa", "surface": "#ffffff", "text": "#11302f", "muted": "#557371",
        "border": "#d5eceb", "hero_from": "#0a6e6c", "hero_to": "#22b5a8",
        "radius": "16px",
        "font_body": "'Avenir Next', 'Nunito', 'Segoe UI', system-ui, sans-serif",
        "font_heading": "'Avenir Next', 'Nunito', 'Segoe UI', system-ui, sans-serif",
    },
    "professional_green": {
        "name": "Professional Green",
        "primary": "#2c7a4b", "primary_dark": "#1f5a37", "accent": "#c99a2e",
        "bg": "#f5f9f6", "surface": "#ffffff", "text": "#17291e", "muted": "#5a6f61",
        "border": "#dce8e0", "hero_from": "#1f5a37", "hero_to": "#3f9b63",
        "radius": "8px",
        "font_body": "'Source Sans 3', 'Segoe UI', system-ui, sans-serif",
        "font_heading": "'Source Sans 3', 'Segoe UI', system-ui, sans-serif",
    },
    "premium_insurance": {
        "name": "Premium Insurance",
        "primary": "#1c2742", "primary_dark": "#111a2e", "accent": "#c6a15b",
        "bg": "#faf8f3", "surface": "#ffffff", "text": "#1a1f2c", "muted": "#666b78",
        "border": "#e8e2d4", "hero_from": "#111a2e", "hero_to": "#2e3d63",
        "radius": "4px",
        "font_body": "'Helvetica Neue', 'Segoe UI', system-ui, sans-serif",
        "font_heading": "Georgia, 'Times New Roman', serif",
    },
}

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _darken(hex_color, factor=0.78):
    r, gr, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % (int(r * factor), int(gr * factor), int(b * factor))


def theme_vars(settings):
    theme = dict(THEMES.get(settings.get("theme"), THEMES["corporate_blue"]))
    primary = settings.get("primary_color") or ""
    if HEX_RE.match(primary):
        theme["primary"] = primary
        theme["primary_dark"] = _darken(primary)
        theme["hero_from"] = _darken(primary)
        theme["hero_to"] = primary
    accent = settings.get("accent_color") or ""
    if HEX_RE.match(accent):
        theme["accent"] = accent
    return theme


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
def get_settings():
    if has_request_context() and "settings" in g:
        return g.settings
    data = {row["key"]: json.loads(row["value"]) for row in query("SELECT key, value FROM settings")}
    if has_request_context():
        g.settings = data
    return data


def get_setting(key, default=None):
    return get_settings().get(key, default)


def save_settings(values):
    for key, value in values.items():
        execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
    if has_request_context():
        g.pop("settings", None)


def get_page(slug):
    row = query("SELECT * FROM pages WHERE slug = ?", (slug,), one=True)
    if not row:
        return None
    return {"slug": row["slug"], "title": row["title"], "content": json.loads(row["content"]),
            "updated_at": row["updated_at"]}


# ---------------------------------------------------------------------------
# Time helpers. Database stores naive UTC strings 'YYYY-MM-DD HH:MM:SS'.
# ---------------------------------------------------------------------------
DB_FMT = "%Y-%m-%d %H:%M:%S"


def agency_tz():
    try:
        return ZoneInfo(get_setting("timezone", "America/New_York"))
    except Exception:
        return ZoneInfo("America/New_York")


def parse_utc(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.strptime(value[:19], DB_FMT).replace(tzinfo=timezone.utc)


def to_db(dt):
    return dt.astimezone(timezone.utc).strftime(DB_FMT)


def to_local(value):
    dt = parse_utc(value)
    return dt.astimezone(agency_tz()) if dt else None


def _hour12(dt):
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def fmt_date(value):
    dt = to_local(value)
    return f"{dt.strftime('%A, %B')} {dt.day}, {dt.year}" if dt else ""


def fmt_short_date(value):
    dt = to_local(value)
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}" if dt else ""


def fmt_time(value):
    dt = to_local(value)
    return f"{_hour12(dt)} {dt.tzname()}" if dt else ""


def fmt_datetime(value):
    dt = to_local(value)
    return f"{fmt_short_date(value)} {_hour12(dt)}" if dt else ""


def time_ago(value):
    dt = parse_utc(value)
    if not dt:
        return ""
    secs = int((datetime.now(timezone.utc) - dt).total_seconds())
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60} min ago"
    if secs < 86400:
        return f"{secs // 3600} h ago"
    if secs < 86400 * 7:
        return f"{secs // 86400} d ago"
    return fmt_short_date(value)


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------
APPT_TYPES = {"in_person": "In-person", "phone": "Phone call", "video": "Video meeting"}
APPT_STATUSES = {
    "pending": "Pending", "confirmed": "Confirmed", "rejected": "Declined",
    "cancelled": "Cancelled", "completed": "Completed",
}
DOC_CATEGORIES = {
    "government_id": "Government ID",
    "insurance": "Health insurance documents",
    "immigration": "Immigration documents",
    "income": "Income verification",
    "other": "Additional supporting documents",
}
PERMISSIONS = {
    "appointments": "Manage own & unassigned appointments",
    "all_appointments": "See & manage all brokers' appointments",
    "customers": "View customers & add notes",
    "documents": "View customer documents",
    "email": "Email customers",
    "users": "Manage customer accounts",
    "cms": "Edit website content",
    "audit": "View audit log",
}
DEFAULT_STAFF_PERMISSIONS = ["appointments", "customers", "documents", "email"]


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
def client_ip():
    if not has_request_context():
        return "system"
    return request.remote_addr or ""


def audit(action, category, details="", user=None):
    """Record an action. `user` defaults to the signed-in user."""
    if user is None and has_request_context():
        user = g.get("user") or g.get("actor")   # actor = guest using a private appointment link
    ua = request.headers.get("User-Agent", "")[:300] if has_request_context() else "scheduler"
    execute(
        "INSERT INTO audit_log(user_id, username, role, action, category, details, ip_address, user_agent, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (
            user["id"] if user else None,
            user["email"] if user else "system",
            user["role"] if user else "",
            action, category, details[:2000], client_ip(), ua, utcnow_str(),
        ),
    )


# ---------------------------------------------------------------------------
# In-app notifications
# ---------------------------------------------------------------------------
def notify(user_id, title, body="", link=""):
    execute(
        "INSERT INTO notifications(user_id, title, body, link, created_at) VALUES (?,?,?,?,?)",
        (user_id, title, body, link, utcnow_str()),
    )


def notify_staff(title, body="", link="", broker_id=None):
    """Notify staff who can act on it. For an assigned appointment (broker_id set) only the
    assigned broker, admins and staff who manage all appointments are told."""
    for row in query(
        "SELECT id, role, permissions FROM users WHERE role IN ('staff','admin') AND is_active = 1"
    ):
        perms = row["permissions"].split(",")
        if row["role"] == "admin" or "all_appointments" in perms:
            notify(row["id"], title, body, link)
        elif "appointments" in perms and (broker_id is None or row["id"] == broker_id):
            notify(row["id"], title, body, link)


# ---------------------------------------------------------------------------
# Safe "markdown-lite" used for CMS text and email bodies.
# Supports: ## headings, - lists, **bold**, *italic*, [text](url), paragraphs.
# All input is HTML-escaped first, so admins cannot inject scripts.
# ---------------------------------------------------------------------------
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITAL = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_SAFE_URL = re.compile(r"^(https?://|mailto:|tel:|/|#)", re.I)


def _inline(text, link_style=""):
    out = str(escape(text))

    def link(m):
        label, url = m.group(1), m.group(2)
        url_raw = url.replace("&amp;", "&")
        if not _SAFE_URL.match(url_raw):
            return label
        style = f' style="{link_style}"' if link_style else ""
        return f'<a href="{url}"{style}>{label}</a>'

    out = _LINK.sub(link, out)
    out = _BOLD.sub(r"<strong>\1</strong>", out)
    out = _ITAL.sub(r"<em>\1</em>", out)
    return out


def render_text(text, link_style=""):
    if not text:
        return Markup("")
    html, para, items = [], [], []

    def flush():
        if para:
            html.append("<p>" + "<br>".join(_inline(p, link_style) for p in para) + "</p>")
            para.clear()
        if items:
            html.append("<ul>" + "".join(f"<li>{_inline(i, link_style)}</li>" for i in items) + "</ul>")
            items.clear()

    for raw in str(text).replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            flush()
        elif line.startswith("### "):
            flush(); html.append(f"<h4>{_inline(line[4:], link_style)}</h4>")
        elif line.startswith("## ") or line.startswith("# "):
            flush(); html.append(f"<h3>{_inline(line.split(' ', 1)[1], link_style)}</h3>")
        elif re.match(r"^\s*[-*•] ", line):
            if para:
                html.append("<p>" + "<br>".join(_inline(p, link_style) for p in para) + "</p>"); para.clear()
            items.append(re.sub(r"^\s*[-*•] ", "", line))
        else:
            if items:
                html.append("<ul>" + "".join(f"<li>{_inline(i, link_style)}</li>" for i in items) + "</ul>"); items.clear()
            para.append(line)
    flush()
    return Markup("\n".join(html))


def strip_text(text):
    """Plain-text version of markdown-lite (for email text parts)."""
    text = _LINK.sub(lambda m: f"{m.group(1)}: {m.group(2)}", text or "")
    return text.replace("**", "").replace("## ", "").replace("# ", "")


def full_name(user):
    if not user:
        return ""
    name = f"{user['first_name']} {user['last_name']}".strip()
    return name or user["email"]


def days_from_now(days):
    return datetime.now(timezone.utc) + timedelta(days=days)
