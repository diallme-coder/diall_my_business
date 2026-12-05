# Access-control audit — routes, roles and object access

**Date:** 2026-12-04 · **Scope:** every route in `broker/` (56 routes) · **Method:** code review of each handler, plus automated requests to every route as an anonymous visitor, a customer, a staff member with no permissions, staff with each permission, and an admin. Every finding was proven with a working exploit first, then re-tested after the fix (`tests/test_security.py`).

All protection is enforced on the server. Menus that hide links are only cosmetic; every check below runs in Python before any data is read or changed.

## How access is enforced now

| Layer | Where | What it does |
|---|---|---|
| Session load | `security.load_current_user` (before every request) | Loads the user. Disabled accounts and changed passwords end the session immediately (`session_version`). |
| CSRF | `security.check_csrf` (before every request) | Every POST must carry the session's token. |
| **Global route guard (new)** | `security.enforce_route_policy` (before every request) | **Default deny:** a route with no declared access policy returns 403. **Area rule:** anything under `/staff/` or `/admin/` requires a signed-in staff or admin user, whatever the view decorator says. |
| **Start-up check (new)** | `create_app` → `security.unguarded_endpoints` | The app refuses to start if any route lacks an access policy, so a forgotten decorator can't ship. |
| Per-route decorators | `@public`, `@login_required`, `@role_required(...)`, `@perm_required(...)` | Declare the policy. `perm_required` now accepts several permissions, all of which are required. |
| Object checks | inside handlers | Customers only reach rows where `customer_id = their id`. Documents check owner or `documents` permission. Guest pages are keyed by a 32-character random token. |

## Route table

✅ = protected correctly · 🔧 = was vulnerable, fixed in this audit · ℹ️ = public by design

| Route | Methods | Access (server-enforced) | Object / IDOR check | Status |
|---|---|---|---|---|
| `/`, `/about`, `/services`, `/faq`, `/contact` | GET | Public | — | ℹ️ |
| `/healthz` | GET | Public | Returns only `{"status":"ok"}` | ℹ️ |
| `/media/<filename>` | GET | Public (CMS images and logo only) | `safe_join`, no sub-folders. SVG sent with a sandbox CSP. Customer files are stored elsewhere. | ℹ️ |
| `/api/slots` | GET | Public | Returns only free time slots, no names | ℹ️ |
| `/book` | GET, POST | Public (guest booking can be switched off) | Honeypot, 5 per hour per IP, 3 active per email; an email with an account must sign in | ✅ |
| `/appointment/<token>` | GET, POST | Holder of the private link | Token lookup. Account holders are sent to their portal. **Shows only this booking's data** | 🔧 H2 |
| `/login`, `/register`, `/forgot-password` | GET, POST | Public | Lockout after 5 failures. Forgot-password gives the same answer for any email. Registering a guest email requires proving ownership of that email. | ✅ |
| `/logout` | POST | Public (CSRF-protected) | — | ✅ |
| `/reset-password/<token>`, `/verify-email/<token>` | GET, POST | Holder of the one-time token | Hashed token, single use, expires | ✅ |
| `/verify-email` | GET, POST | Signed in | Own account only | ✅ |
| `/account`, `/account/password` | GET, POST | Signed in | Own row only; field allow-list (no mass assignment) | ✅ |
| `/notifications`, `/notifications/<nid>` | GET, POST | Signed in | `WHERE user_id = me` | ✅ |
| `/portal/` | GET | Customer | Own rows | ✅ |
| `/portal/book`, `/portal/documents` | GET, POST | Customer with verified email | Own rows | ✅ |
| `/portal/appointments`, `/portal/appointments/<id>` | GET | Customer | `customer_id = me`, otherwise 404 | ✅ |
| `/portal/appointments/<id>/cancel` | POST | Customer | `customer_id = me`, otherwise 404 | ✅ |
| `/portal/appointments/<id>/calendar.ics` | GET | Customer | `customer_id = me`, otherwise 404 | ✅ |
| `/portal/documents/<id>/delete` | POST | Customer | `customer_id = me`, otherwise 404 | ✅ |
| `/portal/documents/<id>/file` | GET | Owning customer, or staff with `documents` | Owner check; staff views are audit-logged | ✅ |
| `/portal/api/slots` | GET | Signed in | Free slots only | ✅ |
| `/staff/` | GET | Staff or admin | **Customer data only with the `appointments` / `customers` permissions** | 🔧 M2 |
| `/staff/appointments`, `/staff/appointments/<id>` | GET | `appointments` | Own and unassigned only (all with `all_appointments` or admin); others 404. Documents shown only with `documents`. | ✅ |
| `/staff/appointments/<id>/action` | POST | `appointments` | **Assigned broker must be an active broker** | 🔧 M1 |
| `/staff/customers`, `/staff/customers/<cid>` | GET, POST | `customers` (upload also needs `documents`; invite also needs `email`) | Customers only (`role='customer'`) | ✅ |
| `/staff/customers/<cid>/email` | GET, POST | **`customers` and `email`** | **Only templates marked "staff can send"** | 🔧 L2, L3 |
| `/staff/calendar` and `/connect`, `/disconnect`, `/callback` | GET, POST | Staff or admin | Own connections only. OAuth `state` checked. | ✅ |
| `/admin/users`, `/admin/users/new`, `/admin/users/<uid>` | GET, POST | `users` | Staff with `users` can only list, create and edit **customers**. Only admins manage staff and admins. Admins can't demote or disable themselves. | ✅ |
| `/admin/audit` | GET | `audit` | — | ✅ |
| `/admin/audit/export.csv` | GET | `audit` | **Formula-safe cells** | 🔧 L1 |
| `/admin/emails`, `/admin/emails/<eid>` | GET | `audit` | **One-time links hidden** | 🔧 H1 |
| `/admin/website`, `/admin/website/<slug>`, `/admin/branding` | GET, POST | `cms` | Slug allow-list; images type-checked; SVG scripts refused | ✅ |
| `/admin/settings`, `/admin/email-templates`, `/admin/email-templates/<key>` | GET, POST | Admin only | — | ✅ |

