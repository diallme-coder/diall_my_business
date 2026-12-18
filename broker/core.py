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

# ---------------------------------------------------------------------------
# Dashboard (portal) colour schemes, from "Best Admin Dashboard Color Schemes"
# (adminlte.io). Light and dark values per scheme; status colours stay semantic.
# ---------------------------------------------------------------------------
_DARK_BASE = {"page": "#121212", "card": "#1e1e1e", "raised": "#2d2d2d", "text": "#e1e1e1", "muted": "#8b949e",
              "border": "#30363d", "sidebar": "#0d1117", "side_text": "#c9d1d9", "side_muted": "#8b949e"}
PORTAL_SCHEMES = {
    "adminlte": {
        "name": "AdminLTE", "note": "Dark sidebar, light content",
        "light": {"sidebar": "#343a40", "side_text": "#d7dce1", "side_muted": "#9aa3ab", "page": "#f8f9fa",
                  "card": "#ffffff", "border": "#dee2e6", "text": "#212529", "muted": "#6c757d",
                  "primary": "#0d6efd", "success": "#198754", "warning": "#ffc107", "danger": "#dc3545",
                  "info": "#0dcaf0"},
        "dark": {"page": "#212529", "card": "#343a40", "raised": "#3d444b", "text": "#dee2e6", "border": "#495057",
                 "sidebar": "#1b1f23", "primary": "#6ea8fe"},
    },
    "coreui": {
        "name": "CoreUI", "note": "Deep navy sidebar, indigo accent",
        "light": {"sidebar": "#212631", "side_text": "#d5d9e2", "side_muted": "#8a93a2", "page": "#f3f4f7",
                  "card": "#ffffff", "border": "#dbdfe6", "text": "#212631", "muted": "#6b7385",
                  "primary": "#5856d6", "success": "#1b9e3e", "warning": "#f9b115", "danger": "#e55353",
                  "info": "#3399ff"},
        "dark": {"page": "#212631", "card": "#2a303d", "raised": "#323a49", "border": "#323a49",
                 "sidebar": "#1a1f29", "primary": "#8f8de6"},
    },
    "tabler": {
        "name": "Tabler", "note": "Clean white sidebar with hairline border",
        "light": {"sidebar": "#ffffff", "side_text": "#1f2937", "side_muted": "#6b7280", "side_border": "#e5e7eb",
                  "page": "#f9fafb", "card": "#ffffff", "border": "#e5e7eb", "text": "#1f2937", "muted": "#6b7280",
                  "primary": "#066fd1", "success": "#2fb344", "warning": "#f59f00", "danger": "#d63939",
                  "info": "#4299e1"},
        "dark": {"page": "#111827", "card": "#1f2937", "raised": "#273244", "border": "#374151",
                 "sidebar": "#111827", "side_border": "#1f2937", "primary": "#4299e1"},
    },
    "adminator": {
        "name": "Adminator", "note": "White sidebar, bright blue, soft tints",
        "light": {"sidebar": "#ffffff", "side_text": "#1e293b", "side_muted": "#64748b", "side_border": "#e4e8ef",
                  "page": "#f0f4f8", "card": "#ffffff", "border": "#e4e8ef", "text": "#1e293b", "muted": "#64748b",
                  "primary": "#2563eb", "success": "#10b981", "warning": "#f59e0b", "danger": "#ef4444",
                  "info": "#0ea5e9"},
        "dark": {"page": "#0b1120", "card": "#141b2d", "raised": "#1c2538", "border": "#24304a",
                 "sidebar": "#0b1120", "side_border": "#141b2d", "primary": "#60a5fa"},
    },
    "antpro": {
        "name": "Ant Design Pro", "note": "Midnight-blue sider, vivid blue",
        "light": {"sidebar": "#001529", "side_text": "#d9e1ea", "side_muted": "#8496ab", "page": "#f5f5f5",
                  "card": "#ffffff", "border": "#d9d9d9", "text": "#1f1f1f", "muted": "#6b6b6b",
                  "primary": "#1677ff", "success": "#52c41a", "warning": "#faad14", "danger": "#ff4d4f",
                  "info": "#1677ff"},
        "dark": {"page": "#141414", "card": "#1f1f1f", "raised": "#2a2a2a", "border": "#303030",
                 "sidebar": "#000c17", "primary": "#4096ff"},
    },
    "gentelella": {
        "name": "Gentelella", "note": "Slate sidebar, teal accent",
        "light": {"sidebar": "#1a2332", "side_text": "#d3dbe4", "side_muted": "#7b8fa3", "page": "#f5f7fb",
                  "card": "#ffffff", "border": "#e6e7eb", "text": "#1f2a37", "muted": "#66788a",
                  "primary": "#1abb9c", "success": "#2fb344", "warning": "#f59f00", "danger": "#d63939",
                  "info": "#4299e1"},
        "dark": {"page": "#0f1623", "card": "#1a2332", "raised": "#222d40", "border": "#2a364a",
                 "sidebar": "#0b111b", "primary": "#2fd3b3"},
    },
    "haze": {
        "name": "Haze", "note": "Charcoal sidebar, emerald accent",
        "light": {"sidebar": "#1c252e", "side_text": "#dfe3e8", "side_muted": "#919eab", "page": "#f9fafb",
                  "card": "#ffffff", "border": "#e5e8eb", "text": "#1c252e", "muted": "#637381",
                  "primary": "#00986a", "success": "#22a06b", "warning": "#f59f00", "danger": "#d63939",
                  "info": "#0ea5e9"},
        "dark": {"page": "#141a21", "card": "#1c252e", "raised": "#252f3a", "border": "#2e3a46",
                 "sidebar": "#10161c", "primary": "#00ae7f"},
    },
}
DEFAULT_PORTAL_SCHEME = "adminlte"


