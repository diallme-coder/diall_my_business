"""SQLite database: connection handling, schema and default content."""
import json
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('customer','staff','admin')),
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    date_of_birth TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    zip TEXT NOT NULL DEFAULT '',
    preferred_language TEXT NOT NULL DEFAULT 'English',
    preferred_contact TEXT NOT NULL DEFAULT 'email',
    household_size TEXT NOT NULL DEFAULT '',
    current_coverage TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    email_verified INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    permissions TEXT NOT NULL DEFAULT '',
    session_version INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    is_guest INTEGER NOT NULL DEFAULT 0,       -- booked without creating an account
    enrollment_status TEXT NOT NULL DEFAULT 'not_enrolled',   -- not_enrolled | processing | enrolled
    enrolled_at TEXT,                          -- date (YYYY-MM-DD) the customer became enrolled
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    broker_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    start_at TEXT NOT NULL,            -- UTC, 'YYYY-MM-DD HH:MM:SS'
    end_at TEXT NOT NULL,
    appt_type TEXT NOT NULL CHECK (appt_type IN ('in_person','phone','video')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','confirmed','rejected','cancelled','completed')),
    topic TEXT NOT NULL DEFAULT '',
    customer_comments TEXT NOT NULL DEFAULT '',
    staff_message TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    meeting_link TEXT NOT NULL DEFAULT '',
    reminder_sent_at TEXT,
    google_event_id TEXT,
    ms_event_id TEXT,
    manage_token TEXT,                         -- private link for viewing/cancelling without signing in
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_appt_start ON appointments(start_at);
CREATE INDEX IF NOT EXISTS ix_appt_customer ON appointments(customer_id);
CREATE INDEX IF NOT EXISTS ix_appt_status ON appointments(status);

CREATE TABLE IF NOT EXISTS appointment_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id) ON DELETE CASCADE,
    author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL UNIQUE,
    content_type TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    appointment_id INTEGER REFERENCES appointments(id) ON DELETE SET NULL,  -- set for uploads via a private link
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_docs_customer ON documents(customer_id);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notif_user ON notifications(user_id, is_read);

CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    to_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    body_html TEXT NOT NULL,
    body_text TEXT NOT NULL DEFAULT '',
    template_key TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    error TEXT NOT NULL DEFAULT '',
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    sent_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    sent_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    category TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_audit_created ON audit_log(created_at);
CREATE INDEX IF NOT EXISTS ix_audit_category ON audit_log(category);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Compliance review of public marketing text (website pages, emails, branding, plan list).
CREATE TABLE IF NOT EXISTS marketing_reviews (
    item TEXT PRIMARY KEY,              -- e.g. page:home, email:appointment_confirmed, branding, plans
    needs_review INTEGER NOT NULL DEFAULT 1,
    changed_at TEXT,
    changed_by TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT,
    reviewer TEXT NOT NULL DEFAULT '',  -- compliance contact or attorney who approved it
    reviewed_by TEXT NOT NULL DEFAULT '',   -- admin who recorded the approval
    note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS pages (
    slug TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    updated_at TEXT,
    updated_by INTEGER
);

CREATE TABLE IF NOT EXISTS email_templates (
    key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    staff_can_send INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS calendar_connections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL CHECK (provider IN ('google','microsoft')),
    account_email TEXT NOT NULL DEFAULT '',
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL DEFAULT '',
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, provider)
);
"""


def utcnow():
    return datetime.now(timezone.utc).replace(microsecond=0)


def utcnow_str():
    return utcnow().strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    conn = sqlite3.connect(path, timeout=15, detect_types=0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def execute_count(sql, args=()):
    """Run a write and return how many rows it changed."""
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.rowcount


def scalar(sql, args=()):
    row = query(sql, args, one=True)
    return row[0] if row else None


# ---------------------------------------------------------------------------
# Default content
# ---------------------------------------------------------------------------
DEFAULT_HOURS = {
    "mon": {"open": "09:00", "close": "17:00"},
    "tue": {"open": "09:00", "close": "17:00"},
    "wed": {"open": "09:00", "close": "17:00"},
    "thu": {"open": "09:00", "close": "17:00"},
    "fri": {"open": "09:00", "close": "17:00"},
    "sat": {"open": "10:00", "close": "14:00"},
    "sun": None,
}

DEFAULT_SETTINGS = {
    "agency_name": "B2bhealth Insurance Brokers",
    "tagline": "Clear answers. Honest help. No pressure.",
    "logo": "",
    "theme": "corporate_blue",
    "primary_color": "",
    "accent_color": "",
    "contact_phone": "(555) 010-2040",
    "contact_email": "hello@example.com",
    "contact_address": "123 Main Street, Suite 200\nNew York, NY 10001",
    "office_hours_text": "Mon–Fri 9:00 AM – 5:00 PM\nSat 10:00 AM – 2:00 PM",
    "license_text": "Licensed health insurance agency. NPN #0000000",
    "footer_text": "We are an independent insurance agency. Our help is free to you; we are paid by the insurance company when you enroll.",
    "staff_notify_email": "",
    "timezone": "America/New_York",
    "business_hours": DEFAULT_HOURS,
    "slot_minutes": 30,
    "min_notice_hours": 4,
    "max_days_ahead": 60,
    "closed_dates": [],
    "office_location": "123 Main Street, Suite 200, New York, NY 10001",
    "allow_guest_booking": True,
    "guest_link_days": 30,
    # Medicare third-party marketing (TPMO) disclaimer, 42 CFR 422.2267(e)(41)
    "medicare_disclaimer_enabled": True,
    "tpmo_org_count": "",
    "tpmo_plan_count": "",
    "tpmo_sells_all": False,
    # The one insurance company the agency is appointed with (see core.PLAN_CATALOG)
    "carrier_name": "MetroPlusHealth",
    "carrier_website": "https://metroplus.org",
    "carrier_phone": "866-496-6636",
    "offered_plans": ["essential", "marketplace", "chp", "medicaid", "mp_advantage", "mp_platinum", "mp_ultracare"],
    # Staff / customer portal colour scheme (see core.PORTAL_SCHEMES)
    "portal_scheme": "adminlte",
    # Backups
    "backup_schedule_enabled": True,
    "backup_time": "02:00",
    "backup_keep": 7,
    "backup_include_documents": True,
    "backup_last_run_date": "",
}

DEFAULT_PAGES = {
    "home": {
        "title": "Home",
        "content": {
            "hero_title": "Health insurance, explained by people who care",
            "hero_subtitle": "Free, friendly help choosing a health plan and enrolling: the Essential Plan, Marketplace plans, Child Health Plus, Medicaid and Medicare. Book a consultation in minutes.",
            "hero_image": "",
            "cta_text": "Book a free consultation",
            "highlights": [
                {"title": "Free help from licensed agents", "text": "We are paid by the insurance company when you enroll, so our help costs you nothing. We never charge an enrollment fee."},
                {"title": "One health plan, known in depth", "text": "We are appointed with one New York health plan and know its plans well. We'll also tell you how to compare plans from other insurance companies."},
                {"title": "Help all year", "text": "Claims, renewals, life changes: we stay with you after you enroll."},
            ],
            "body": "## How it works\n- **Book** a consultation online: in person, by phone or by video.\n- **Upload** your documents securely through your customer portal.\n- **Enroll** with a licensed agent who explains your options in plain language.",
        },
    },
    "about": {
        "title": "About Us",
        "content": {
            "heading": "About our agency",
            "intro": "We are an independent, licensed health insurance agency that helps New Yorkers apply for and enroll in health coverage.",
            "image": "",
            "body": "Our team helps individuals, families and people with Medicare understand their options and enroll.\n\n## Our promise\n- Honest, plain-language answers with no pressure\n- Ask us which languages we can help you in\n- Support after you enroll",
        },
    },
    "services": {
        "title": "Health Insurance Services",
        "content": {
            "heading": "Health insurance services",
            "intro": "We help New Yorkers check eligibility, choose a plan and enroll, and we stay with you after you enroll.",
            "items": [
                {"title": "Check your eligibility", "text": "We look at your household, income and age to see which programs you may qualify for."},
                {"title": "Choose a plan", "text": "We explain the plans we offer in plain language: costs, doctors, drug coverage and benefits."},
                {"title": "Apply and enroll", "text": "We help you complete your application with the state marketplace or the plan and send your documents."},
                {"title": "Medicare help", "text": "If you have Medicare, or Medicare and Medicaid, we explain the Medicare plans we offer."},
                {"title": "Renewals and changes", "text": "We help you renew every year and update your coverage when your life changes."},
                {"title": "Help after you enroll", "text": "ID cards, finding a doctor, billing questions: we help you get answers."},
            ],
        },
    },
    "contact": {
        "title": "Contact Us",
        "content": {
            "heading": "Contact us",
            "intro": "Call, email or visit our office. The fastest way to get help is to book a consultation online.",
            "body": "Walk-ins are welcome during office hours, but appointments are served first.",
        },
    },
    "faq": {
        "title": "FAQ",
        "content": {
            "heading": "Frequently asked questions",
            "intro": "Can't find your answer? Book a free consultation and ask us directly.",
            "items": [
                {"q": "Does it cost anything to work with a broker?", "a": "No. We are paid by the insurance company when you enroll, and plan prices are the same whether you enroll with us or on your own."},
                {"q": "Which insurance company do you work with?", "a": "We are appointed with one insurance company, named on our Services page and at the bottom of every page, so we only offer its plans. To compare plans from other insurance companies, contact NY State of Health, the New York State health plan marketplace, at 1-855-355-5777. For Medicare, visit Medicare.gov or call 1-800-MEDICARE. We are not connected with either program."},
                {"q": "When can I enroll in a plan?", "a": "It depends on the plan. If you qualify, you can apply for Medicaid, Child Health Plus or the Essential Plan at any time of year. Marketplace plans and Medicare plans have yearly enrollment periods; outside them you may qualify for a Special Enrollment Period after events like moving, marriage, a new baby or losing other coverage. Ask us about your situation."},
                {"q": "What documents should I bring?", "a": "A government-issued ID, proof of your New York address, proof of income (pay stubs or a tax return), any current insurance cards and, if applicable, immigration documents. You can upload them securely in your portal."},
                {"q": "Can I meet by phone or video?", "a": "Yes. When you book, choose in-person, phone call or video meeting."},
            ],
        },
    },
    "privacy": {
        "title": "Privacy & Disclosures",
        "content": {
            "heading": "Privacy notice & disclosures",
            "intro": "How we collect, use and protect your information. Please have this notice reviewed by your attorney before relying on it.",
            "body": "## Who we are\nWe are an independent, licensed health insurance agency. We are not connected with or endorsed by the U.S. government, the federal Medicare program, or any state health insurance marketplace.\n\n## What we collect\n- Contact details (name, email, phone, address, preferred language)\n- Information needed to check eligibility and enroll you in coverage, such as household size, income, current coverage, and identity and immigration documents for the people applying\n- Appointment details, notes from your consultation, and messages we send you\n\n## How we use it\n- Only to answer your questions, check your eligibility, and help you apply for and keep health coverage\n- We do **not** sell your information or share it with other agencies or marketers\n- We share information only with the insurance company or program you choose to apply to, or when the law requires it\n\n## Immigration documents\nImmigration documents are only needed for the people applying for coverage. Family members who are not applying do not need to tell us their immigration status. We use these documents only to help determine eligibility for health coverage.\n\n## How we contact you\nWe contact you by phone, text or email only about requests you make. You can ask us to stop at any time. We do not make unsolicited sales calls or visit homes uninvited.\n\n## How we protect and keep your information\n- Documents are stored privately, and only authorized staff can open them. Every access is logged.\n- We keep records for as long as the law and our agreements with insurance programs require (which can be 10 years or more), then delete them securely.\n\n## How we are paid\nOur help is free to you. We are paid by the insurance company whose plan you enroll in. We never charge an enrollment fee. Ask us at any time which insurance company we represent and how we are paid.\n\n## Medicare\nWe do not offer every plan available in your area. You can always get information on all of your options at Medicare.gov, 1-800-MEDICARE (TTY 1-877-486-2048), or your local State Health Insurance Assistance Program (SHIP).\n\n## Contact us\nQuestions or requests about your information: use the contact details at the bottom of this page.",
        },
    },
    "booking": {
        "title": "Book an Appointment",
        "content": {
            "heading": "Book a consultation",
            "intro": "Choose a date and time that works for you. A broker will confirm your request by email.",
            "body": "**Before your appointment**, upload your ID and income documents in your portal so we can check your eligibility before we meet.",
        },
    },
}

DEFAULT_EMAIL_TEMPLATES = [
    ("verify_email", "Email verification", 0,
     "Confirm your email for {{agency_name}}",
     "Hi {{first_name}},\n\nWelcome to {{agency_name}}! Please confirm your email address to finish setting up your account:\n\n[Confirm my email]({{verify_link}})\n\nThis link expires in 48 hours. If you did not create an account, you can ignore this email."),
    ("password_reset", "Password reset", 0,
     "Reset your {{agency_name}} password",
     "Hi {{first_name}},\n\nWe received a request to reset your password. Use the link below to choose a new one:\n\n[Reset my password]({{reset_link}})\n\nThis link expires in {{expires_hours}} hours. If you did not ask for this, you can ignore this email and your password will not change."),
    ("account_setup", "Staff account setup", 0,
     "Your {{agency_name}} account is ready",
     "Hi {{first_name}},\n\nAn account was created for you on the {{agency_name}} portal. Set your password with the link below:\n\n[Set my password]({{reset_link}})\n\nThis link expires in {{expires_hours}} hours."),
    ("account_claim", "Create account from guest booking", 0,
     "Finish creating your {{agency_name}} account",
     "Hi {{first_name}},\n\nYou can now see all your appointments, upload documents and get updates in one place. Choose a password to finish creating your account:\n\n[Create my account]({{reset_link}})\n\nThis link expires in {{expires_hours}} hours. If you did not ask for this, you can ignore this email."),
    ("appointment_requested", "New appointment request (to customer)", 0,
     "We received your appointment request",
     "Hi {{first_name}},\n\nThanks for requesting a consultation with {{agency_name}}. Here are the details:\n\n- **Date:** {{appointment_date}}\n- **Time:** {{appointment_time}}\n- **Type:** {{appointment_type}}\n\nA broker will review your request and send a confirmation shortly. You can check the status anytime in [your portal]({{portal_link}})."),
    ("staff_new_request", "New appointment request (to staff)", 0,
     "New appointment request: {{customer_name}}",
     "A new consultation was requested.\n\n- **Customer:** {{customer_name}} ({{customer_email}})\n- **Date:** {{appointment_date}} at {{appointment_time}}\n- **Type:** {{appointment_type}}\n- **Comments:** {{comments}}\n\n[Review the request]({{staff_link}})"),
    ("appointment_confirmed", "Appointment confirmation", 0,
     "Your appointment is confirmed for {{appointment_date}}",
     "Hi {{first_name}},\n\nYour consultation is **confirmed**.\n\n- **Date:** {{appointment_date}}\n- **Time:** {{appointment_time}}\n- **Type:** {{appointment_type}}\n- **Broker:** {{broker_name}}\n- **Where:** {{location}}\n\n{{staff_message}}\n\nPlease upload any documents you have not sent yet in [your portal]({{portal_link}}). A calendar invite is attached."),
    ("appointment_reminder", "Appointment reminder", 1,
     "Reminder: your appointment on {{appointment_date}}",
     "Hi {{first_name}},\n\nThis is a friendly reminder of your consultation with {{agency_name}}.\n\n- **Date:** {{appointment_date}}\n- **Time:** {{appointment_time}}\n- **Type:** {{appointment_type}}\n- **Where:** {{location}}\n\nNeed to change it? Call us at {{agency_phone}} or visit [your portal]({{portal_link}})."),
    ("appointment_rescheduled", "Appointment rescheduled", 0,
     "Your appointment has been rescheduled",
     "Hi {{first_name}},\n\nYour consultation has been moved.\n\n- **Previous time:** {{old_appointment}}\n- **New date:** {{appointment_date}}\n- **New time:** {{appointment_time}}\n- **Type:** {{appointment_type}}\n\n{{staff_message}}\n\nIf the new time does not work for you, call us at {{agency_phone}}."),
    ("appointment_cancelled", "Appointment cancelled", 0,
     "Your appointment on {{appointment_date}} was cancelled",
     "Hi {{first_name}},\n\nYour consultation on {{appointment_date}} at {{appointment_time}} has been cancelled.\n\n{{staff_message}}\n\nYou can book a new time anytime in [your portal]({{portal_link}})."),
    ("appointment_rejected", "Appointment request declined", 0,
     "About your appointment request",
     "Hi {{first_name}},\n\nUnfortunately we can't accommodate your request for {{appointment_date}} at {{appointment_time}}.\n\n{{staff_message}}\n\nPlease [choose another time]({{portal_link}}) or call us at {{agency_phone}}."),
    ("missing_documents", "Missing document request", 1,
     "Documents needed for your health insurance application",
     "Hi {{first_name}},\n\nTo continue with your health insurance application, we still need the following documents:\n\n{{missing_documents}}\n\nYou can upload them securely in [your portal]({{portal_link}}). If you have any questions, call us at {{agency_phone}}.\n\nThank you,\n{{staff_name}}"),
    ("follow_up", "Follow-up", 1,
     "Following up on your consultation",
     "Hi {{first_name}},\n\nThank you for meeting with us. I wanted to follow up on our conversation and see if you have any questions about the plans we discussed.\n\nReply to this email or call {{agency_phone}} anytime.\n\nBest regards,\n{{staff_name}}\n{{agency_name}}"),
]


# Columns added after the first release. Existing databases get them on start-up.
COLUMN_MIGRATIONS = [
    ("users", "privacy_opt_out", "INTEGER NOT NULL DEFAULT 0"),   # opted out of sale/sharing/targeted ads (GPC or choices page)
    ("users", "privacy_opt_out_at", "TEXT"),
    ("users", "privacy_opt_out_source", "TEXT NOT NULL DEFAULT ''"),
    ("users", "is_guest", "INTEGER NOT NULL DEFAULT 0"),
    ("appointments", "manage_token", "TEXT"),
    ("documents", "appointment_id", "INTEGER REFERENCES appointments(id) ON DELETE SET NULL"),
    ("documents", "removed_at", "TEXT"),                    # hidden by the customer, kept for record retention
    ("appointments", "soa_products", "TEXT NOT NULL DEFAULT ''"),   # Medicare Scope of Appointment
    ("appointments", "soa_agreed_at", "TEXT"),
    ("appointments", "contact_consent", "TEXT NOT NULL DEFAULT ''"),
    ("users", "enrollment_status", "TEXT NOT NULL DEFAULT 'not_enrolled'"),
    ("users", "enrolled_at", "TEXT"),
    ("users", "dashboard_prefs", "TEXT NOT NULL DEFAULT ''"),   # JSON: hidden widgets, table density
    ("users", "enrolled_plan", "TEXT NOT NULL DEFAULT ''"),     # PLAN_CATALOG key of the plan they enrolled in
    ("appointments", "plan_key", "TEXT NOT NULL DEFAULT ''"),   # plan the customer asked about, if any
]
POST_MIGRATION_SQL = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_appt_manage_token ON appointments(manage_token)",
    "CREATE INDEX IF NOT EXISTS ix_users_enrollment ON users(role, enrollment_status)",
]


# Old default wording replaced only if the admin never changed it (compliance: no overstated claims).
CONTENT_FIXES = [
    ("home", '{"title": "Every major carrier", "text": "We compare plans side by side so you see the full picture."}',
     '{"title": "Several insurance companies", "text": "We compare plans from the insurance companies we work with, so you can see your options side by side."}'),
    # Single carrier (MetroPlusHealth): generic multi-carrier wording replaced only where never edited
    ('home',
     '"Compare plans from top carriers, get help with Marketplace, Medicaid, Medicare and employer coverage, and book a free consultation in minutes."',
     '"Free, friendly help choosing a health plan and enrolling: the Essential Plan, Marketplace plans, Child Health Plus, Medicaid and Medicare. Book a consultation in minutes."'),
    ('home',
     '[{"title": "Free expert guidance", "text": "Our licensed brokers are paid by carriers, so our help costs you nothing."}, {"title": "Several insurance companies", "text": "We compare plans from the insurance companies we work with, so you can see your options side by side."}, {"title": "Help all year", "text": "Claims, renewals, life changes: we stay with you after you enroll."}]',
     '[{"title": "Free expert guidance", "text": "Our licensed brokers are paid by carriers, so our help costs you nothing."}, {"title": "One health plan, known in depth", "text": "We are appointed with one New York health plan and know its plans well. We\'ll also tell you where to compare every plan available to you."}, {"title": "Help all year", "text": "Claims, renewals, life changes: we stay with you after you enroll."}]'),
    ('services',
     '"Whatever stage of life you are in, we will help you find the right plan."',
     '"We help New Yorkers check eligibility, choose a plan and enroll, and we stay with you after you enroll."'),
    ('services',
     '[{"title": "Individual & Family Plans", "text": "ACA Marketplace plans, subsidies and special enrollment periods."}, {"title": "Medicare", "text": "Medicare Advantage, Supplement (Medigap) and Part D prescription plans."}, {"title": "Medicaid & CHIP", "text": "Eligibility checks and application assistance for low-cost coverage."}, {"title": "Small Business Group Plans", "text": "Affordable group health, dental and vision for your employees."}, {"title": "Dental & Vision", "text": "Stand-alone dental and vision plans for individuals and families."}, {"title": "Short-Term & Supplemental", "text": "Accident, critical illness and short-term medical options."}]',
     '[{"title": "Check your eligibility", "text": "We look at your household, income and age to see which programs you may qualify for."}, {"title": "Choose a plan", "text": "We explain the plans we offer in plain language: costs, doctors, drug coverage and benefits."}, {"title": "Apply and enroll", "text": "We help you complete your application with NY State of Health or the plan and send your documents."}, {"title": "Medicare help", "text": "If you have Medicare, or Medicare and Medicaid, we explain the Medicare plans we offer."}, {"title": "Renewals and changes", "text": "We help you renew every year and update your coverage when your life changes."}, {"title": "Help after you enroll", "text": "ID cards, finding a doctor, billing questions: we help you get answers."}]'),
    ('faq',
     '[{"q": "Does it cost anything to work with a broker?", "a": "No. Brokers are paid by the insurance companies, and plan prices are the same whether you enroll with us or on your own."}, {"q": "When can I enroll in a plan?", "a": "Open Enrollment runs every fall. You may also qualify for a Special Enrollment Period after life events like moving, marriage, a new baby or losing other coverage."}, {"q": "What documents should I bring?", "a": "A government-issued ID, proof of income (pay stubs or a tax return), any current insurance cards and, if applicable, immigration documents. You can upload them securely in your portal."}, {"q": "Can I meet by phone or video?", "a": "Yes. When you book, choose in-person, phone call or video meeting."}]',
     '[{"q": "Does it cost anything to work with a broker?", "a": "No. We are paid by the insurance company when you enroll, and plan prices are the same whether you enroll with us or on your own."}, {"q": "Which insurance company do you work with?", "a": "We are appointed with one insurance company, named on our Services page and at the bottom of every page, so we only offer its plans. To compare plans from every company, contact NY State of Health at 1-855-355-5777 (nystateofhealth.ny.gov). For Medicare, visit Medicare.gov or call 1-800-MEDICARE."}, {"q": "When can I enroll in a plan?", "a": "Open Enrollment runs every fall. You may also qualify for a Special Enrollment Period after life events like moving, marriage, a new baby or losing other coverage."}, {"q": "What documents should I bring?", "a": "A government-issued ID, proof of income (pay stubs or a tax return), any current insurance cards and, if applicable, immigration documents. You can upload them securely in your portal."}, {"q": "Can I meet by phone or video?", "a": "Yes. When you book, choose in-person, phone call or video meeting."}]'),
    ('privacy',
     'We are paid by the insurance companies whose plans you enroll in.',
     'We are paid by the insurance company whose plan you enroll in.'),
    ('privacy',
     'Ask us at any time which insurance companies we represent and how we are paid.',
     'Ask us at any time which insurance company we represent and how we are paid.'),
    ('booking',
     'so we can prepare quotes in advance.',
     'so we can check your eligibility before we meet.'),
    # Marketing review (Dec 2026): no unprovable claims, accurate enrollment periods, neutral agency description
    ('home',
     '{"title": "Free expert guidance", "text": "Our licensed brokers are paid by carriers, so our help costs you nothing."}',
     '{"title": "Free help from licensed agents", "text": "We are paid by the insurance company when you enroll, so our help costs you nothing. We never charge an enrollment fee."}'),
    ('home',
     '{"title": "One health plan, known in depth", "text": "We are appointed with one New York health plan and know its plans well. We\'ll also tell you where to compare every plan available to you."}',
     '{"title": "One health plan, known in depth", "text": "We are appointed with one New York health plan and know its plans well. We\'ll also tell you how to compare plans from other insurance companies."}'),
    ('home',
     '- **Enroll** with a broker who explains every option in plain language.',
     '- **Enroll** with a licensed agent who explains your options in plain language.'),
    ('about',
     'We are a family-owned, independent health insurance brokerage serving our community for over 15 years.',
     'We are an independent, licensed health insurance agency that helps New Yorkers apply for and enroll in health coverage.'),
    ('about',
     'Our team helps individuals, families, seniors and small businesses find coverage that fits their health needs and budget.',
     'Our team helps individuals, families and people with Medicare understand their options and enroll.'),
    ('about',
     '- Honest advice with no pressure',
     '- Honest, plain-language answers with no pressure'),
    ('about',
     '- Service in English and Spanish',
     '- Ask us which languages we can help you in'),
    ('about',
     '- Support long after you enroll',
     '- Support after you enroll'),
    ('services',
     '{"title": "Apply and enroll", "text": "We help you complete your application with NY State of Health or the plan and send your documents."}',
     '{"title": "Apply and enroll", "text": "We help you complete your application with the state marketplace or the plan and send your documents."}'),
    ('faq',
     '{"q": "Which insurance company do you work with?", "a": "We are appointed with one insurance company, named on our Services page and at the bottom of every page, so we only offer its plans. To compare plans from every company, contact NY State of Health at 1-855-355-5777 (nystateofhealth.ny.gov). For Medicare, visit Medicare.gov or call 1-800-MEDICARE."}',
     '{"q": "Which insurance company do you work with?", "a": "We are appointed with one insurance company, named on our Services page and at the bottom of every page, so we only offer its plans. To compare plans from other insurance companies, contact NY State of Health, the New York State health plan marketplace, at 1-855-355-5777. For Medicare, visit Medicare.gov or call 1-800-MEDICARE. We are not connected with either program."}'),
    ('faq',
     '{"q": "When can I enroll in a plan?", "a": "Open Enrollment runs every fall. You may also qualify for a Special Enrollment Period after life events like moving, marriage, a new baby or losing other coverage."}',
     '{"q": "When can I enroll in a plan?", "a": "It depends on the plan. If you qualify, you can apply for Medicaid, Child Health Plus or the Essential Plan at any time of year. Marketplace plans and Medicare plans have yearly enrollment periods; outside them you may qualify for a Special Enrollment Period after events like moving, marriage, a new baby or losing other coverage. Ask us about your situation."}'),
    ('faq',
     '{"q": "What documents should I bring?", "a": "A government-issued ID, proof of income (pay stubs or a tax return), any current insurance cards and, if applicable, immigration documents. You can upload them securely in your portal."}',
     '{"q": "What documents should I bring?", "a": "A government-issued ID, proof of your New York address, proof of income (pay stubs or a tax return), any current insurance cards and, if applicable, immigration documents. You can upload them securely in your portal."}'),
    # Any leftover multi-carrier card, even if other cards were edited
    ('home',
     '{"title": "Several insurance companies", "text": "We compare plans from the insurance companies we work with, so you can see your options side by side."}',
     '{"title": "One health plan, known in depth", "text": "We are appointed with one New York health plan and know its plans well. We\'ll also tell you how to compare plans from other insurance companies."}'),
]


# Old default setting values replaced only if the admin never changed them.
SETTING_FIXES = [
    ("agency_name", "Harbor Health Insurance Brokers", "B2bhealth Insurance Brokers"),
    ("tagline", "Clear answers. The right coverage. No pressure.", "Clear answers. Honest help. No pressure."),
    ("footer_text", "We are an independent brokerage. Our help is free to you; we are paid by the insurance carriers.",
     "We are an independent insurance agency. Our help is free to you; we are paid by the insurance company when you enroll."),
]


def migrate(conn):
    for table, column, ddl in COLUMN_MIGRATIONS:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    for sql in POST_MIGRATION_SQL:
        conn.execute(sql)
    for slug, old, new in CONTENT_FIXES:
        row = conn.execute("SELECT content FROM pages WHERE slug=?", (slug,)).fetchone()
        if row and old in row[0]:
            conn.execute("UPDATE pages SET content=? WHERE slug=?", (row[0].replace(old, new), slug))
    for key, old, new in SETTING_FIXES:
        cur = conn.execute("UPDATE settings SET value=? WHERE key=? AND value=?", (json.dumps(new), key, json.dumps(old)))
        if cur.rowcount and key in ("agency_name", "tagline", "footer_text"):
            # public text changed: the compliance contact should review it again
            conn.execute("INSERT INTO marketing_reviews(item, needs_review, changed_at, changed_by) VALUES ('branding', 1, ?, 'system')"
                         " ON CONFLICT(item) DO UPDATE SET needs_review=1, changed_at=excluded.changed_at, changed_by='system'",
                         (utcnow_str(),))


def init_db(app):
    conn = connect(app.config["DATABASE"])
    try:
        conn.executescript(SCHEMA)
        migrate(conn)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, json.dumps(value)))
        for slug, page in DEFAULT_PAGES.items():
            conn.execute(
                "INSERT OR IGNORE INTO pages(slug, title, content, updated_at) VALUES (?, ?, ?, ?)",
                (slug, page["title"], json.dumps(page["content"]), utcnow_str()),
            )
        for key, name, staff_can_send, subject, body in DEFAULT_EMAIL_TEMPLATES:
            conn.execute(
                "INSERT OR IGNORE INTO email_templates(key, name, subject, body, staff_can_send, updated_at) VALUES (?,?,?,?,?,?)",
                (key, name, subject, body, staff_can_send, utcnow_str()),
            )
        conn.commit()
    finally:
        conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)
    init_db(app)
