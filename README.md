# Health Insurance Broker Portal

A web application for a health insurance brokerage. It manages appointments, customer information, document collection and communications, with three roles:

| Role | What they can do |
|---|---|
| **Customer** | Book **with or without an account**. Guests get a private link by email to view, cancel or send documents, and can create an account later with the same email. Account holders can register, verify email, reset password, edit profile, book consultations (in-person / phone / video), upload documents, see upcoming appointments and history, and get notifications |
| **Broker / Staff** | Customer enrollment tracking (Not Enrolled / Processing / Enrolled with enrollment date, filter pills with counts, history in the audit log). Dashboard (today, upcoming, pending requests, customer activity), approve / decline / reschedule / complete appointments, consultation notes, customer files and documents, customer notes, email customers with templates, connect Google or Outlook calendar |
| **Administrator** | Everything above, plus create staff accounts, manage customers, disable users, reset passwords, assign permissions, audit log, email log, website editor (CMS), logo / colors / 4 themes, email templates, booking hours |

Built with **Python 3.11+, Flask and SQLite**. The only libraries are Flask, gunicorn, tzdata and python-dotenv.

---

## Run it on your computer

```bash
git clone https://github.com/diallme-coder/diall_my_business.git
cd diall_my_business
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # Windows: copy .env.example .env
```

Edit `.env`: set `SECRET_KEY`, `ADMIN_EMAIL` and `ADMIN_PASSWORD`. Then:

```bash
python wsgi.py
```

Open http://localhost:5000 and sign in with your admin email.

**Want sample data?** Run `flask --app wsgi seed-demo`. It creates these accounts, all with the password `Demo12345!`:
`admin@demo.test`, `broker@demo.test`, `broker2@demo.test`, `maria@demo.test`, `james@demo.test` and `sophie@demo.test`. It also creates sample appointments.

With `MAIL_MODE=console`, emails are not sent. They are printed in the terminal and shown in **Admin → Email log**, so you can test the full flow (including the verification link) without an email account.

### Tests

```bash
pip install pytest
python -m pytest -q
```

There are 139 end-to-end, security, compliance, backup and enrollment tests (see SECURITY_AUDIT.md and COMPLIANCE_REVIEW.md). They cover registration and verification, booking, approve / reject / reschedule / cancel / complete, 24-hour reminders, document access control, permissions, user management, password reset, login lockout, the audit log and CSV export, the CMS and themes, and calendar sync (mocked).

---

## Features in detail

### Appointments
- Customers pick a type, then a date and an open time slot. Slots come from the **Booking & settings** hours, minimum notice, holidays and appointment length.
- A slot stays available until it has as many requests as there are active brokers.
- Staff **approve** (assign a broker, add a location or video link), **decline**, **reschedule**, **cancel**, **mark completed** and add **consultation notes**. Customers can cancel their own upcoming appointments.

### Booking without an account
On by default; turn it off in **Booking & settings**. A guest gives their name, email and phone, picks a time and gets the same emails as account holders. The links in those emails open a private page for that appointment, where they can view it, cancel it or upload documents. The link stops working 30 days after the appointment; you can change this in Booking & settings. Staff see a **Guest** badge and can invite the guest to create an account. If the guest later registers with the same email, they get a link by email to confirm it, and all their earlier appointments appear in their portal. Spam protection: a hidden field that only bots fill in, 5 guest bookings per hour per IP address, and 3 upcoming appointments per guest email.

### Automatic emails
| Event | Email |
|---|---|
| Customer books | "We received your request" to the customer; an alert to staff (in-app, and optionally to a shared inbox) |
| Approved | Confirmation with an `.ics` calendar invite |
| 24 hours before | Reminder, sent once by the built-in scheduler |
| Rescheduled / cancelled / declined | Matching notice |
| Account | Email verification, password reset, staff account setup |

Staff can also send **appointment reminders**, **missing document requests** (they tick which documents are missing) and **follow-ups** from a customer's file. Admins can edit the wording of every template.