def _lighten(hex_color, amount=0.08):
    r, gr, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * amount) for c in (r, gr, b))


def _luminance(hex_color):
    def chan(v):
        v = v / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g_, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * chan(r) + 0.7152 * chan(g_) + 0.0722 * chan(b)


def contrast(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def readable_solid(color, text="#ffffff", target=4.5):
    """Darken (light mode) a colour until `text` on it reaches WCAG AA (4.5:1). Keeps the hue."""
    c = color
    for _ in range(40):
        if contrast(c, text) >= target:
            return c
        c = _darken(c, 0.94)
    return c


def _mix(a, b, t):
    """Blend colour `a` into `b`: t=0 gives b, t=1 gives a (like CSS color-mix with a at t*100%)."""
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x * t + y * (1 - t)) for x, y in zip(ca, cb))


def readable_text(color, backgrounds, target=4.5):
    """WCAG 2.2 AA guard: darken (light backgrounds) or lighten (dark backgrounds) `color`, keeping its hue,
    until it reaches `target` contrast on every background. 4.5 = body text, 3.0 = borders, icons, focus rings."""
    if not HEX_RE.match(color or ""):
        color = "#6b7280"
    dark = sum(_luminance(b) for b in backgrounds) / len(backgrounds) < 0.18
    c = color
    for _ in range(80):
        if min(contrast(c, b) for b in backgrounds) >= target:
            return c
        c = _lighten(c, 0.06) if dark else _darken(c, 0.95)
    return "#ffffff" if dark else "#000000"


