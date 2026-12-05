"""Appointment rules: available time slots and every status change.

Each change updates the database, writes the audit log, sends the customer an
email, posts in-app notifications and syncs the broker's calendar.
"""
import secrets
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

from flask import current_app

from . import calendar_sync
from .core import (APPT_TYPES, agency_tz, audit, fmt_date, fmt_datetime, fmt_time, full_name,
                   get_settings, notify, notify_staff, parse_utc, to_db)
from .db import execute, execute_count, query, scalar, utcnow_str
from .emails import appointment_values, build_ics, send_template

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ACTIVE = ("pending", "confirmed")


class BookingError(Exception):
    pass


def broker_capacity():
    rows = query("SELECT role, permissions FROM users WHERE role IN ('staff','admin') AND is_active=1")
    count = sum(1 for r in rows if r["role"] == "staff" and "appointments" in r["permissions"].split(","))
    return max(count, 1)


def booking_window():
    s = get_settings()
    now = datetime.now(timezone.utc)
    earliest = now + timedelta(hours=float(s.get("min_notice_hours", 4)))
    latest_day = (now.astimezone(agency_tz()) + timedelta(days=int(s.get("max_days_ahead", 60)))).date()
    return earliest, latest_day


def day_slots(day, include_full=False):
    """List of {'start': utc_datetime, 'label': '9:30 AM', 'available': bool} for a local date."""
    s = get_settings()
    tz = agency_tz()
    if day.isoformat() in (s.get("closed_dates") or []):
        return []
    hours = (s.get("business_hours") or {}).get(WEEKDAYS[day.weekday()])
    if not hours or not hours.get("open") or not hours.get("close"):
        return []
    earliest, latest_day = booking_window()
    if day > latest_day:
        return []
    minutes = int(s.get("slot_minutes", 30))
    oh, om = map(int, hours["open"].split(":"))
    ch, cm = map(int, hours["close"].split(":"))
    cursor = datetime.combine(day, time(oh, om), tz)
    close = datetime.combine(day, time(ch, cm), tz)
    day_start = to_db(datetime.combine(day, time(0, 0), tz))
    day_end = to_db(datetime.combine(day + timedelta(days=1), time(0, 0), tz))
    booked = Counter(r["start_at"] for r in query(
        "SELECT start_at FROM appointments WHERE status IN ('pending','confirmed') AND start_at >= ? AND start_at < ?",
        (day_start, day_end)))
    capacity = broker_capacity()
    slots = []
    while cursor + timedelta(minutes=minutes) <= close:
        utc = cursor.astimezone(timezone.utc)
        if utc >= earliest:
            free = booked[to_db(utc)] < capacity
            if free or include_full:
                slots.append({"start": utc, "value": to_db(utc),
                              "label": f"{cursor.hour % 12 or 12}:{cursor.minute:02d} {'AM' if cursor.hour < 12 else 'PM'}",
                              "available": free})
        cursor += timedelta(minutes=minutes)
    return slots