### Documents
The upload categories are Government ID, health insurance, immigration, income verification and additional documents. Accepted formats are **PDF, PNG and JPG**. The server checks each file's contents, so a renamed file of another type is refused. Files are stored privately outside the web folder with random names. Only the customer and staff with the *documents* permission can open them, and every staff view is audit-logged.

### Audit log
Every sign-in (including failed ones), appointment change, user or permission change, document upload or view, email and website edit is recorded. Each entry has the **username, date, time, IP address and action performed**. You can filter by category, user, action, IP and date range, and export to CSV.

### Website CMS & themes
Under **Admin → Website pages** you can edit the Homepage, About Us, Services, Contact Us, FAQ and Booking page text and images without coding. Under **Company & branding** you can change the company name (shown on the website, portal, emails and disclaimers), upload a logo, pick a theme (*Corporate Blue, Modern Medical, Professional Green, Premium Insurance*), override the main or accent color, and edit contact details.

### One insurance company: MetroPlusHealth
The agency enrolls customers in plans from one carrier, **MetroPlusHealth** (metroplus.org). Under **Admin → Carrier & plans** an admin sets the company name, website and member-services phone, and turns on only the plans the agency is appointed and certified for:

| Group | Plans (names as on metroplus.org) | On by default |
|---|---|---|
| Individual & family (NY State of Health) | Essential Plan, Marketplace plans, Child Health Plus, Medicaid Managed Care | Yes |
| Medicare & dual-eligible | MetroPlus Advantage Plan (HMO D-SNP), MetroPlus Platinum Plan (HMO), MetroPlus UltraCare (HMO D-SNP) | Yes |
| Special needs & long-term care | Enhanced (HARP) Plan, Partnership in Care (PIC) HIV SNP, Managed Long-Term Care | No |
| NYC employees & employer groups | MetroPlusHealth Gold Plan, GoldCare Plan | No |

What follows from that list:
- **Website:** the Services page lists the plans turned on (each with an "Ask about this plan" link that pre-fills the booking form) and the home page shows them as quick links.
- **Disclosures:** every page footer says the agency is an independent agency appointed to offer MetroPlusHealth plans, is not MetroPlusHealth, only offers its plans, and points to NY State of Health (1-855-355-5777) to compare every plan.
- **Booking:** the topics are the plans turned on. Choosing any MetroPlus Medicare plan (or "Medicare: help choosing a plan") requires the Medicare Scope of Appointment. Anything not on the form is stored as "Other".
- **Medicare disclaimer:** with no numbers entered in Booking & settings, it counts 1 organization and the number of Medicare plans turned on.
- **Enrollment:** staff record which MetroPlus plan a customer enrolled in (or is applying for). Customers can be filtered by plan, the dashboard shows "Enrolled by plan", backups and `customers.csv` include the plan, and enrolled customers see their plan with the member-services phone and website.
- **Documents:** a new type, *Proof of New York address*. Required for the customer's checklist: Government ID, Proof of New York address, Income verification.
- **Page wording:** the old multi-carrier text (e.g. "Several insurance companies", Medigap, dental, short-term plans) is replaced on existing sites **only where an admin never edited it**.

### Marketing rules and compliance review
- Public text must not claim you offer every plan or carrier, or that a plan is the "best" or "#1" unless you can prove it; must not use the Medicare, CMS or NY State of Health names or logos in a way that suggests a connection (NY State of Health branding needs advance approval); and must not promise gifts or incentives to enroll.
- When anyone saves a website page, email template, branding text or the plan list, an automatic check warns about risky wording, and the text is marked as needing review.
- **Admin → Marketing review** lists every piece of marketing text with its review status and the automatic check. After your compliance contact or attorney has read it, tick the items, enter their name and record the review (saved in the audit log). The admin dashboard reminds you until everything is reviewed.