def portal_palette(settings, mode="light"):
    """Resolved colour tokens for the staff/customer portal in light or dark mode."""
    key = settings.get("portal_scheme") or DEFAULT_PORTAL_SCHEME
    if key == "brand":   # follow the public website theme
        t = theme_vars(settings)
        light = {"sidebar": "#121a2e", "side_text": "#cfd6e4", "side_muted": "#7d89a3", "page": t["bg"],
                 "card": t["surface"], "border": t["border"], "text": t["text"], "muted": t["muted"],
                 "primary": t["primary"], "success": "#198754", "warning": "#ffc107", "danger": "#dc3545",
                 "info": "#0dcaf0"}
        scheme = {"light": light, "dark": {"primary": t["accent"] if HEX_RE.match(t["accent"]) else "#6ea8fe"}}
    else:
        scheme = PORTAL_SCHEMES.get(key, PORTAL_SCHEMES[DEFAULT_PORTAL_SCHEME])
    p = dict(scheme["light"])
    p.setdefault("side_border", p["sidebar"])
    p["raised"] = p.get("raised", "#f1f3f5")
    if mode == "dark":
        p.update(_DARK_BASE)
        p.update(scheme.get("dark", {}))
        p.setdefault("side_border", p["sidebar"])
        p["side_text"], p["side_muted"] = _DARK_BASE["side_text"], _DARK_BASE["side_muted"]
        # Dark mode: buttons keep white text only when it stays readable, otherwise dark text.
        p["on_primary"] = "#ffffff" if contrast(p["primary"], "#ffffff") >= 4.5 else "#0b1220"
        p["primary_solid"] = p["primary"]
        for _ in range(20):   # keep secondary text readable (WCAG AA 4.5:1) on dark cards
            if contrast(p["muted"], p["card"]) >= 4.5:
                break
            p["muted"] = _lighten(p["muted"])
    else:
        p["primary_solid"] = readable_solid(p["primary"])
        p["on_primary"] = "#ffffff"
    p["light_sidebar"] = _luminance(p["sidebar"]) > 0.5
    # WCAG 2.2 AA for every scheme, light and dark: 4.6 leaves room for rounding in CSS colour mixing.
    surfaces = [p["page"], p["card"], p["raised"]]
    p["muted"] = readable_text(p["muted"], surfaces, 4.6)
    p["text"] = readable_text(p["text"], surfaces, 7.0)
    p["side_text"] = readable_text(p["side_text"], [p["sidebar"]], 4.6)
    p["side_muted"] = readable_text(p["side_muted"], [p["sidebar"]], 4.6)
    p["primary_ink"] = readable_text(p["primary_solid"], surfaces + [_mix(p["primary_solid"], p["card"], 0.22)], 4.6)
    # The main colour is used for links and text too, so it must pass on every surface (light and dark mode).
    p["primary_solid"] = p["primary_ink"]
    p["on_primary"] = "#ffffff" if contrast(p["primary_solid"], "#ffffff") >= 4.5 else "#0b1220"
    for k in ("success", "warning", "danger", "info"):   # status text on cards and on its own tinted badge
        p[k + "_ink"] = readable_text(p[k], surfaces + [_mix(p[k], p["card"], 0.24)], 4.6)
    p["side_active_text"] = "#ffffff" if contrast(p["primary_solid"], "#ffffff") >= 4.5 else "#0b1220"
    p["input_border"] = readable_text(p["border"], [p["card"], p["page"]], 3.0)
    p["focus_ring"] = readable_text(p["primary_solid"], surfaces, 3.0)
    p["side_focus"] = readable_text(p["side_text"], [p["sidebar"]], 3.0)
    return p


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
    # WCAG 2.2 AA, including colours an admin picks: white button text on the primary colour, text and links
    # on the page background, 3:1 for input borders and focus rings.
    surfaces = [theme["bg"], theme["surface"]]
    theme["primary"] = readable_text(readable_solid(theme["primary"]), surfaces, 4.6)
    theme["hero_to"] = readable_solid(theme["hero_to"])
    theme["hero_from"] = readable_solid(theme["hero_from"])
    theme["primary_dark"] = _darken(theme["primary"], 0.85) if contrast(theme["primary_dark"], "#ffffff") < 4.5 else theme["primary_dark"]
    theme["muted"] = readable_text(theme["muted"], surfaces, 4.6)
    theme["text"] = readable_text(theme["text"], surfaces, 7.0)
    theme["on_accent"] = "#1b1b1b" if contrast(theme["accent"], "#1b1b1b") >= 4.5 else "#ffffff"
    theme["input_border"] = readable_text(theme["border"], surfaces, 3.0)
    theme["focus_ring"] = readable_text(theme["primary"], surfaces, 3.0)
    theme["primary_ink"] = readable_text(theme["primary"], surfaces + [_mix(theme["primary"], theme["surface"], 0.22)], 4.6)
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
    "residency": "Proof of New York address",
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

