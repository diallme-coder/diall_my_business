"""Background job that sends 24-hour appointment reminders.

Runs inside the web process every REMINDER_INTERVAL_SECONDS. Reminders are
claimed atomically, so several workers never send duplicates. You can also run
`flask --app wsgi send-reminders` from cron instead (set ENABLE_SCHEDULER=0).
"""
import os
import threading
import time

_started = False
_lock = threading.Lock()


def run_once(app):
    from .appointments import send_due_reminders
    with app.app_context():
        try:
            sent = send_due_reminders()
        except Exception as exc:  # keep the loop alive
            app.logger.exception("Reminder job failed: %s", exc)
            sent = 0
        try:
            run_backup_if_due()
        except Exception as exc:
            app.logger.exception("Scheduled backup failed: %s", exc)
        return sent


def run_backup_if_due():
    """Daily automatic backup at the time set in Admin → Backups (agency time zone)."""
    from datetime import datetime, timezone
    from . import backup as bk
    from .core import agency_tz, get_settings
    settings = get_settings()
    now = datetime.now(timezone.utc).astimezone(agency_tz())
    if not bk.scheduled_backup_due(now, settings):
        return None
    if not bk.claim_scheduled_run(now.date().isoformat()):
        return None        # another worker already took today's run
    from .views.backups import run_and_report
    return run_and_report("scheduler")


def _loop(app):
    interval = app.config["REMINDER_INTERVAL_SECONDS"]
    time.sleep(10)
    while True:
        run_once(app)
        time.sleep(interval)


def init_scheduler(app):
    global _started
    if not app.config["ENABLE_SCHEDULER"] or app.config.get("TESTING"):
        return
    # With the Flask dev reloader, only start in the child process that serves requests.
    if app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, args=(app,), daemon=True, name="reminder-scheduler").start()