### Dashboards (admin, staff and customer)
- **Key numbers at a glance:** today's appointments, pending requests (with how long the oldest has waited), confirmed next 7 days, new requests and finished consultations with a trend vs the previous 7 days and a 14-day sparkline, customers, enrolled (and % of customers), documents received.
- **Charts:** requests per week (8 weeks), request status (donut, 30 days), meeting type, enrollment stages. Drawn on the server as SVG — no external chart library — and each has a text summary for screen readers.
- **Smart insights:** automatic checks that point to what needs attention, each with a button to fix it: requests starting within 48 hours, requests waiting over 24 hours, confirmed appointments with no documents, unusual rise or drop in requests, a high cancellation rate, customers stuck in Processing, and for admins failed emails and missing or old backups. These are fixed rules on your own data; no data is sent to an AI service.
- **Live updates:** open pages refresh the pending count, today's count and the notification bell every 30 seconds without reloading, and show a small pop-up when a new request arrives.
- **Personalise:** each staff member can hide dashboard sections and choose compact table rows (Dashboard → Customize). The menu can be collapsed to icons; the choice is remembered on that device.
- **Tables:** click a column heading to sort; long lists are split into pages of 25.
- **Customers** see a progress bar (account → email confirmed → booked → documents → consultation → enrolled), their next appointment, and personal next steps (for example which documents are still missing).
- Brokers without the "all appointments" permission only see numbers for their own and unassigned appointments.

### Dashboard colour schemes & dark mode
The staff, admin and customer portal has its own look, separate from the public website. Under **Company & branding → Dashboard colour scheme** an admin picks one of 7 admin-dashboard palettes (AdminLTE (default), CoreUI, Tabler, Adminator, Ant Design Pro, Gentelella, Haze), or *Match website colours*. Every user can switch **light / dark mode** with the moon/sun button in the top bar; the choice is remembered on that device, and the device's own dark-mode setting is used until they choose.

- Status colours keep their meaning in every scheme: green = confirmed/enrolled, amber = pending/processing, red = cancelled/rejected, blue = completed. Each badge also has a text label.
- Contrast is checked in code (`portal_palette` in `broker/core.py`): body text, secondary text, sidebar links and primary buttons meet WCAG AA (4.5:1) in every scheme and mode. Primary colours that are too light for white button text are darkened for buttons automatically.
- Dark mode uses dark grey surfaces (not pure black), borders instead of shadows, and lighter accent colours.

### Permissions
Administrators have everything. Each staff account gets any of these permissions: manage own and unassigned appointments, see and manage **all** brokers' appointments (for office managers), view customers, view documents, email customers, manage customer accounts, edit the website and view the audit log. A broker without the "all appointments" permission only sees appointments assigned to them, plus new unassigned requests, and can only assign appointments to themselves.

---

### Backups
**Admin → Backups**: save a backup to your external disk, keep copies on the server, restore from a file or a saved backup (one database transaction, rolled back on any error), and run daily automatic backups. See **[BACKUPS.md](BACKUPS.md)** for the API endpoints and the Render cron configuration.

## Home page animation
The home page hero has a looping motion scene in the style of 3D web headers: a floating glass "Your coverage journey" card that ticks off its steps (eligibility, documents, plan options, application) every 12 seconds with a light sweep, an orbiting ring of light, three floating glass chips, soft glowing orbs, drifting particles and a connected-dots network. It tilts in 3D toward the mouse pointer. The hero text eases in on load and the sections below fade up as you scroll.
- Pure CSS and a few lines of JavaScript: no outside libraries, no video files, so it loads fast and stays within the site's security rules. Colours follow the website theme.
- It pauses when scrolled out of view, and people who turned on "reduce motion" on their device see the finished, still version.
- It is illustration only: no insurance company logo or card, no claims.

## Settings area (admin)
The main menu stays short: Dashboard, Appointments (with a live count of pending requests), Customers, Calendar sync, and **Settings**. Everything an administrator configures lives in Settings, which has its own grouped menu and a breadcrumb (Settings › page):

| Group | Pages |
|---|---|
| Agency | General (company name, logo, colours), Carrier & plans, Booking & hours, Website pages, Email templates |
| Team | Members |
| Compliance & security | Marketing review, Audit log, Email log |
| Data | Backups |

