"""Privacy controls: one inventory of everything the site stores or sends, a consent gate for anything
optional, Global Privacy Control, and the "Your Privacy Choices" opt-out.

Rules this module enforces (New York Attorney General guidance on privacy controls; CCPA/CPRA, Colorado,
Connecticut, New Jersey and Texas universal opt-out rules; CIPA and state wiretap laws):

* Nothing optional loads before an affirmative choice. Optional = analytics, marketing/advertising, support/chat.
* A Global Privacy Control signal (Sec-GPC: 1 header, navigator.globalPrivacyControl in the browser) is an
  opt-out of sale, sharing and targeted advertising. It is applied before anything loads, in the browser and on
  the server, and saved on the account of a signed-in person so it follows them to other browsers.
* "Reject all" is as easy as "Accept all". Opting out needs no account, no email and no verification.
* Third-party scripts are never loaded on sensitive pages (sign-in, account, portals, booking), so they can't see
  form fields, health or immigration information, or what people type.
* The Content-Security-Policy only lists a vendor's host when its category is allowed for this visitor, so a
  tracker added outside this gate is blocked by the browser.

To add a third-party script, add it to SCRIPTS (and its cookies/storage keys to INVENTORY), update the privacy
notice if the purpose is new, and load it only through static/js/privacy.js. tests/test_privacy.py checks that
templates contain no other external scripts.
"""
from datetime import date

from flask import g, request

CHOICE_COOKIE = "privacy_choices"
CHOICE_VERSION = "1"
CHOICE_MAX_AGE = 365 * 24 * 3600
POLICY_UPDATED = date(2026, 12, 18)

# Optional categories, in the order people see them. sale_share=True: treated as a sale, sharing or targeted
# advertising under state privacy laws, so Global Privacy Control and "Reject all" always switch it off.
CATEGORIES = {
    "necessary": {"label": "Strictly necessary", "optional": False, "sale_share": False,
                  "text": "Keep you signed in, protect forms from forgery, sign you out after inactivity and remember "
                          "settings you choose. The site can't work without these, so they can't be switched off. "
                          "They are never sold or shared."},
    "analytics": {"label": "Analytics", "optional": True, "sale_share": True,
                  "text": "Count visits and see which pages are used, so we can improve the site."},
    "marketing": {"label": "Marketing and advertising", "optional": True, "sale_share": True,
                  "text": "Measure ads and show you ads on other sites (targeted advertising)."},
    "support": {"label": "Support and chat", "optional": True, "sale_share": True,
                "text": "A live chat window from a chat company. You would see a notice before any chat starts."},
}
OPTIONAL = [k for k, v in CATEGORIES.items() if v["optional"]]

# Third-party scripts, pixels and SDKs. Empty today: the site loads no third-party code at all.
# Each entry: {"name", "vendor", "category", "src" (https URL), "hosts" (for CSP), "cookies", "storage"}.
SCRIPTS = []

# Everything the site stores in the browser or sends to another company, shown on the privacy notice.
INVENTORY = [
    {"name": "session", "kind": "Cookie (first-party, HttpOnly)", "category": "necessary",
     "purpose": "Keeps you signed in and protects forms from forgery (security token).",
     "lasts": "Until you sign out, after 8 hours, or sooner after inactivity",
     "gpc": "Not affected: needed for the site to work. Never sold or shared."},
    {"name": CHOICE_COOKIE, "kind": "Cookie (first-party)", "category": "necessary",
     "purpose": "Remembers the privacy choices you made on this browser.",
     "lasts": "12 months", "gpc": "Records that your opt-out was honored."},
    {"name": "portal-server-seen", "kind": "Local storage (first-party)", "category": "necessary",
     "purpose": "Signed-in pages only: shares your last activity time between open tabs so you are signed out "
                "after inactivity.",
     "lasts": "Until cleared", "gpc": "Not affected: security feature, never leaves your browser."},
    {"name": "portal-mode", "kind": "Local storage (first-party)", "category": "necessary",
     "purpose": "Signed-in pages only: remembers light or dark mode, only after you choose one.",
     "lasts": "Until cleared", "gpc": "Not affected: never leaves your browser."},
    {"name": "portal-side", "kind": "Local storage (first-party)", "category": "necessary",
     "purpose": "Signed-in pages only: remembers whether you collapsed the menu.",
     "lasts": "Until cleared", "gpc": "Not affected: never leaves your browser."},
    {"name": "Email delivery (the agency's mail provider)", "kind": "Server-side, from our server",
     "category": "necessary",
     "purpose": "Sends the emails you ask for or need: sign-up confirmation, password reset, appointment "
                "confirmations and reminders.",
     "lasts": "As kept by the mail provider", "gpc": "Not a sale or share; not used for advertising."},
    {"name": "Google Calendar / Microsoft 365 calendar", "kind": "Server-side API, from our server",
     "category": "necessary",
     "purpose": "Only when a broker connects their own work calendar: copies their appointments, including your "
                "name, contact details and appointment notes, into that broker's calendar.",
     "lasts": "As kept in the broker's calendar", "gpc": "Not a sale or share; not used for advertising."},
]