## Vulnerabilities found and fixed

### H1 — High: staff with "View audit log" could take over the administrator account
- **Where:** `broker/emails.py` `send_email()` stored each full email body. `broker/views/admin.py` `email_view()` and `templates/admin/email_view.html` displayed it.
- **Exploit (reproduced):** a staff member with only the `audit` permission submits "Forgot password" for the admin's email, then opens **Email log** and reads the password-reset link. They set a new admin password and get full admin access. The same worked for verification and account-setup links.
- **Fix:** one-time links (`/reset-password/…`, `/verify-email/…`) are delivered to the recipient but replaced with `[hidden-one-time-link]` before the email is stored (`redact_secret_links`). Test: `test_email_log_never_shows_one_time_links`.

### H2 — High: booking as a guest with someone else's email revealed their data (IDOR)
- **Where:** `broker/views/public.py` `manage_appointment()` and `templates/public/manage.html`.
- **Exploit (reproduced):** guest bookings with an already-used guest email attach to the same customer record. The attacker's new private page then showed the victim's stored name, phone number and **all of the victim's uploaded document names** (for example an immigration file).
- **Fix:** a private page shows only the email that was typed, only documents uploaded through **that** link (new `documents.appointment_id` column, added to existing databases on start-up), and no stored phone number. Test: `test_guest_page_shows_only_this_booking`.

### M1 — Medium: appointments could be assigned to any user ID
- **Where:** `broker/views/staff.py` `appointment_action()` and `broker/appointments.py` `approve()` / `reschedule()`.
- **Exploit (reproduced):** posting `broker_id=<a customer's id>` assigned the appointment to that customer, who then got a notification containing another customer's name and appointment time.
- **Fix:** `validate_broker()` accepts only active staff with the `appointments` permission, or admins. Test: `test_only_eligible_brokers_can_be_assigned`.

### M2 — Medium: the staff dashboard showed customer data to every staff account
- **Where:** `broker/views/staff.py` `dashboard()` and `templates/staff/dashboard.html`.
- **Exploit (reproduced):** a staff account with only "Edit website content" saw customer names, emails, pending requests and customer activity.
- **Fix:** each dashboard section is filled only when the user holds the matching permission. Test: `test_dashboard_hides_customer_data_without_permission`.

### L1 — Low: CSV formula injection in the audit export
- **Where:** `broker/views/admin.py` `audit_export()`.
- **Exploit (reproduced):** typing `=HYPERLINK(...)` as the email on the login page stored it as the username of a failed login. In the exported CSV it became a live formula in Excel.
- **Fix:** `csv_safe()` prefixes cells that start with `= + - @` or a tab. Test: `test_csv_export_neutralises_formulas`.

### L2 — Low: staff could load security email templates into the compose screen
- **Where:** `broker/views/staff.py` `email_customer()`, which used `?template=<any key>`.
- **Fix:** only templates marked "staff can send" are accepted. Test: `test_staff_email_rules`.

### L3 — Low: email-only staff could see customer file details
- **Where:** `broker/views/staff.py` `email_customer()`, which needed only `email`.
- **Fix:** it now requires `customers` **and** `email`. Test: `test_staff_email_rules`.

## Guard code (as implemented in `broker/security.py`)

```python
STAFF_ROLES = ("staff", "admin")
PROTECTED_PREFIXES = {"/staff/": STAFF_ROLES, "/admin/": STAFF_ROLES}

def public(view):                      # opt-in: reachable without signing in
    view.access_policy = "public"
    return view

def enforce_route_policy():            # registered with app.before_request
    endpoint = request.endpoint
    if endpoint is None or endpoint == "static":
        return None
    view = current_app.view_functions.get(endpoint)
    if getattr(view, "access_policy", None) is None:
        abort(403)                     # default deny: undeclared routes are refused
    for prefix, roles in PROTECTED_PREFIXES.items():
        if request.path.startswith(prefix):
            if not g.get("user"):
                return redirect(url_for("auth.login", next=request.full_path))
            if g.user["role"] not in roles:
                abort(403)

def perm_required(*perms):             # every listed permission is required
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in STAFF_ROLES or not all(has_perm(p) for p in perms):
                abort(403)
            return view(*args, **kwargs)
        wrapped.access_policy = "perm:" + ",".join(perms)
        return wrapped
    return decorator

# in create_app(): refuse to start if any route forgot its policy
missing = security.unguarded_endpoints(app)
if missing:
    raise RuntimeError("Routes without an access policy: " + ", ".join(missing))
```