Staff only see the Settings pages their permissions allow (no Settings link at all if they have none).
**Members** works like a workspace members page: an invite bar (first name, last name, email, role, **Send invite**; the person gets an email to set a password, and brokers start with the standard broker permissions), tabs for Brokers, Admins and Customers with counts, search, and one row per person with initials, email, a role dropdown that saves immediately (admins only, never for yourself; recorded in the audit log), last sign-in or "Invite pending", and a ⋮ menu (Manage & permissions, email a password reset, disable or enable).

## Public pages and motion system
Every public page (Home, About, Services, FAQ, Contact) now opens with an animated glass header and ends with the same booking band.

| Page | Header animation | Page finishing |
|---|---|---|
| Home | Coverage-journey card ticking off steps, orbit, chips, particles | Features, plan links, services fade up |
| About | Three licensed-agent avatars on a floating glass card, "No pressure" and "Independent" chips | Promise list shown as check cards; plans we help with; booking band |
| Services | Three glass steps (eligibility, choose, enroll) gently fanning | A different icon per service; orange booking button; plan cards fade up; booking band |
| FAQ | A question bubble, typing dots, then the answer, every 8 s | Answers slide open; "Still have a question?" card with book and call buttons |
| Contact | Glass street map with a bouncing pin and ripple; Call, Email, Video chips | Call, email and visit rows (with Get directions) beside an Office hours panel with the booking button |

**Motion tokens** (top of `app.css`): `--dur-fast` 150ms (hover), `--dur-normal` 250ms (FAQ open), `--dur-reveal` 450ms (scroll reveals, staggered 60ms, at most 4 steps, so every sequence ends within 500ms), `--dur-entrance` 650ms (headers); `--loop-calm` 7s and `--loop-slow` 14s for ambient loops; easings `--ease-standard`, `--ease-enter`, `--ease-pop`.
**Rules:** calm, slow loops; anything you interact with responds within 250ms; nothing animates on the way out; compliance disclosures, the footer, forms, phone numbers and addresses never animate; animations pause off screen; with "reduce motion" everything is still and complete; header illustrations are hidden on phones so content comes first.
**QA (Dec 2026):** checked at 1360, 900 and 390px for overflow, console errors, WCAG AA text contrast, visible keyboard focus, 44px touch targets, reduced motion and that no disclosure sits inside an animated block.

## Booking calendar
Step 2 of booking (public guest form and customer portal) is a scheduling card: on the left the agency name, meeting length, the chosen date and time and a short description; in the middle a month calendar (Sunday first) where open days are tinted circles and the chosen day is filled; on the right the open times for that day as a list of buttons; the agency time zone below the calendar. Months with open days can be paged with the arrows. On phones the parts stack and times show two per row.

## Calendar integration (Google & Outlook)

Each broker connects their own calendar under **Calendar sync**. Approved appointments then appear on it automatically, rescheduling updates the event, and cancelling removes it.

**Google Calendar**
1. In Google Cloud Console, create a project and enable the **Google Calendar API**.
2. Set up the OAuth consent screen and add the scope `.../auth/calendar.events`.
3. Create an **OAuth client ID** of type *Web application*. Add the redirect URI `https://YOUR-DOMAIN/staff/calendar/callback/google`.
4. Set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

**Microsoft Outlook / Microsoft 365**
1. In Microsoft Entra ID, go to **App registrations → New registration**.
2. Add a *Web* redirect URI: `https://YOUR-DOMAIN/staff/calendar/callback/microsoft`.
3. Under API permissions, add the delegated permissions **Calendars.ReadWrite**, **User.Read** and **offline_access**.
4. Create a client secret. Set `MS_CLIENT_ID`, `MS_CLIENT_SECRET` and `MS_TENANT` (use `common`, or your tenant ID to limit access to your organization).

`PUBLIC_BASE_URL` must match the domain you registered. The exact redirect URLs are also shown to admins on the Calendar sync page.

## Sending real email

