# Accessibility and privacy controls

This site targets **WCAG 2.2 Level AA**, supports the **ADA Title III, NYSHRL and NYCHRL**, follows the
**New York Attorney General's guidance on website privacy controls**, honors **universal opt-out signals** under
CCPA/CPRA, Colorado, Connecticut, New Jersey and Texas law, and avoids **wiretap/session-replay risk** (CIPA and
similar state laws). This file is for developers and for the agency's compliance contact or attorney, who
should review it. It is not legal advice.

## Rules for every change

1. Use native HTML first (`<button>`, `<a>`, `<label for>`, `<table>` with `<th scope>`). ARIA only when HTML can't say it.
2. One `<h1>` per page, no skipped heading levels. Markdown `##` renders as `<h2>`.
3. Every control works with Tab, Shift+Tab, Enter, Space and Escape, and shows the focus ring (`--focus-ring`, 3:1).
4. Targets are at least 24 × 24 CSS px. Text 4.5:1, large text and UI borders, icons, focus rings 3:1.
   Colour tokens are computed by `core.readable_text()`, so new colours must use the tokens
   (`--muted`, `--primary-ink`, `--success-ink`, `--warning-ink`, `--danger-ink`, `--info-ink`, `--input-border`).
5. Never use colour alone for errors or status. Use `form_error(field, message)` in views and
   `{{ fattr('field') }}` / `{{ ferr('field') }}` in templates.
6. Decorative images: `alt=""`; decorative SVG: `aria-hidden="true"`. Any video needs `<track kind="captions">`,
   any audio needs a transcript. Prefer HTML to PDF; a required PDF needs tags, OCR, a title, table headers and a
   logical reading order.
7. **No accessibility overlay widgets.** Fix issues in source.
8. **No third-party script, pixel, SDK, chat or session replay outside `broker/privacy.py`.** See below.

## Privacy gate (`broker/privacy.py`, `static/js/privacy.js`)

* Default: everything optional is off. The site currently loads **no third-party code**.
* `Sec-GPC: 1` (server) and `navigator.globalPrivacyControl === true` (browser) are honored as an opt-out of sale,
  sharing and targeted advertising, before anything loads. A signed-in person's opt-out is saved on their account
  (`users.privacy_opt_out`) and written to the audit log; it follows them to other browsers.
* The footer of every page has **Your Privacy Choices** (`/privacy-choices`): works without JavaScript, an account,
  an email or verification. "Reject all" and "Accept all" have the same style and one click each.
* The banner only appears if an optional script exists, no choice was made yet, and there is no GPC/account opt-out.
* The Content-Security-Policy only lists a vendor host when its category is allowed for that visitor, so a tag
  added outside the gate is blocked by the browser.
* Third-party code never loads on sensitive pages (sign-in, account, portals, staff/admin, booking), so no
  vendor can capture form fields, search terms, health or immigration details, or keystrokes.
* Server-side calls to other companies must check `privacy.server_event_allowed(category)` first.
* `Referrer-Policy: same-origin`: page addresses never leave the site.
* `/.well-known/gpc.json` declares GPC support.

### Adding a third-party script (only after legal review)

1. Add it to `SCRIPTS` with `category`, `src`, `hosts`, `cookies`, `storage`, `purpose`, `lasts`, `vendor`.
2. Session replay, heatmaps, keystroke capture and chat are never allowed on sensitive pages, and chat must show a
   notice before a conversation starts. Configure masking of all inputs and send only `location.pathname` (no query).
3. Update the privacy notice text if the purpose is new. The inventory table on `/privacy` updates itself.
4. Run `pytest tests/test_privacy.py`.

## Current inventory

| Name | Type | Category | Consent gate | GPC behavior |
|---|---|---|---|---|
| `session` | First-party cookie, HttpOnly, SameSite=Lax | Strictly necessary | None (needed to work) | Unaffected; never sold or shared |
| `privacy_choices` | First-party cookie, 12 months | Strictly necessary | Set when a choice is made | Records the opt-out |
| `portal-server-seen` | localStorage (signed-in pages) | Strictly necessary (security sign-out) | None | Unaffected; never leaves the browser |
| `portal-mode`, `portal-side` | localStorage (signed-in pages), only after the person changes the setting | Strictly necessary (user preference) | None | Unaffected; never leaves the browser |
| Email delivery (SMTP) | Server-side | Strictly necessary (transactional) | None | Not a sale/share; not advertising |
| Google Calendar / Microsoft Graph | Server-side API, only when a broker connects their own calendar | Strictly necessary (service provider) | Broker opt-in | Not a sale/share; not advertising |
| Third-party scripts | none | — | — | — |

## Verification checklist (run before each release)

**Automated** (`pytest`): headings, landmarks, skip link, labels, `th scope`, field errors, colour tokens for every
theme/scheme/mode, no third-party code, CSP gate, GPC (header and account), choices page, inventory vs code.

**Keyboard only**
- [ ] First Tab shows "Skip to main content"; Enter moves to the main content.
- [ ] Every link, button, field, calendar day, time slot, row menu and table sort works with Tab/Shift+Tab/Enter/Space.
- [ ] Escape closes the mobile menu, the portal side menu and row menus, and focus returns to the button.
- [ ] The inactivity dialog and the mobile side menu keep focus inside until closed.
- [ ] The focused element is never hidden under the sticky header, the topbar or a banner.

**Zoom and contrast**
- [ ] 200% browser zoom and a 320 px wide window: no horizontal scrolling, nothing clipped.
- [ ] Windows High Contrast / forced colours: focus ring and form borders still visible.
- [ ] Light and dark mode for the colour scheme in use; admin-picked brand colours.

**Network tab with tracking rejected**
- [ ] Click "Reject all" on `/privacy-choices`, reload each public page: only requests to the site's own host.
- [ ] Response header `Content-Security-Policy` shows `script-src 'self'` with no vendor hosts.

**Global Privacy Control**
- [ ] Turn on GPC (Firefox setting, Brave, DuckDuckGo, or the OptMeowt extension). Check `navigator.globalPrivacyControl === true`
      in the console. The footer shows "Global Privacy Control signal detected and honored". `/privacy-choices`
      shows the optional categories as off and locked.
- [ ] Sign in with GPC on: the audit log shows `privacy_opt_out` (source `gpc`). Sign in from another browser without GPC:
      `/privacy-choices` says the account is opted out.

**Assistive technology (needs a person)**
- [ ] NVDA + Firefox or Chrome (Windows), JAWS + Chrome (Windows), VoiceOver + Safari (macOS and iOS),
      TalkBack + Chrome (Android): sign up, sign in, book an appointment (including the calendar and time list),
      upload a document, read the dashboard, change privacy choices. Error messages are announced and linked to fields.
- [ ] Voice control (Dragon or Voice Control) can activate buttons by their visible names.

## Items for the agency

* Confirm the accessibility contact, phone, hours and the 5-business-day reply target on `/accessibility`.
* Have the compliance contact or attorney review the privacy notice, the inventory and the calendar-sync disclosure
  (appointment notes are copied into a broker's own calendar when they connect it).
* Customer-uploaded PDFs are shown as provided; offer help in another format on request.
