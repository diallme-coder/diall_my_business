"""Marketing text checks and the compliance review log.

Every piece of text the public sees and an admin can change (website pages, emails, branding,
the plan list) is an "item". When an item changes it needs a new review by the agency's compliance
contact or attorney; admins record that review under Admin -> Marketing review.

The checker flags wording that is risky under the Medicare marketing rules and the NY State of Health
broker agreement: unprovable superlatives, "every plan / every carrier", gifts or incentives to
enroll, and use of the Medicare, CMS or NY State of Health names that suggests a connection.
It is a safety net, not a legal review.
"""
import json
import re

from flask import url_for

from .db import execute, query, utcnow_str

RULES = [
    (r"\bbest\b", "high", "“Best”: don't use unless you can prove it."),
    (r"#\s?1\b|\bnumber[- ]one\b|\bno\.\s?1\b", "high", "“#1 / number one”: don't use unless you can prove it."),
    (r"\btop[- ]?(rated|ranked)\b|\btop (carriers?|plans?|insurers?|insurance)\b|\bleading\b|\bhighest[- ]rated\b",
     "high", "Ranking claim: don't use unless you can prove it."),
    (r"\b(every|all)\s+(the\s+)?(major\s+)?(plans?|carriers?|insurance companies|insurers|companies)\b",
     "high", "Says or suggests you offer every plan or every insurance company."),
    (r"\bguarantee", "high", "“Guarantee”: don't promise coverage, approval or prices."),
    (r"\b(lowest|cheapest)\b", "high", "Price superlative: don't use unless you can prove it."),
    (r"\bgifts?\b|\bgift cards?\b|\bprizes?\b|\brewards?\b|\braffles?\b|\bgiveaways?\b|\bbonus(es)?\b|\bcash back\b"
     r"|\bsweepstakes\b|\bfree (meals?|lunch|dinner|food|transportation|rides?)\b",
     "high", "Gifts or incentives to enroll are not allowed."),
    (r"\bCMS\b|\bcenters for medicare\b", "high", "Uses the CMS name: don't suggest you are connected with CMS."),
    (r"\bmedicare[- ](approved|endorsed|certified|partner)\b|\b(approved|endorsed) by medicare\b|\bofficial medicare\b",
     "high", "Suggests Medicare approves or endorses you."),
    (r"\bofficial\b|\bendorsed\b|\bgovernment[- ](approved|partner)\b", "check",
     "“Official / endorsed”: make sure it doesn't suggest a government connection."),
    (r"\bny ?state of health\b|\bnysoh\b", "check",
     "Uses the NY State of Health name: factual referral only; any branding needs advance approval."),
    (r"\$0\b|\bno[- ]cost (plan|coverage|insurance)\b|\bfree (plans?|coverage|insurance)\b", "check",
     "Price claim: make sure it's true for the plan and the conditions are stated."),
]
# Required or protective wording that would otherwise trip a rule
ALLOWED_PHRASES = [
    "we do not offer every plan available in your area",
    "best regards", "best wishes", "all the best",
    "get information on all of your options",
    "information on all of your options",
    "connected with or endorsed by",
    "we are not connected with ny state of health",
]
COMPILED = [(re.compile(rx, re.I), level, msg) for rx, level, msg in RULES]


def check_text(text):
    """Return a list of {level, message, match} for risky wording, one per rule."""
    t = " ".join((text or "").split())
    low = t.lower()
    for phrase in ALLOWED_PHRASES:
        low = low.replace(phrase, " " * len(phrase))
    issues = []
    for rx, level, msg in COMPILED:
        m = rx.search(low)
        if m:
            issues.append({"level": level, "message": msg, "match": t[m.start():m.end()]})
    return issues


def _flatten(value):
    if isinstance(value, str):
        return [] if value.startswith(("/media/", "http://", "https://")) else [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _flatten(v)]
    if isinstance(value, list):
        return [s for v in value for s in _flatten(v)]
    return []


def items():
    """Every reviewable piece of public marketing text, with its current wording."""
    from .core import carrier_disclosure, get_settings, offered_plans
    out = []
    for p in query("SELECT slug, title, content FROM pages ORDER BY slug"):
        try:
            content = json.loads(p["content"])
        except ValueError:
            content = {}
        out.append({"key": f"page:{p['slug']}", "label": f"Website page: {p['title']}", "kind": "Website",
                    "text": "\n".join([p["title"]] + _flatten(content)),
                    "edit": url_for("admin.page_edit", slug=p["slug"])})
    for t in query("SELECT key, name, subject, body FROM email_templates ORDER BY key"):
        out.append({"key": f"email:{t['key']}", "label": f"Email: {t['name']}", "kind": "Email",
                    "text": f"{t['subject']}\n{t['body']}", "edit": url_for("admin.email_template_edit", key=t["key"])})
    s = get_settings()
    out.append({"key": "branding", "label": "Company name, tagline, footer and license line", "kind": "Branding",
                "text": "\n".join(str(s.get(k, "")) for k in ("agency_name", "tagline", "footer_text", "license_text")),
                "edit": url_for("admin.branding")})
    out.append({"key": "plans", "label": "Plan list and carrier disclosure", "kind": "Plans",
                "text": "\n".join([carrier_disclosure(s)] + [f"{p['name']}: {p['who']}" for p in offered_plans(s)]),
                "edit": url_for("admin.carrier")})
    return out


def statuses():
    rows = {r["item"]: r for r in query("SELECT * FROM marketing_reviews")}
    result = []
    for it in items():
        r = rows.get(it["key"])
        if not r or not r["reviewed_at"]:
            state = "never"
        elif r["needs_review"]:
            state = "changed"
        else:
            state = "reviewed"
        result.append(dict(it, state=state, row=r, issues=check_text(it["text"])))
    return result


def pending_count():
    return sum(1 for s in statuses() if s["state"] != "reviewed")


def record_change(item, user_email):
    """Text changed: it needs a new review."""
    now = utcnow_str()
    execute("INSERT INTO marketing_reviews(item, needs_review, changed_at, changed_by) VALUES (?,1,?,?)"
            " ON CONFLICT(item) DO UPDATE SET needs_review=1, changed_at=excluded.changed_at, changed_by=excluded.changed_by",
            (item, now, user_email or ""))


def record_review(item, reviewer, note, admin_email):
    now = utcnow_str()
    execute("INSERT INTO marketing_reviews(item, needs_review, reviewed_at, reviewer, reviewed_by, note) VALUES (?,0,?,?,?,?)"
            " ON CONFLICT(item) DO UPDATE SET needs_review=0, reviewed_at=excluded.reviewed_at, reviewer=excluded.reviewer,"
            " reviewed_by=excluded.reviewed_by, note=excluded.note",
            (item, now, reviewer, admin_email or "", note))


def flash_issues(text, flash):
    """After a save: tell the editor about risky wording and that a review is needed."""
    issues = check_text(text)
    high = [i for i in issues if i["level"] == "high"]
    if high:
        flash("Check this wording before it goes live: " + " ".join(f"“{i['match']}”: {i['message']}" for i in high),
              "warning")
    flash("This marketing text now needs review by your compliance contact or attorney (Admin → Marketing review).",
          "info")
