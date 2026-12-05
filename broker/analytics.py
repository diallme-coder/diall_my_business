"""Dashboard analytics: KPI cards with trends, chart series and automatic insights.

Everything here is computed from the database on request. Appointment numbers respect the caller's
scope (a broker without 'all_appointments' only counts their own and unassigned appointments);
customer numbers are only produced when the caller may see customers.
"""
from datetime import datetime, timedelta, timezone

from flask import url_for

from .core import agency_tz, to_db
from .db import query, scalar

DB_FMT = "%Y-%m-%d %H:%M:%S"


def _now():
    return datetime.now(timezone.utc)


def _local_date(db_str):
    try:
        return datetime.strptime(db_str[:19], DB_FMT).replace(tzinfo=timezone.utc).astimezone(agency_tz()).date()
    except (TypeError, ValueError):
        return None


def _today():
    return _now().astimezone(agency_tz()).date()


def _local_midnight(day):
    return to_db(datetime.combine(day, datetime.min.time(), agency_tz()))


def _daily(rows, column, days):
    """Counts per local day for the last `days` days (oldest first), from rows holding a UTC timestamp."""
    today = _today()
    start = today - timedelta(days=days - 1)
    counts = [0] * days
    for r in rows:
        d = _local_date(r[column])
        if d and start <= d <= today:
            counts[(d - start).days] += 1
    return counts


def _delta(current, previous):
    if previous == 0:
        return None          # no baseline: a percentage would be meaningless
    return round((current - previous) * 100 / previous)


def _kpi(key, label, value, *, previous=None, spark=None, tone="", hint="", link=None, good_when="up"):
    delta = _delta(value, previous) if previous is not None else None
    trend = ""
    if delta is not None and delta != 0:
        up = delta > 0
        trend = "good" if (up == (good_when == "up")) else "bad"
        if good_when == "neutral":
            trend = "neutral"
    return {"key": key, "label": label, "value": value, "delta": delta, "trend": trend, "spark": spark or [],
            "tone": tone, "hint": hint, "link": link}


