"""Google Calendar and Microsoft Outlook (Graph) integration.

Each broker connects their own calendar once (OAuth 2.0). When an appointment is
approved, an event is created on every calendar the assigned broker connected;
rescheduling updates it and cancelling deletes it.
"""
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from flask import current_app

from .core import APPT_TYPES, DB_FMT, audit, full_name, get_settings, parse_utc
from .db import execute, query, utcnow_str

PROVIDERS = {
    "google": {
        "name": "Google Calendar",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scope": "openid email https://www.googleapis.com/auth/calendar.events",
    },
    "microsoft": {
        "name": "Microsoft Outlook Calendar",
        "auth_url": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        "scope": "offline_access openid email User.Read Calendars.ReadWrite",
    },
}


class CalendarError(Exception):
    pass


def _creds(provider):
    cfg = current_app.config
    if provider == "google":
        return cfg["GOOGLE_CLIENT_ID"], cfg["GOOGLE_CLIENT_SECRET"]
    return cfg["MS_CLIENT_ID"], cfg["MS_CLIENT_SECRET"]


def is_configured(provider):
    cid, secret = _creds(provider)
    return bool(cid and secret)


def redirect_uri(provider):
    return f"{current_app.config['PUBLIC_BASE_URL']}/staff/calendar/callback/{provider}"


def _url(template):
    return template.format(tenant=current_app.config["MS_TENANT"])


def authorization_url(provider, state):
    cid, _ = _creds(provider)
    p = PROVIDERS[provider]
    params = {
        "client_id": cid,
        "redirect_uri": redirect_uri(provider),
        "response_type": "code",
        "scope": p["scope"],
        "state": state,
    }
    if provider == "google":
        params.update(access_type="offline", prompt="consent", include_granted_scopes="true")
    else:
        params.update(response_mode="query", prompt="select_account")
    return _url(p["auth_url"]) + "?" + urllib.parse.urlencode(params)


def _http(method, url, data=None, headers=None, form=False):
    headers = dict(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="ignore")[:400]
        raise CalendarError(f"{exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise CalendarError(str(exc.reason)) from exc


def _expiry(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=int(seconds or 3600) - 60)).strftime(DB_FMT)


def exchange_code(provider, code, user_id):
    cid, secret = _creds(provider)
    tokens = _http("POST", _url(PROVIDERS[provider]["token_url"]), {
        "client_id": cid, "client_secret": secret, "code": code,
        "redirect_uri": redirect_uri(provider), "grant_type": "authorization_code",
        "scope": PROVIDERS[provider]["scope"],
    }, form=True)
    access = tokens.get("access_token")
    if not access:
        raise CalendarError("No access token returned")
    account = ""
    try:
        if provider == "google":
            info = _http("GET", "https://openidconnect.googleapis.com/v1/userinfo",
                         headers={"Authorization": f"Bearer {access}"})
            account = info.get("email", "")
        else:
            info = _http("GET", "https://graph.microsoft.com/v1.0/me",
                         headers={"Authorization": f"Bearer {access}"})
            account = info.get("mail") or info.get("userPrincipalName", "")
    except CalendarError:
        pass
    existing = query("SELECT refresh_token FROM calendar_connections WHERE user_id=? AND provider=?",
                     (user_id, provider), one=True)
    refresh = tokens.get("refresh_token") or (existing["refresh_token"] if existing else "")
    execute(
        "INSERT INTO calendar_connections(user_id, provider, account_email, access_token, refresh_token, expires_at, created_at)"
        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(user_id, provider) DO UPDATE SET account_email=excluded.account_email,"
        " access_token=excluded.access_token, refresh_token=excluded.refresh_token, expires_at=excluded.expires_at",
        (user_id, provider, account, access, refresh, _expiry(tokens.get("expires_in")), utcnow_str()),
    )
    return account


def _access_token(conn_row):
    if conn_row["expires_at"] > utcnow_str():
        return conn_row["access_token"]
    if not conn_row["refresh_token"]:
        raise CalendarError("Calendar connection expired; please reconnect")
    cid, secret = _creds(conn_row["provider"])
    tokens = _http("POST", _url(PROVIDERS[conn_row["provider"]]["token_url"]), {
        "client_id": cid, "client_secret": secret, "refresh_token": conn_row["refresh_token"],
        "grant_type": "refresh_token",
    }, form=True)
    access = tokens["access_token"]
    execute("UPDATE calendar_connections SET access_token=?, refresh_token=?, expires_at=? WHERE id=?",
            (access, tokens.get("refresh_token") or conn_row["refresh_token"],
             _expiry(tokens.get("expires_in")), conn_row["id"]))
    return access