# Customer enrollment lifecycle
ENROLLMENT_STATUSES = {"not_enrolled": "Not Enrolled", "processing": "Processing", "enrolled": "Enrolled"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def valid_enrollment_date(value):
    """True for a real calendar date written YYYY-MM-DD."""
    if not value or not DATE_RE.match(value):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def fmt_plain_date(value):
    """'2026-12-04' -> 'Dec 4, 2026' (a calendar date, no time zone conversion)."""
    if not value or not valid_enrollment_date(value[:10]):
        return ""
    d = datetime.strptime(value[:10], "%Y-%m-%d")
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def set_enrollment(customer, status, enrolled_at="", plan=None):
    """Change a customer's enrollment stage. Rules:
    - enrolled: keep the existing date, or use the date given, or today (agency time zone)
    - processing / not_enrolled: clear the date (the old date stays in the audit log)
    - plan: the plan they enrolled in (or are applying for); cleared when Not Enrolled.
      None keeps the current plan.
    Returns (changed, message). Raises ValueError for bad input."""
    if status not in ENROLLMENT_STATUSES:
        raise ValueError("Choose Not Enrolled, Processing or Enrolled.")
    old_plan = customer["enrolled_plan"] if "enrolled_plan" in customer.keys() else ""
    new_plan = old_plan if plan is None else (plan or "").strip()
    if new_plan and new_plan not in PLAN_CATALOG:
        raise ValueError("Choose a plan from the list.")
    if status == "not_enrolled":
        new_plan = ""
    enrolled_at = (enrolled_at or "").strip()
    old_status, old_date = customer["enrollment_status"], customer["enrolled_at"]
    if status == "enrolled":
        if enrolled_at:
            if not valid_enrollment_date(enrolled_at):
                raise ValueError("Enter the enrollment date as a valid date.")
            today = datetime.now(timezone.utc).astimezone(agency_tz()).date()
            picked = datetime.strptime(enrolled_at, "%Y-%m-%d").date()
            if picked.year < 1990 or picked > today + timedelta(days=366):
                raise ValueError("The enrollment date must be between 1990 and one year from today.")
            new_date = enrolled_at
        else:
            new_date = old_date or datetime.now(timezone.utc).astimezone(agency_tz()).date().isoformat()
    else:
        new_date = None
    if status == old_status and new_date == old_date and new_plan == old_plan:
        return False, "No changes."
    execute("UPDATE users SET enrollment_status=?, enrolled_at=?, enrolled_plan=? WHERE id=? AND role='customer'",
            (status, new_date, new_plan, customer["id"]))
    parts = [f"{ENROLLMENT_STATUSES.get(old_status, old_status)} → {ENROLLMENT_STATUSES[status]}"
             if status != old_status else f"still {ENROLLMENT_STATUSES[status]}"]
    if new_date != old_date:
        parts.append(f"enrolled date {fmt_plain_date(old_date) or 'none'} → {fmt_plain_date(new_date) or 'cleared'}")
    if new_plan != old_plan:
        parts.append(f"plan {plan_name(old_plan) or 'none'} → {plan_name(new_plan) or 'cleared'}")
    audit("enrollment_status_changed", "customer",
          f"{full_name(customer)} (customer #{customer['id']}): " + "; ".join(parts))
    return True, "Enrollment updated: " + "; ".join(parts) + "."


def csv_safe(value):
    """Stop spreadsheet apps from running user-typed text as a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


# Medicare Scope of Appointment: product types a beneficiary agrees to discuss (CMS marketing rules).
SOA_PRODUCTS = {
    "ma": "Medicare Advantage plans (Part C), including plans with drug coverage",
    "pdp": "Stand-alone Medicare prescription drug plans (Part D)",
    "medigap": "Medicare Supplement (Medigap) insurance",
    "dvh": "Dental, vision or hearing products",
    "hip": "Hospital indemnity products",
}
MEDICARE_HELP_TOPIC = "Medicare: help choosing a plan"
MEDICARE_TOPICS = {"Medicare", MEDICARE_HELP_TOPIC}

# ---------------------------------------------------------------------------
# The insurance company (carrier) the agency works with, and its plans.
# The agency is appointed with one carrier: MetroPlusHealth (metroplus.org).
# Admins switch plans on or off under Carrier & plans; names follow metroplus.org.
# ---------------------------------------------------------------------------
PLAN_GROUPS = {
    "individual": "Individual & family plans (through the state marketplace)",
    "medicare": "Medicare & dual-eligible plans",
    "special": "Special needs & long-term care",
    "employer": "NYC employees & employer groups",
}
PLAN_CATALOG = {
    "essential": {"name": "Essential Plan", "group": "individual",
                  "who": "New Yorkers 19–64 who meet the income limits and can't get Medicaid or affordable job-based coverage."},
    "marketplace": {"name": "Marketplace plans", "group": "individual",
                    "who": "Individuals and families buying their own coverage, with financial help if they qualify."},
    "chp": {"name": "Child Health Plus", "group": "individual",
            "who": "Children and teens under 19 who qualify, whatever the family's income."},
    "medicaid": {"name": "Medicaid Managed Care", "group": "individual",
                 "who": "New Yorkers who qualify for Medicaid."},
    "mp_advantage": {"name": "MetroPlus Advantage Plan (HMO D-SNP)", "group": "medicare", "medicare": True,
                     "who": "People who have both Medicare and Medicaid."},
    "mp_platinum": {"name": "MetroPlus Platinum Plan (HMO)", "group": "medicare", "medicare": True,
                    "who": "People with Medicare who want a Medicare Advantage plan."},
    "mp_ultracare": {"name": "MetroPlus UltraCare (HMO D-SNP)", "group": "medicare", "medicare": True,
                     "who": "People who have both Medicare and Medicaid."},
    "harp": {"name": "Enhanced (HARP) Plan", "group": "special",
             "who": "Adults with Medicaid who need behavioral health or substance use services."},
    "pic": {"name": "Partnership in Care (PIC) HIV SNP", "group": "special",
            "who": "People with Medicaid who are living with HIV, and others who qualify."},
    "mltc": {"name": "Managed Long-Term Care", "group": "special",
             "who": "People with Medicaid who need long-term care services at home."},
    "nyc_gold": {"name": "MetroPlusHealth Gold Plan", "group": "employer", "who": "New York City employees."},
    "goldcare": {"name": "GoldCare Plan", "group": "employer", "who": "Large employer groups in New York City."},
}
NYSOH_CONTACT = "NY State of Health at nystateofhealth.ny.gov or 1-855-355-5777"


def offered_plans(settings=None):
    """Enabled plans, in catalogue order: list of dicts with key, name, group, who, medicare."""
    s = settings or get_settings()
    keys = set(s.get("offered_plans") or [])
    return [dict(v, key=k, medicare=bool(v.get("medicare"))) for k, v in PLAN_CATALOG.items() if k in keys]


def plan_name(key):
    return PLAN_CATALOG.get(key, {}).get("name", "")


def medicare_plan_names(settings=None):
    return {p["name"] for p in offered_plans(settings) if p["medicare"]}


def is_medicare_topic(topic, settings=None):
    return topic in MEDICARE_TOPICS or topic in medicare_plan_names(settings)


def booking_topics(settings=None):
    """Topics for the booking form: the enabled plans, then general help."""
    plans = offered_plans(settings)
    topics = ["Not sure which plan fits me"] + [p["name"] for p in plans if not p["medicare"]]
    medicare = [p["name"] for p in plans if p["medicare"]]
    if medicare:
        topics += [MEDICARE_HELP_TOPIC] + medicare
    return topics + ["Renewal or plan change", "Question about my current plan", "Other"]


def plan_key_for_topic(topic):
    return next((k for k, v in PLAN_CATALOG.items() if v["name"] == topic), "")


def carrier_disclosure(settings=None):
    """Single-carrier disclosure shown wherever plans are presented."""
    s = settings or get_settings()
    carrier = s.get("carrier_name") or "the insurance company"
    has_nysoh = any(p["group"] == "individual" for p in offered_plans(s))
    text = (f"{s.get('agency_name', 'We')} is an independent insurance agency appointed to offer {carrier} plans. "
            f"We are not {carrier}, and {carrier} does not run this website. We only offer {carrier} plans; "
            f"other insurance companies may offer plans that fit you better.")
    if has_nysoh:
        text += (f" To compare plans from other insurance companies, contact {NYSOH_CONTACT}, the New York State "
                 "health plan marketplace. We are not connected with NY State of Health.")
    return text
CONSENT_VERSION = "2026-12"
CONTACT_CONSENT_TEXT = ("By requesting this appointment, you agree that we may contact you by phone, text or email "
                        "about this request. We will not contact you about other products unless you ask. "
                        "Our help is free; we never charge an enrollment fee.")
NON_AFFILIATION_TEXT = ("We are an independent, licensed insurance agency. We are not connected with or endorsed by the "
                        "U.S. government, the federal Medicare program, or any state health insurance marketplace.")


def medicare_disclaimer(settings=None):
    """Third-party marketing organization (TPMO) disclaimer, 42 CFR 422.2267(e)(41).
    Uses the agency's numbers of organizations and plans from Booking & settings."""
    s = settings or get_settings()
    if not s.get("medicare_disclaimer_enabled", True):
        return ""
    orgs, plans = str(s.get("tpmo_org_count") or "").strip(), str(s.get("tpmo_plan_count") or "").strip()
    medicare_plans = [p for p in offered_plans(s) if p["medicare"]]
    if not (orgs and plans) and medicare_plans:      # one carrier: count its Medicare plans we offer
        orgs, plans = "1", str(len(medicare_plans))
    count = (f" Currently we represent {orgs} organization{'s' if orgs != '1' else ''} which offer{'' if orgs != '1' else 's'} {plans} "
             f"product{'s' if plans != '1' else ''} in your area.") if orgs and plans else ""
    contact = "Medicare.gov, 1-800-MEDICARE, or your local State Health Insurance Program (SHIP)"
    if s.get("tpmo_sells_all"):
        return f"{count.strip()} You can always contact {contact} for help with plan choices.".strip()
    return f"We do not offer every plan available in your area.{count} Please contact {contact} to get information on all of your options."


def compliance_warnings(settings=None):
    """Settings an admin must complete before marketing (shown on the dashboard)."""
    s = settings or get_settings()
    warnings = []
    auto_counts = any(p["medicare"] for p in offered_plans(s))
    if s.get("medicare_disclaimer_enabled", True) and not auto_counts and not (s.get("tpmo_org_count") and s.get("tpmo_plan_count")):
        warnings.append("Enter how many insurance organizations and plans you represent (Booking & settings → "
                        "Medicare disclaimer). Medicare rules require these numbers in your website disclaimer.")
    try:
        from .marketing import pending_count
        pending = pending_count()
    except Exception:   # never let the checker break the dashboard
        pending = 0
    if pending:
        warnings.append(f"{pending} piece{'s' if pending != 1 else ''} of marketing text {'have' if pending != 1 else 'has'} "
                        "not been reviewed by your compliance contact or attorney since the last change "
                        "(Marketing review).")
    if "0000000" in (s.get("license_text") or "") or not (s.get("license_text") or "").strip():
        warnings.append("Replace the sample license line with your real agency license and NPN numbers "
                        "(Company & branding → License / NPN line).")
    return warnings


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
def client_ip():
    if not has_request_context():
        return "system"
    return request.remote_addr or ""


def form_error(field, message):
    """Show a form problem twice: in the alert at the top (flash) and next to its field, where the template
    ties it to the input with aria-invalid and aria-describedby (macros fattr / ferr)."""
    from flask import flash
    flash(message, "error")
    if has_request_context():
        g.setdefault("field_errors", {})[field] = message


def field_errors():
    return g.get("field_errors", {}) if has_request_context() else {}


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
            flush(); html.append(f"<h3>{_inline(line[4:], link_style)}</h3>")
        elif line.startswith("## ") or line.startswith("# "):
            flush(); html.append(f"<h2>{_inline(line.split(' ', 1)[1], link_style)}</h2>")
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