def build(scope_sql, scope_args, *, see_appointments, see_customers, is_admin):
    """All dashboard data for a staff member or admin."""
    today = _today()
    t0 = _local_midnight(today)
    t1 = _local_midnight(today + timedelta(days=1))
    week_ahead = _local_midnight(today + timedelta(days=7))
    d7 = _local_midnight(today - timedelta(days=6))      # start of the last 7 days (incl. today)
    d14 = _local_midnight(today - timedelta(days=13))
    d30 = _local_midnight(today - timedelta(days=29))
    d56 = _local_midnight(today - timedelta(days=55))
    sa = list(scope_args)
    out = {"kpis": [], "charts": {}, "insights": []}

    if see_appointments:
        recent = query("SELECT a.created_at, a.start_at, a.status, a.appt_type FROM appointments a"
                       " WHERE a.created_at >= ?" + scope_sql, (d56, *sa))
        req_daily = _daily(recent, "created_at", 14)
        req_now, req_prev = sum(req_daily[7:]), sum(req_daily[:7])
        pending = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending'" + scope_sql, sa)
        oldest = scalar("SELECT MIN(a.created_at) FROM appointments a WHERE a.status='pending'" + scope_sql, sa)
        today_n = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status IN ('confirmed','completed')"
                         " AND a.start_at >= ? AND a.start_at < ?" + scope_sql, (t0, t1, *sa))
        week_n = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='confirmed' AND a.start_at >= ?"
                        " AND a.start_at < ?" + scope_sql, (t0, week_ahead, *sa))
        done_rows = query("SELECT a.start_at FROM appointments a WHERE a.status='completed' AND a.start_at >= ?"
                          + scope_sql, (d14, *sa))
        done_daily = _daily(done_rows, "start_at", 14)
        oldest_hint = ""
        if oldest:
            hours = int((_now() - datetime.strptime(oldest[:19], DB_FMT).replace(tzinfo=timezone.utc)).total_seconds() // 3600)
            oldest_hint = (f"Oldest waiting {hours // 24} days" if hours >= 48 else
                           f"Oldest waiting {hours} h" if hours >= 1 else "Oldest waiting under 1 h")
        out["kpis"] += [
            _kpi("today", "Today's appointments", today_n, link=url_for("staff.appointments")),
            _kpi("pending", "Pending requests", pending, tone="warn" if pending else "", hint=oldest_hint,
                 link=url_for("staff.appointments", status="pending", scope="all")),
            _kpi("week", "Confirmed next 7 days", week_n, link=url_for("staff.appointments", status="confirmed")),
            _kpi("requests", "New requests (7 days)", req_now, previous=req_prev, spark=req_daily,
                 hint="vs previous 7 days", good_when="up"),
            _kpi("completed", "Consultations done (7 days)", sum(done_daily[7:]), previous=sum(done_daily[:7]),
                 spark=done_daily, hint="vs previous 7 days"),
        ]

        # Requests per week, last 8 weeks (by the day they came in)
        weeks = []
        start = today - timedelta(days=55)
        counts = [0] * 8
        for r in recent:
            d = _local_date(r["created_at"])
            if d and start <= d <= today:
                counts[(d - start).days // 7] += 1
        for i in range(8):
            first = start + timedelta(days=7 * i)
            weeks.append({"label": first.strftime("%b %-d"), "value": counts[i]})
        out["charts"]["weekly"] = weeks

        last30 = [r for r in recent if r["created_at"] >= d30]
        status = {"pending": 0, "confirmed": 0, "completed": 0, "cancelled": 0}
        types = {"in_person": 0, "phone": 0, "video": 0}
        for r in last30:
            status["cancelled" if r["status"] in ("cancelled", "rejected") else r["status"]] += 1
            types[r["appt_type"]] = types.get(r["appt_type"], 0) + 1
        out["charts"]["status"] = status
        out["charts"]["types"] = types

        # ---- Insights about appointments
        day_ago = to_db(_now() - timedelta(hours=24))
        stale = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending' AND a.created_at < ?"
                       + scope_sql, (day_ago, *sa))
        soon = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='pending' AND a.start_at < ?"
                      + scope_sql, (to_db(_now() + timedelta(hours=48)), *sa))
        if soon:
            out["insights"].append(_insight("danger", f"{soon} pending request{_s(soon)} start{'' if soon != 1 else 's'} within 48 hours.",
                                            "Approve or reschedule them soon so the customer can plan.",
                                            url_for("staff.appointments", status="pending", scope="all"), "Review now"))
        if stale:
            out["insights"].append(_insight("warning", f"{stale} request{_s(stale)} waiting more than 24 hours.",
                                            "Quick answers help customers keep their appointment.",
                                            url_for("staff.appointments", status="pending", scope="all"), "Open requests"))
        no_docs = scalar("SELECT COUNT(*) FROM appointments a WHERE a.status='confirmed' AND a.start_at >= ?"
                         " AND a.start_at < ? AND NOT EXISTS (SELECT 1 FROM documents d WHERE d.customer_id=a.customer_id"
                         " AND d.removed_at IS NULL)" + scope_sql, (t0, week_ahead, *sa))
        if no_docs:
            out["insights"].append(_insight("info", f"{no_docs} confirmed appointment{_s(no_docs)} this week with no documents uploaded.",
                                            "Send a reminder so the customer brings ID and income papers.",
                                            url_for("staff.appointments", status="confirmed"), "See appointments"))
        prev4 = [0] * 4
        for r in recent:
            d = _local_date(r["created_at"])
            if d and today - timedelta(days=34) <= d <= today - timedelta(days=7):
                prev4[min(((today - timedelta(days=7)) - d).days // 7, 3)] += 1
        avg = sum(prev4) / 4
        if avg >= 2 and req_now >= avg * 1.5:
            out["insights"].append(_insight("info", f"Requests are up {round((req_now / avg - 1) * 100)}% this week.",
                                            f"{req_now} new requests vs about {round(avg)} a week before. Check broker availability."))
        elif avg >= 2 and req_now <= avg * 0.5:
            out["insights"].append(_insight("warning", f"Requests are down {round((1 - req_now / avg) * 100)}% this week.",
                                            f"{req_now} new requests vs about {round(avg)} a week before. Check the booking page and outreach."))
        last14 = [r for r in recent if r["created_at"] >= d14]
        cancelled = sum(1 for r in last14 if r["status"] in ("cancelled", "rejected"))
        if cancelled >= 3 and cancelled * 100 / max(len(last14), 1) >= 30:
            out["insights"].append(_insight("warning", f"{cancelled} of {len(last14)} recent requests were cancelled or rejected.",
                                            "That is unusually high. Look for a pattern (time slots, meeting type).",
                                            url_for("staff.appointments", status="cancelled", scope="all"), "See them"))

    if see_customers:
        total = scalar("SELECT COUNT(*) FROM users WHERE role='customer'")
        new_rows = query("SELECT created_at FROM users WHERE role='customer' AND created_at >= ?", (d14,))
        new_daily = _daily(new_rows, "created_at", 14)
        enr = {k: scalar("SELECT COUNT(*) FROM users WHERE role='customer' AND enrollment_status=?", (k,))
               for k in ("not_enrolled", "processing", "enrolled")}
        rate = round(enr["enrolled"] * 100 / total) if total else 0
        docs = query("SELECT created_at FROM documents WHERE created_at >= ?", (d14,))
        docs_daily = _daily(docs, "created_at", 14)
        out["kpis"] += [
            _kpi("customers", "Customers", total, spark=new_daily,
                 hint=f"+{sum(new_daily[7:])} this week", link=url_for("staff.customers")),
            _kpi("enrolled", "Enrolled", enr["enrolled"], hint=f"{rate}% of customers",
                 link=url_for("staff.customers", enrollment="enrolled")),
            _kpi("docs", "Documents (7 days)", sum(docs_daily[7:]), previous=sum(docs_daily[:7]), spark=docs_daily,
                 hint="vs previous 7 days"),
        ]
        out["charts"]["enrollment"] = enr
        from .core import plan_name
        by_plan = query("SELECT enrolled_plan, COUNT(*) AS n FROM users WHERE role='customer'"
                        " AND enrollment_status='enrolled' GROUP BY enrolled_plan ORDER BY n DESC")
        out["charts"]["by_plan"] = [{"label": plan_name(r["enrolled_plan"]) or "Plan not recorded", "value": r["n"],
                                     "tone": "primary" if r["enrolled_plan"] else "muted"} for r in by_plan]
        if enr["processing"]:
            out["insights"].append(_insight("info", f"{enr['processing']} customer{_s(enr['processing'])} in Processing.",
                                            "Follow up with the insurance company or the customer to finish enrollment.",
                                            url_for("staff.customers", enrollment="processing"), "See customers"))

    if is_admin:
        failed = scalar("SELECT COUNT(*) FROM email_log WHERE status='failed' AND created_at >= ?", (d7,))
        if failed:
            out["insights"].append(_insight("danger", f"{failed} email{_s(failed)} failed to send this week.",
                                            "Customers may be missing confirmations and reminders. Check the mail settings.",
                                            url_for("admin.email_log"), "Email log"))
        out["insights"] += _backup_insights()

    if not out["insights"] and (see_appointments or see_customers):
        out["insights"].append(_insight("success", "All clear.", "Nothing needs your attention right now."))
    order = {"danger": 0, "warning": 1, "info": 2, "success": 3}
    out["insights"].sort(key=lambda i: order[i["level"]])
    return out


def _backup_insights():
    from . import backup as bk
    try:
        backups = [b for b in bk.list_backups() if b["valid"]]
    except OSError:
        return []
    link = url_for("backups.index")
    if not backups:
        return [_insight("warning", "No backup has been made yet.", "Make one now and keep a copy on an external disk.",
                         link, "Backups")]
    newest = max(b["created_at"] for b in backups)
    try:
        age = (_now() - datetime.fromisoformat(newest.replace("Z", "+00:00"))).days
    except ValueError:
        return []
    if age >= 3:
        return [_insight("warning", f"The newest backup is {age} days old.", "Check that daily backups are running.",
                         link, "Backups")]
    return []


def _insight(level, title, text, link=None, action=None):
    return {"level": level, "title": title, "text": text, "link": link, "action": action}


def _s(n):
    return "" if n == 1 else "s"


# ---------------------------------------------------------------------------
# Customer portal: progress and next steps
# ---------------------------------------------------------------------------
REQUIRED_DOCS = ("government_id", "residency", "income")


def customer_overview(user, upcoming, have_docs):
    """Progress steps and suggestions for a customer's own dashboard."""
    from .core import DOC_CATEGORIES
    required = [c for c in REQUIRED_DOCS if c in DOC_CATEGORIES]
    done_docs = sum(1 for c in required if c in have_docs)
    status = user["enrollment_status"] if "enrollment_status" in user.keys() else "not_enrolled"
    had_consult = bool(scalar("SELECT COUNT(*) FROM appointments WHERE customer_id=? AND status='completed'", (user["id"],)))
    booked = bool(upcoming) or had_consult
    steps = [
        {"label": "Account created", "done": True},
        {"label": "Email confirmed", "done": bool(user["email_verified"])},
        {"label": "Consultation booked", "done": booked},
        {"label": "Documents uploaded", "done": done_docs == len(required), "detail": f"{done_docs} of {len(required)}"},
        {"label": "Consultation done", "done": had_consult},
        {"label": "Enrolled", "done": status == "enrolled", "current": status == "processing"},
    ]
    pct = round(sum(1 for s in steps if s["done"]) * 100 / len(steps))
    tips = []
    if not user["email_verified"]:
        tips.append(_insight("warning", "Confirm your email address.", "You need it to book and upload documents.",
                             url_for("auth.verify_notice"), "Resend link"))
    nxt = upcoming[0] if upcoming else None
    if not nxt and not had_consult:
        tips.append(_insight("info", "Book your free consultation.", "Pick a time that works for you: in person, phone or video.",
                             url_for("customer.book"), "Book now"))
    if nxt and nxt["status"] == "pending":
        tips.append(_insight("info", "Your request is being reviewed.", "We'll email you as soon as a broker confirms the time."))
    missing = [DOC_CATEGORIES[c] for c in required if c not in have_docs]
    if missing and (nxt or not had_consult):
        tips.append(_insight("warning" if nxt else "info", "Upload your documents.",
                             "Still needed: " + ", ".join(missing) + ". " +
                             ("Having them ready makes your consultation faster." if nxt else
                              "You can upload them any time before your consultation."),
                             url_for("customer.documents"), "Upload"))
    if status == "processing":
        tips.append(_insight("info", "Your enrollment is being processed.", "We'll let you know when your coverage is confirmed."))
    if status == "enrolled":
        from .core import get_settings, plan_name
        s = get_settings()
        plan = plan_name(user["enrolled_plan"] if "enrolled_plan" in user.keys() else "")
        carrier = s.get("carrier_name") or "your plan"
        phone = f" at {s['carrier_phone']}" if s.get("carrier_phone") else ""
        tips.append(_insight("success", f"You're enrolled{' in ' + plan if plan else ''}.",
                             f"For your ID card, finding a doctor or a claim, call {carrier} member services{phone}. "
                             "Tell us any time your income, household or address changes."))
    return {"steps": steps, "pct": pct, "tips": tips, "next": nxt, "docs_done": done_docs, "docs_total": len(required)}
