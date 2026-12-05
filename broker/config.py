"""Application configuration, read from environment variables.

Every setting has a safe development default so the app runs with no setup.
See .env.example for the full list used in production.
"""
import os
from datetime import timedelta

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "instance")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or "dev-only-insecure-key-change-me"

    # Storage. Point DATA_DIR at a persistent disk in production.
    DATA_DIR = DATA_DIR
    DATABASE = os.environ.get("DATABASE_PATH") or os.path.join(DATA_DIR, "broker.db")
    UPLOAD_DIR = os.path.join(DATA_DIR, "documents")   # private customer documents
    MEDIA_DIR = os.path.join(DATA_DIR, "media")        # public CMS images / logo
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", "15")) * 1024 * 1024

    # Sessions
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = env_bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(os.environ.get("SESSION_HOURS", "8")))
    # Sign people out after this many minutes without activity (by role)
    IDLE_MINUTES = {
        "customer": int(os.environ.get("IDLE_MINUTES_CUSTOMER", "30")),
        "staff": int(os.environ.get("IDLE_MINUTES_STAFF", "30")),
        "admin": int(os.environ.get("IDLE_MINUTES_ADMIN", "60")),
    }

    # Public URL used in emails and OAuth redirects, e.g. https://portal.myagency.com
    # On Render, RENDER_EXTERNAL_URL is provided automatically.
    PUBLIC_BASE_URL = (os.environ.get("PUBLIC_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
                       or "http://localhost:5000").rstrip("/")
    # Number of reverse proxies in front of the app (Render/Heroku/Nginx = 1).
    # Needed so audit logs record the real client IP address.
    PROXY_COUNT = int(os.environ.get("PROXY_COUNT", "0"))

    # Email. MAIL_MODE=smtp sends real email; MAIL_MODE=console only logs it.
    MAIL_MODE = os.environ.get("MAIL_MODE", "console").lower()
    MAIL_FROM = os.environ.get("MAIL_FROM", "Health Insurance Broker <no-reply@example.com>")
    MAIL_ASYNC = env_bool("MAIL_ASYNC", True)
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_STARTTLS = env_bool("SMTP_STARTTLS", True)
    SMTP_SSL = env_bool("SMTP_SSL", False)

    # Calendar integrations (OAuth apps you register with Google / Microsoft)
    GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    MS_CLIENT_ID = os.environ.get("MS_CLIENT_ID", "")
    MS_CLIENT_SECRET = os.environ.get("MS_CLIENT_SECRET", "")
    MS_TENANT = os.environ.get("MS_TENANT", "common")

    # Background job that sends 24-hour reminders
    ENABLE_SCHEDULER = env_bool("ENABLE_SCHEDULER", True)
    REMINDER_INTERVAL_SECONDS = int(os.environ.get("REMINDER_INTERVAL_SECONDS", "300"))

    # First administrator, created automatically on first start if both are set
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

    # Backups. BACKUP_DIR defaults to DATA_DIR/backups. BACKUP_CRON_TOKEN enables /api/backups/cron.
    BACKUP_DIR = os.environ.get("BACKUP_DIR", "")
    BACKUP_CRON_TOKEN = os.environ.get("BACKUP_CRON_TOKEN", "")
    BACKUP_MAX_UPLOAD_MB = int(os.environ.get("BACKUP_MAX_UPLOAD_MB", "2048"))

    # Login protection
    LOGIN_MAX_ATTEMPTS = int(os.environ.get("LOGIN_MAX_ATTEMPTS", "5"))
    LOGIN_LOCK_MINUTES = int(os.environ.get("LOGIN_LOCK_MINUTES", "15"))

    TESTING = False