Set `MAIL_MODE=smtp` and the SMTP settings. Examples:
- **Microsoft 365:** `smtp.office365.com`, port 587, STARTTLS
- **Google Workspace:** `smtp.gmail.com`, port 587, with an app password
- **SendGrid, Brevo or Mailgun:** use their SMTP host, user and key

## Deploy

**Render** (recommended; `render.yaml` is included): create a new *Blueprint* from this repository and fill in the secret values. It attaches a persistent disk at `/var/data` for the database and documents. A disk needs a paid instance; without one, data is lost on every deploy.

**Any Linux server:** run `gunicorn wsgi:app` behind Nginx with HTTPS. Set `PROXY_COUNT=1`, `SESSION_COOKIE_SECURE=1` and `DATA_DIR` to a backed-up folder.

**Reminders:** the scheduler runs inside the web process every 5 minutes, and duplicate sends are prevented. If you prefer cron, set `ENABLE_SCHEDULER=0` and run `flask --app wsgi send-reminders` every 10 minutes.

## Automatic sign-out after inactivity
| Role | Signed out after |
|---|---|
| Customer | 30 minutes without activity |
| Broker / staff | 30 minutes |
| Administrator | 60 minutes |

- The server enforces the limit on every request, so a forgotten tab or a closed laptop can't be reused. Background updates (the live counts) do not count as activity.
- Two minutes before the limit, the page shows **"Are you still there?"** with a countdown, **Stay signed in** and **Sign out now**. Typing, clicking or scrolling counts as activity and keeps the session alive (also across open tabs), so nobody is signed out while writing a long note.
- After a timeout, the person sees "You were signed out after N minutes of inactivity" and returns to the same page after signing in. Each timeout is recorded in the audit log.
- Change the limits with the environment variables `IDLE_MINUTES_CUSTOMER`, `IDLE_MINUTES_STAFF` and `IDLE_MINUTES_ADMIN`. Sessions still end after `SESSION_HOURS` (default 8) no matter what.

## Accessibility and privacy controls

* **WCAG 2.2 Level AA** on every page: skip link, one `h1` per page, labelled fields with plain-language errors tied to
  each field, 3:1 focus rings, 24 px targets, contrast computed for every theme, colour scheme and admin colour,
  Escape and focus trapping for menus and dialogs, 320 px reflow. No overlay widgets. Statement at `/accessibility`.
* **Privacy:** no third-party scripts today. Any future one must go through `broker/privacy.py` (consent by category,
  CSP lists its host only when allowed, never on sign-in, portal or booking pages). **Global Privacy Control** is
  honored in the browser and on the server and saved on the account. Every page links to **Your Privacy Choices**
  (`/privacy-choices`, no account or email needed). The full inventory is on `/privacy#inventory`.
* Details, rules for adding scripts, and the release checklist: [`docs/ACCESSIBILITY_PRIVACY.md`](docs/ACCESSIBILITY_PRIVACY.md).

## Security notes
- Passwords are hashed with scrypt. Login locks after 5 failed attempts, every form has CSRF protection, and changing a password or disabling an account ends all open sessions.
- Customer documents can include immigration and income records. Use HTTPS, encrypt and back up the data disk, and limit the *documents* permission to people who need it.
- If you will handle protected health information, review HIPAA requirements and sign Business Associate Agreements with your hosting and email providers.
- Calendar tokens are stored in the database, so protect the data folder like any other credentials.

## Project layout
```
broker/
  __init__.py        app factory, CLI commands
  config.py          settings from environment variables
  db.py              SQLite schema and default content
  core.py            themes, settings, audit log, notifications, text formatting
  security.py        auth, sessions, CSRF, permissions, tokens
  appointments.py    slots and every status change (emails, audit, calendar)
  emails.py          templates, HTML layout, SMTP delivery, .ics invites
  calendar_sync.py   Google Calendar + Microsoft Graph
  scheduler.py       24-hour reminder job
  views/             public, auth, customer, staff, admin routes
  templates/ static/
tests/test_app.py
```