def _event_body(provider, appt):
    customer = query("SELECT * FROM users WHERE id=?", (appt["customer_id"],), one=True)
    s = get_settings()
    kind = APPT_TYPES.get(appt["appt_type"], appt["appt_type"])
    title = f"{kind} consultation: {full_name(customer)}"
    desc_lines = [
        f"Customer: {full_name(customer)}",
        f"Email: {customer['email']}",
        f"Phone: {customer['phone'] or '-'}",
        f"Type: {kind}",
        f"Topic: {appt['topic'] or '-'}",
        f"Comments: {appt['customer_comments'] or '-'}",
        *([f"MEDICARE SCOPE OF APPOINTMENT (discuss only these): {appt['soa_products']}"] if appt["soa_products"] else []),
        f"Portal: {current_app.config['PUBLIC_BASE_URL']}/staff/appointments/{appt['id']}",
    ]
    if appt["appt_type"] == "in_person":
        location = appt["location"] or s.get("office_location", "")
    elif appt["appt_type"] == "video":
        location = appt["meeting_link"] or "Video meeting"
    else:
        location = f"Phone: {customer['phone']}"
    start = parse_utc(appt["start_at"])
    end = parse_utc(appt["end_at"])
    if provider == "google":
        return {
            "summary": title, "description": "\n".join(desc_lines), "location": location,
            "start": {"dateTime": start.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end.isoformat(), "timeZone": "UTC"},
            "reminders": {"useDefault": True},
        }
    return {
        "subject": title,
        "body": {"contentType": "text", "content": "\n".join(desc_lines)},
        "location": {"displayName": location},
        "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
        "end": {"dateTime": end.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
    }


def _call(provider, token, method, event_id=None, body=None):
    headers = {"Authorization": f"Bearer {token}"}
    if provider == "google":
        base = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
    else:
        base = "https://graph.microsoft.com/v1.0/me/events"
    url = base + (f"/{urllib.parse.quote(event_id)}" if event_id else "")
    return _http(method, url, body, headers=headers)


def sync_appointment(appt_id, action):
    """action: 'upsert' (approve / reschedule) or 'delete' (cancel / reject).

    Never raises: calendar problems are logged and must not block the workflow.
    """
    appt = query("SELECT * FROM appointments WHERE id=?", (appt_id,), one=True)
    if not appt or not appt["broker_id"]:
        return []
    results = []
    for conn_row in query("SELECT * FROM calendar_connections WHERE user_id=?", (appt["broker_id"],)):
        provider = conn_row["provider"]
        column = "google_event_id" if provider == "google" else "ms_event_id"
        event_id = appt[column]
        try:
            if not is_configured(provider):
                raise CalendarError("integration not configured")
            token = _access_token(conn_row)
            if action == "delete":
                if event_id:
                    _call(provider, token, "DELETE", event_id)
                    execute(f"UPDATE appointments SET {column}=NULL WHERE id=?", (appt_id,))
                    audit("calendar_event_deleted", "appointment",
                          f"Appointment #{appt_id} removed from {PROVIDERS[provider]['name']}")
            else:
                body = _event_body(provider, appt)
                if event_id:
                    _call(provider, token, "PATCH", event_id, body)
                    audit("calendar_event_updated", "appointment",
                          f"Appointment #{appt_id} updated on {PROVIDERS[provider]['name']}")
                else:
                    created = _call(provider, token, "POST", None, body)
                    execute(f"UPDATE appointments SET {column}=? WHERE id=?", (created.get("id"), appt_id))
                    audit("calendar_event_created", "appointment",
                          f"Appointment #{appt_id} added to {PROVIDERS[provider]['name']}")
            results.append((provider, True, ""))
        except Exception as exc:
            audit("calendar_sync_failed", "appointment",
                  f"Appointment #{appt_id} on {PROVIDERS[provider]['name']}: {exc}")
            results.append((provider, False, str(exc)))
    return results