**Rule for new routes:** every view needs one of `@public`, `@login_required`, `@role_required(...)` or `@perm_required(...)`. Any handler that takes an ID must filter by the current user (customers) or check the permission that covers that record (staff).

## Follow-up hardening (done after the audit)
- **Brokers see only their own appointments.** Staff with `appointments` see and act on appointments assigned to them, plus unassigned requests so new bookings still get picked up, and can assign only themselves. Another broker's appointment returns 404, even when the URL is typed directly. Admins, and staff with the new **`all_appointments`** permission ("See & manage all brokers' appointments"), see everything and can reassign. Cancellation alerts go only to the assigned broker, admins and `all_appointments` staff. Tests: `test_brokers_limited_to_own_appointments`, `test_all_appointments_permission_sees_everything`, `test_cancel_notifies_only_assigned_broker`.
- **Guest private links expire** a set number of days after the appointment (default 30; **Booking & settings**). An expired link shows an "expired" page (HTTP 410) and refuses uploads and cancellations. Emails no longer point to expired links. Test: `test_guest_link_expires_after_appointment`.

## Defensive review, round 2 (2026-12-04)
A code review plus tests against a local copy running production settings. No attack traffic was sent to the live site.

| # | Severity | Finding | Fix |
|---|---|---|---|
| R1 | Medium | The staff video-meeting link accepted any URL scheme and was shown to customers as a link, so a script URL could run in the customer's browser. | Only `https://` links are accepted (`appointments.safe_meeting_link`); templates render links through the `safe_url` filter. Test: `test_meeting_link_must_be_https`. |
| R2 | Medium | No Content-Security-Policy, HSTS or Permissions-Policy headers; inline `onchange` handlers prevented a strict CSP. | CSP (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'self'`, `form-action` limited to this site plus the Google/Microsoft sign-in pages), HSTS over HTTPS, and Permissions-Policy are added in `broker/__init__.py`. Inline handlers were replaced with `data-autosubmit`. Real-browser check: zero CSP violations. Tests: `test_security_headers_present`, `test_no_inline_javascript_in_templates`. |
| R3 | Medium | Sign-in lockout was per email across all IPs, so anyone could keep the admin locked out. | Lockout is now per email **and** connection (5), per connection (20) and per email from everywhere (50), in `security.login_locked`. Test: `test_stranger_cannot_lock_out_the_owner`. |
| R4 | Medium | No rate limits on forgot-password, sign-up or resend-verification (inbox flooding, exhausting the Gmail sending quota). | Forgot-password: 5/hour per IP and 3/hour per email, with the same answer either way. Sign-up: 5/hour per IP. Resend verification: 3/hour per account (`security.too_many`). Tests: `test_forgot_password_is_rate_limited`, `test_resend_verification_is_rate_limited`. |
| R5 | Low | Changing a password left earlier reset links working. | `security.end_pending_tokens` runs after every password change, reset and admin temporary password. Test: `test_password_change_cancels_old_reset_links`. |

Reviewed and accepted: registration and guest booking reveal whether an email already has an account (a usability trade-off; rate limits slow guessing). Opening a notification marks it read with a GET request (harmless). Admin-uploaded SVG images are served with a sandbox CSP.

**Recommended next steps (not code):** turn on two-step sign-in for your Render, GitHub and Gmail accounts; add two-step sign-in for staff in this app; keep Render's automatic disk snapshots and test a restore; consider an independent penetration test by a licensed firm before handling large volumes of customer data.

## By design (reviewed, not changed)
- Staff with `documents` can open any customer's documents. Every view is written to the audit log.
- Staff with `customers` can view any customer's profile, which is needed to answer calls.
- Staff with `users` can reset customer passwords and change customer emails. Grant it only to trusted staff.
- Public pages, `/api/slots` and `/media/*` contain no customer data.

## Re-running the checks
```bash
python -m pytest -q        # 59 tests; tests/test_security.py covers everything above
```
`test_staff_and_admin_areas_reject_visitors_and_customers` and `test_staff_permissions_enforced_per_route` request **every** `/staff/` and `/admin/` route automatically, so new routes are covered without writing new tests.


## Update: inactivity timeout (Dec 2026)
Sessions now end after inactivity: 30 minutes for customers and staff, 60 minutes for administrators (configurable). Enforced on the server for every request; background polling does not extend a session; a POST after timeout redirects to sign-in instead of saving; timeouts are audited. The page warns 2 minutes before and keeps the session alive while the person is actually typing, clicking or scrolling.