def _get(appt_id):
    return query("SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)


def _email_customer(appt, template, with_invite=None):
    customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
    values = appointment_values(appt, customer)
    attachments = None
    if with_invite:
        attachments = [("appointment.ics", build_ics(appt, values, with_invite), "text/calendar")]
    send_template(template, customer["email"], values, user_id=customer["id"], attachments=attachments)
    return customer, values


def request_appointment(customer, start_value, appt_type, topic, comments, actor=None,
                        soa_products=None, soa_agreed=False):
    """Create a pending request. Medicare topics need a Scope of Appointment (product types agreed
    in writing before the meeting, CMS marketing rules)."""
    from .core import (CONSENT_VERSION, MEDICARE_TOPICS, SOA_PRODUCTS, booking_topics, is_medicare_topic,
                       plan_key_for_topic)
    if appt_type not in APPT_TYPES:
        raise BookingError("Please choose an appointment type.")
    topic = (topic or "").strip()
    if topic not in booking_topics() and topic not in MEDICARE_TOPICS:
        topic = "Other"          # only the choices on the form are stored
    plan_key = plan_key_for_topic(topic)
    soa = [p for p in (soa_products or []) if p in SOA_PRODUCTS]
    if is_medicare_topic(topic):
        if not soa:
            raise BookingError("For a Medicare appointment, please choose which types of products you'd like to discuss.")
        if not soa_agreed:
            raise BookingError("Please confirm the Medicare Scope of Appointment.")
    else:
        soa = []
    try:
        start = parse_utc(start_value)
    except (ValueError, TypeError):
        raise BookingError("Please choose a valid time.")
    local_day = start.astimezone(agency_tz()).date()
    if start_value not in {s["value"] for s in day_slots(local_day)}:
        raise BookingError("That time is no longer available. Please pick another slot.")
    if scalar("SELECT COUNT(*) FROM appointments WHERE customer_id=? AND status IN ('pending','confirmed') AND start_at=?",
              (customer["id"], start_value)):
        raise BookingError("You already have an appointment at that time.")
    minutes = int(get_settings().get("slot_minutes", 30))
    now = utcnow_str()
    appt_id = execute(
        "INSERT INTO appointments(customer_id, start_at, end_at, appt_type, status, topic, customer_comments,"
        " manage_token, soa_products, soa_agreed_at, contact_consent, plan_key, created_at, updated_at)"
        " VALUES (?,?,?,?, 'pending', ?,?,?,?,?,?,?,?,?)",
        (customer["id"], start_value, to_db(start + timedelta(minutes=minutes)), appt_type,
         topic[:200], comments.strip()[:2000], secrets.token_urlsafe(24), ",".join(soa),
         now if soa else None, CONSENT_VERSION, plan_key, now, now),
    )
    appt = _get(appt_id)
    audit("appointment_requested", "appointment",
          f"#{appt_id} {APPT_TYPES[appt_type]} on {fmt_datetime(start_value)}"
          + (" (guest, no account)" if customer["is_guest"] else "")
          + (f" · Medicare Scope of Appointment: {', '.join(soa)}" if soa else "")
          + f" · contact consent v{CONSENT_VERSION}", user=actor)
    _, values = _email_customer(appt, "appointment_requested")
    if not customer["is_guest"]:  # guests have no portal; their email carries a private link
        notify(customer["id"], "Appointment requested",
               f"{values['appointment_date']} at {values['appointment_time']} — waiting for confirmation.",
               "/portal/appointments")
    notify_staff("New appointment request" + (" (guest)" if customer["is_guest"] else ""),
                 f"{full_name(customer)} · {fmt_datetime(start_value)}",
                 f"/staff/appointments/{appt_id}")
    staff_email = get_settings().get("staff_notify_email")
    if staff_email:
        send_template("staff_new_request", staff_email, values)
    return appt_id


def validate_broker(broker_id):
    """An appointment can only be assigned to an active staff/admin user who handles appointments."""
    try:
        broker_id = int(broker_id)
    except (TypeError, ValueError):
        raise BookingError("Please choose a broker.")
    row = query("SELECT role, permissions, is_active FROM users WHERE id=?", (broker_id,), one=True)
    if not row or not row["is_active"] or row["role"] not in ("staff", "admin") or (
            row["role"] == "staff" and "appointments" not in row["permissions"].split(",")):
        raise BookingError("That person can't be assigned appointments.")
    return broker_id


def broker_conflict(broker_id, start_value, end_value, exclude_id):
    return query(
        "SELECT id FROM appointments WHERE broker_id=? AND status='confirmed' AND id<>? AND start_at < ? AND end_at > ?",
        (broker_id, exclude_id, end_value, start_value), one=True)


def safe_meeting_link(url):
    """Only real web addresses (https) are stored and shown as links."""
    url = (url or "").strip()
    if url and not (url.lower().startswith("https://") and len(url) <= 500 and " " not in url):
        raise BookingError("The video meeting link must be a web address starting with https://")
    return url


def approve(appt_id, broker_id, location="", meeting_link="", message=""):
    meeting_link = safe_meeting_link(meeting_link)
    appt = _get(appt_id)
    if appt["status"] != "pending":
        raise BookingError("Only pending requests can be approved.")
    broker_id = validate_broker(broker_id)
    if broker_conflict(broker_id, appt["start_at"], appt["end_at"], appt_id):
        raise BookingError("That broker already has a confirmed appointment at this time.")
    execute("UPDATE appointments SET status='confirmed', broker_id=?, location=?, meeting_link=?, staff_message=?, updated_at=? WHERE id=?",
            (broker_id, location.strip(), meeting_link.strip(), message.strip(), utcnow_str(), appt_id))
    appt = _get(appt_id)
    broker = query("SELECT * FROM users WHERE id=?", (broker_id,), one=True)
    audit("appointment_approved", "appointment", f"#{appt_id} confirmed with {full_name(broker)}")
    customer, values = _email_customer(appt, "appointment_confirmed", with_invite="REQUEST")
    notify(customer["id"], "Appointment confirmed",
           f"{values['appointment_date']} at {values['appointment_time']} with {values['broker_name']}.",
           "/portal/appointments")
    if broker_id:
        notify(broker_id, "Appointment assigned to you", f"{full_name(customer)} · {fmt_datetime(appt['start_at'])}",
               f"/staff/appointments/{appt_id}")
    return calendar_sync.sync_appointment(appt_id, "upsert")


def reject(appt_id, message=""):
    appt = _get(appt_id)
    if appt["status"] != "pending":
        raise BookingError("Only pending requests can be declined.")
    execute("UPDATE appointments SET status='rejected', staff_message=?, updated_at=? WHERE id=?",
            (message.strip(), utcnow_str(), appt_id))
    appt = _get(appt_id)
    audit("appointment_rejected", "appointment", f"#{appt_id} declined. {message}".strip())
    customer, values = _email_customer(appt, "appointment_rejected")
    notify(customer["id"], "Appointment request declined",
           f"{values['appointment_date']} at {values['appointment_time']}. Please choose another time.",
           "/portal/book")


def reschedule(appt_id, new_start, broker_id=None, message=""):
    appt = _get(appt_id)
    if appt["status"] not in ACTIVE:
        raise BookingError("Only pending or confirmed appointments can be rescheduled.")
    duration = parse_utc(appt["end_at"]) - parse_utc(appt["start_at"])
    new_start = new_start.astimezone(timezone.utc)
    if new_start <= datetime.now(timezone.utc):
        raise BookingError("The new time must be in the future.")
    start_value, end_value = to_db(new_start), to_db(new_start + duration)
    broker_id = validate_broker(broker_id) if broker_id else appt["broker_id"]
    if appt["status"] == "confirmed" and broker_id and broker_conflict(broker_id, start_value, end_value, appt_id):
        raise BookingError("The broker already has a confirmed appointment at that time.")
    old_label = f"{fmt_date(appt['start_at'])} at {fmt_time(appt['start_at'])}"
    if appt["broker_id"] and broker_id != appt["broker_id"]:
        calendar_sync.sync_appointment(appt_id, "delete")   # remove from previous broker's calendar
    execute("UPDATE appointments SET start_at=?, end_at=?, broker_id=?, staff_message=?, reminder_sent_at=NULL, updated_at=? WHERE id=?",
            (start_value, end_value, broker_id, message.strip(), utcnow_str(), appt_id))
    appt = _get(appt_id)
    audit("appointment_rescheduled", "appointment", f"#{appt_id} moved from {old_label} to {fmt_datetime(start_value)}")
    customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
    values = appointment_values(appt, customer)
    values["old_appointment"] = old_label
    attachments = None
    if appt["status"] == "confirmed":
        attachments = [("appointment.ics", build_ics(appt, values, "REQUEST"), "text/calendar")]
    send_template("appointment_rescheduled", customer["email"], values, user_id=customer["id"], attachments=attachments)
    notify(customer["id"], "Appointment rescheduled",
           f"New time: {values['appointment_date']} at {values['appointment_time']}.", "/portal/appointments")
    if appt["status"] == "confirmed":
        return calendar_sync.sync_appointment(appt_id, "upsert")
    return []


def cancel(appt_id, message="", by_customer=False):
    appt = _get(appt_id)
    if appt["status"] not in ACTIVE:
        raise BookingError("This appointment can no longer be cancelled.")
    was_confirmed = appt["status"] == "confirmed"
    execute("UPDATE appointments SET status='cancelled', staff_message=?, updated_at=? WHERE id=?",
            (message.strip(), utcnow_str(), appt_id))
    appt = _get(appt_id)
    who = "customer" if by_customer else "staff"
    audit("appointment_cancelled", "appointment", f"#{appt_id} cancelled by {who}. {message}".strip())
    customer, values = _email_customer(appt, "appointment_cancelled",
                                       with_invite="CANCEL" if was_confirmed else None)
    notify(customer["id"], "Appointment cancelled", f"{values['appointment_date']} at {values['appointment_time']}.",
           "/portal/appointments")
    if by_customer:
        notify_staff("Appointment cancelled by customer",
                     f"{full_name(customer)} · {fmt_datetime(appt['start_at'])}", f"/staff/appointments/{appt_id}",
                     broker_id=appt["broker_id"])
    if was_confirmed:
        calendar_sync.sync_appointment(appt_id, "delete")


def complete(appt_id, note="", author_id=None):
    appt = _get(appt_id)
    if appt["status"] != "confirmed":
        raise BookingError("Only confirmed appointments can be marked as completed.")
    execute("UPDATE appointments SET status='completed', updated_at=? WHERE id=?", (utcnow_str(), appt_id))
    if note.strip():
        add_note(appt_id, note, author_id, log=False)
    audit("appointment_completed", "appointment", f"#{appt_id} marked completed")


def add_note(appt_id, body, author_id, log=True):
    execute("INSERT INTO appointment_notes(appointment_id, author_id, body, created_at) VALUES (?,?,?,?)",
            (appt_id, author_id, body.strip()[:5000], utcnow_str()))
    if log:
        audit("consultation_note_added", "appointment", f"Note added to appointment #{appt_id}")


def send_due_reminders():
    """Send the 24-hour reminder once for each confirmed appointment. Safe to run concurrently."""
    now = datetime.now(timezone.utc)
    window_end = to_db(now + timedelta(hours=24))
    sent = 0
    for appt in query(
        "SELECT * FROM appointments WHERE status='confirmed' AND reminder_sent_at IS NULL AND start_at > ? AND start_at <= ?",
        (to_db(now), window_end),
    ):
        # Claim the row first so two workers never send the same reminder.
        if not execute_count("UPDATE appointments SET reminder_sent_at=? WHERE id=? AND reminder_sent_at IS NULL",
                             (utcnow_str(), appt["id"])):
            continue
        customer, values = _email_customer(appt, "appointment_reminder")
        notify(customer["id"], "Appointment tomorrow",
               f"{values['appointment_date']} at {values['appointment_time']}.", "/portal/appointments")
        audit("appointment_reminder_sent", "email", f"24-hour reminder for appointment #{appt['id']}")
        sent += 1
    return sent


def calendar_months(days):
    """Month grids (Sunday first) for the booking calendar. `days` = open days from the date picker.
    Each cell is None (outside the month) or {day, iso, open}."""
    import calendar
    from datetime import date as _date
    open_days = {d["value"] for d in days}
    if not open_days:
        return []
    first, last = _date.fromisoformat(min(open_days)), _date.fromisoformat(max(open_days))
    cal = calendar.Calendar(firstweekday=6)
    months, y, m = [], first.year, first.month
    while (y, m) <= (last.year, last.month):
        weeks = []
        for week in cal.monthdatescalendar(y, m):
            weeks.append([None if d.month != m else {"day": d.day, "iso": d.isoformat(), "open": d.isoformat() in open_days}
                          for d in week])
        months.append({"key": f"{y}-{m:02d}", "label": _date(y, m, 1).strftime("%B %Y"), "weeks": weeks})
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def timezone_label():
    """e.g. 'GMT-05:00 America/New_York (EST)'."""
    now = datetime.now(timezone.utc).astimezone(agency_tz())
    off = now.strftime("%z")
    return f"GMT{off[:3]}:{off[3:]} {get_settings().get('timezone', 'America/New_York')} ({now.strftime('%Z')})"