SENSITIVE_BLUEPRINTS = {"auth", "customer", "staff", "admin", "backups"}
SENSITIVE_ENDPOINTS = {"public.book", "public.manage", "public.link_expired"}


def gpc_signal():
    """True when this request carries a Global Privacy Control signal (Sec-GPC: 1)."""
    return request.headers.get("Sec-GPC", "").strip() == "1"


def _parse_cookie(raw):
    """'1.analytics-1.marketing-0' -> {'analytics': True, 'marketing': False}. Unknown or old values are ignored.
    Only cookie-safe characters, so browsers and proxies keep the value unchanged."""
    parts = (raw or "").split(".")
    if parts[0] != CHOICE_VERSION:
        return None
    out = {}
    for part in parts[1:]:
        key, _, val = part.partition("-")
        if key in OPTIONAL and val in ("0", "1"):
            out[key] = val == "1"
    return out


def cookie_value(allowed):
    return ".".join([CHOICE_VERSION] + [f"{k}-{'1' if allowed.get(k) else '0'}" for k in OPTIONAL])


def sensitive_page():
    return request.blueprint in SENSITIVE_BLUEPRINTS or request.endpoint in SENSITIVE_ENDPOINTS


def state():
    """This visitor's privacy state for the current request (cached on g)."""
    if "privacy" in g:
        return g.privacy
    choices = _parse_cookie(request.cookies.get(CHOICE_COOKIE, ""))
    gpc = gpc_signal()
    user = g.get("user")
    account_opt_out = bool(user and _row_get(user, "privacy_opt_out"))
    allowed = {k: bool(choices and choices.get(k)) for k in OPTIONAL}   # default: everything optional is off
    for k in OPTIONAL:
        if CATEGORIES[k]["sale_share"] and (gpc or account_opt_out):
            allowed[k] = False
    g.privacy = {
        "gpc": gpc,
        "account_opt_out": account_opt_out,
        "chosen": choices is not None,
        "allowed": allowed,
        "sensitive": sensitive_page(),
        "scripts_present": bool(SCRIPTS),
    }
    return g.privacy


def _row_get(row, key):
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def allowed(category):
    """May anything in this category run for this visitor, in the browser or as a server-side event?"""
    if category == "necessary":
        return True
    st = state()
    return bool(st["allowed"].get(category)) and not st["sensitive"]


def server_event_allowed(category):
    """Gate for server-side calls to other companies (conversion APIs, analytics pings and the like).
    Call this before sending anything that isn't strictly necessary. Honors Sec-GPC and account opt-outs."""
    return allowed(category)


def scripts_for_page():
    """Scripts the browser may load on this page: only allowed categories, never on sensitive pages."""
    st = state()
    if st["sensitive"]:
        return []
    return [s for s in SCRIPTS if st["allowed"].get(s["category"])]


def csp_hosts(kind="script"):
    """Hosts to add to the Content-Security-Policy for this response (allowed scripts only)."""
    hosts = []
    for s in scripts_for_page():
        hosts.extend(s.get("hosts", []))
    return sorted(set(hosts))


def show_banner():
    """Ask only when there is something optional to ask about, no choice yet and no opt-out signal."""
    st = state()
    return st["scripts_present"] and not st["chosen"] and not st["gpc"] and not st["account_opt_out"]


def storage_to_clear():
    """Cookies and storage keys of categories this visitor has not allowed, for privacy.js to remove."""
    st = state()
    cookies, keys = [], []
    for s in SCRIPTS:
        if not st["allowed"].get(s["category"]) or st["sensitive"]:
            cookies.extend(s.get("cookies", []))
            keys.extend(s.get("storage", []))
    return sorted(set(cookies)), sorted(set(keys))


def clear_account_opt_out(user_id):
    """The person explicitly allowed an optional category again on the choices page (never while GPC is on)."""
    from .core import audit
    from .db import execute
    execute("UPDATE users SET privacy_opt_out = 0 WHERE id = ?", (user_id,))
    audit("privacy_opt_in", "user", f"user_id={user_id}")


def record_account_opt_out(user_id, source):
    """Save an opt-out of sale/sharing/targeted advertising on the account (from GPC or the choices page)."""
    from .core import audit
    from .db import execute, utcnow_str
    execute("UPDATE users SET privacy_opt_out = 1, privacy_opt_out_at = ?, privacy_opt_out_source = ? WHERE id = ?",
            (utcnow_str(), source, user_id))
    audit("privacy_opt_out", "user", f"user_id={user_id} source={source}")


def apply_gpc_to_account():
    """Called on every request: a signed-in person sending GPC is opted out on their account too."""
    user = g.get("user")
    if user and gpc_signal() and not _row_get(user, "privacy_opt_out"):
        record_account_opt_out(user["id"], "gpc")
        g.pop("privacy", None)
