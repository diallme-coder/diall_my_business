"""Demo data for trying the app locally: `flask --app wsgi seed-demo`."""
from datetime import datetime, timedelta, timezone

from .appointments import day_slots
from .core import agency_tz, audit, to_db
from .db import execute, query, utcnow_str
from .security import hash_password

DEMO_PASSWORD = "Demo12345!"

USERS = [
    ("admin@demo.test", "admin", "Alicia", "Morgan", "Agency Owner", ""),
    ("broker@demo.test", "staff", "David", "Chen", "Licensed Health Insurance Broker", "appointments,customers,documents,email"),
    ("broker2@demo.test", "staff", "Fatou", "Diallo", "Licensed Broker (French / English)", "appointments,customers,documents,email"),
    ("maria@demo.test", "customer", "Maria", "Lopez", "", ""),
    ("james@demo.test", "customer", "James", "Okafor", "", ""),
    ("sophie@demo.test", "customer", "Sophie", "Martin", "", ""),
]


def seed():
    out = []
    ids = {}
    for email, role, first, last, title, perms in USERS:
        row = query("SELECT id FROM users WHERE email=?", (email,), one=True)
        if row:
            ids[email] = row["id"]
            continue
        ids[email] = execute(
            "INSERT INTO users(email, password_hash, role, first_name, last_name, title, permissions, phone,"
            " preferred_language, email_verified, created_at) VALUES (?,?,?,?,?,?,?,?,?,1,?)",
            (email, hash_password(DEMO_PASSWORD), role, first, last, title, perms, "(555) 010-" + str(1000 + len(ids)),
             "Spanish" if first == "Maria" else ("French" if first == "Sophie" else "English"), utcnow_str()))
        out.append(f"Created {role}: {email} / {DEMO_PASSWORD}")

    if query("SELECT id FROM appointments LIMIT 1", one=True):
        out.append("Appointments already exist; skipped sample appointments.")
        return out

    tz = agency_tz()
    today = datetime.now(timezone.utc).astimezone(tz).date()
    plans = [(1, "maria@demo.test", "video", "pending", None, "Marketplace / ACA plan", "Family of 4, my job coverage ends next month."),
             (1, "james@demo.test", "in_person", "confirmed", "broker@demo.test", "Medicare", "Turning 65 in March."),
             (2, "sophie@demo.test", "phone", "confirmed", "broker2@demo.test", "New health insurance plan", "Je préfère parler en français."),
             (3, "james@demo.test", "phone", "pending", None, "Billing or claims question", "")]
    for offset, cust, kind, status, broker, topic, comments in plans:
        day = today + timedelta(days=offset)
        for _ in range(7):
            slots = day_slots(day)
            if slots:
                break
            day += timedelta(days=1)
        if not slots:
            continue
        slot = slots[min(len(slots) - 1, 2 + offset)]
        start = slot["start"]
        execute("INSERT INTO appointments(customer_id, broker_id, start_at, end_at, appt_type, status, topic, customer_comments,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (ids[cust], ids.get(broker), to_db(start), to_db(start + timedelta(minutes=30)), kind, status, topic,
                 comments, utcnow_str(), utcnow_str()))
    past = datetime.now(timezone.utc) - timedelta(days=10)
    execute("INSERT INTO appointments(customer_id, broker_id, start_at, end_at, appt_type, status, topic, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (ids["maria@demo.test"], ids["broker@demo.test"], to_db(past), to_db(past + timedelta(minutes=30)),
             "in_person", "completed", "New health insurance plan", utcnow_str(), utcnow_str()))
    audit("demo_seeded", "cms", "Demo accounts and appointments created", user={"id": None, "email": "system", "role": ""})
    out.append("Created sample appointments.")
    return out
