# Compliance review: Medicare marketing rules and NY State of Health broker agreement

**Date:** 2026-12-04 · **Scope:** the public website, booking flows, customer portal, emails and document handling of this app · **Jurisdiction assumed:** U.S. federal Medicare (CMS) rules and New York State.

> This is a technical compliance review to help reduce regulatory and lawsuit risk. It is **not legal advice**. Items marked **⚖ Confirm** must be checked by a licensed attorney or your carriers' compliance teams before you rely on them.

## Sources used
1. Medicare.gov, *Plan marketing rules*: https://www.medicare.gov/health-drug-plans/health-plans/your-coverage-options/plan-marketing-rules
2. NY State of Health, *Broker Agreement (3/2025)*: https://info.nystateofhealth.ny.gov/sites/default/files/Broker%20Agreement_3.2025_Final.pdf
3. 42 CFR § 422.2267(e)(41), the third-party marketing organization (TPMO) disclaimer: https://www.law.cornell.edu/cfr/text/42/422.2267
4. CMS CY2027 final rule summary on the Scope of Appointment (Hall Render, citing 42 CFR 422.2264(c)(3)): https://webdocs.hallrender.com/wp-content/uploads/HPMS-Scope-of-Appointment-FAQs.pdf
5. AHIP is the industry training and certification body (Medicare + Fraud, Waste and Abuse course). Carriers require annual certification for agents who sell Medicare Advantage and Part D: https://ahip.org/courses/medicare-fraud-waste-and-abuse-training. AHIP certification governs **agents**, not website content, so it appears below as an operational item.

## Summary
The website had no Medicare disclaimer, no Scope of Appointment, no privacy notice, and one overstated claim ("Every major carrier"). Customers could also permanently delete documents the agency may have to keep. All of these are now fixed in the app. Several items remain that software can't settle; they are listed at the end for your attorney and operations team.

## Findings and fixes

| # | Rule (source) | What the site did | Risk | Fix in the app |
|---|---|---|---|---|
| 1 | Agents who sell for more than one Medicare plan organization must display the TPMO disclaimer prominently on websites and in electronic communications (3). Representatives must state how many organizations and plans they represent and refer people to Medicare.gov or 1-800-MEDICARE (1). | No disclaimer anywhere | **High**: CMS / carrier compliance violation on every page | Disclaimer in **every page footer**, on the Services and booking pages, the Privacy page and **every email**. Counts are set in **Booking & settings → Medicare disclaimer**, with an automatic variant if you sell for every organization. Admins get a dashboard warning until the counts are filled in. |
| 2 | Appointments need the customer's agreement and an appointment form, and only the agreed products may be discussed (1). The Scope of Appointment must be completed before the personal marketing appointment; the 48-hour waiting period was **removed** in the CY2027 rule (4). | Medicare bookings had no Scope of Appointment | **High**: an undocumented sales appointment | Choosing **Medicare** on any booking form (account or guest) now requires choosing product types plus an agreement statement. The form records which products, when, and by whom (audit log). The broker sees **"Discuss only: …"** on the appointment page and calendar event, and a red warning if the form is missing. No 48-hour delay is enforced. |
| 3 | No calls or texts without permission (1); no cold calling (2, item 18). | Consent text was vague | Medium: TCPA / CMS contact complaints | Clear contact-consent statement on both booking forms, limited to the request, plus a version stored with each appointment. The privacy notice says there are no unsolicited calls or home visits. |
| 4 | No inaccurate or misleading information (1); no misleading materials, Regulation 34 (2, items 17 and 22). | Home card said "**Every major carrier**", which conflicts with "we do not offer every plan" | Medium: misleading-advertising claim | Replaced with "Several insurance companies…" (existing sites are updated automatically if the text was never edited). The decorative hero card no longer shows a carrier count. The website editor now shows a reminder about claims, logos and incentives. |
| 5 | No enrollment fee (1); no fee to individuals for NY State of Health help (2, item 4); no incentives to enroll (2, item 23); no gifts over $15 (1). | Site already says help is free | Low | Kept. The privacy page also states "no enrollment fee" and how you are paid. The editor reminder warns against promotions. |
| 6 | Privacy and security standards consistent with 45 CFR 155.260 and HIPAA, with breach reporting (2, item 10); state confidentiality law (2, item 14). | No privacy notice; immigration and income documents collected | **High** | New **Privacy & disclosures** page (`/privacy`, editable under Website pages), linked from the footer, registration, booking and upload pages. It covers what is collected, purpose limits, no selling or sharing, immigration-document limits, retention, how you're paid and Medicare resources. Existing controls are documented in `SECURITY_AUDIT.md` (access control, audit log, private storage). |
| 7 | Keep performance records for the agreement term plus 10 years (2, item 8). | Customers could permanently delete uploaded documents | Medium: loss of required records | Customer "Remove" now hides the file from their list but **keeps it**. Staff see it labelled "Removed by customer". |
| 8 | Accurate, complete eligibility information (2, item 6). Purpose limits for immigration data (see ⚖ below). | Asked for immigration documents with no limits explained | Medium: chilling effect and over-collection | Upload pages and the privacy notice say immigration documents are needed **only for the people applying**, family members who aren't applying need not share status, and the documents are used only for eligibility. |
| 9 | Disclose issuer arrangements on request (2, item 24). | Not stated | Low | The privacy page invites customers to ask which companies you represent and how you're paid. |
| 10 | Agents must be licensed by the state (1); NY authorization ends if a license lapses (2, item 13). | Footer shows the sample "NPN #0000000" | **High until fixed** | Admin dashboard warning until the license line is replaced with real license and NPN numbers. **You must enter these.** |
| 11 | NY State of Health name and logo only with DOH branding and advance approval (2, item 16); no misleading use of the Medicare or CMS logo or Medicare card (1). | Not used | Low | Kept. The editor reminder warns against adding these without approval. |
| 12 | No collecting bank or card numbers just to give a quote; no taking payment by phone or online (1); no collecting premiums (2, item 12). | The app takes no payments | None | No change needed. |

## Remaining items for your attorney or operations (⚖ Confirm)
1. **Disclaimer wording.** The app adds "or your local State Health Insurance Program (SHIP)" to the regulation text in source (3). This matches common industry use, but I couldn't confirm the current official wording from eCFR. Confirm with your carriers.
2. **Disclaimer counts.** Enter the real number of organizations and plans **for your service area** and update them each plan year.
3. **License and NPN.** Replace the sample license line with your real agency license and NPN numbers.
4. **AHIP certification.** Every agent who discusses Medicare Advantage or Part D must complete AHIP (or an accepted equivalent) certification each plan year, plus each carrier's own certification.
5. **Call recording and record retention.** CMS rules for TPMOs include recording sales and enrollment calls and keeping records, including Scope of Appointment records, for about 10 years. This app doesn't handle phone calls. Confirm the requirements and handle them in your phone system.
6. **Immigration information.** Confirm the federal guidance that non-applicant household members need not provide immigration status, and add any NY-specific wording to the privacy notice.
7. **HIPAA and data security.** Confirm whether you are a HIPAA business associate for each carrier, and sign Business Associate Agreements with Render (hosting) and your email provider if required. Confirm Render encrypts disks at rest. Add two-step sign-in for staff (recommended, not yet built). Set up an incident and breach-reporting procedure (2, item 10).
8. **Consent and TCPA.** Have counsel approve the contact-consent text. Get separate written consent before any marketing texts or autodialed calls.
9. **Privacy notice.** The default text is a starting template. Have counsel review it, add NY-specific rights, and add a complaint contact.
10. **Broker of Record letters (2, item 3)** and **NY State of Health certification** are operational requirements outside this app.
11. **Accessibility.** Consider a WCAG 2.1 AA review to reduce ADA website-accessibility claims.
12. **Medicare-specific events.** Educational-event and health-care-setting rules (1) apply to your in-person activity, not the website.

## Where each control lives in the code
- Disclaimer: `broker/core.py` `medicare_disclaimer()`. Shown in `templates/public/layout.html` (footer), `public/services.html`, `public/book.html`, `customer/book.html`, and `broker/emails.py` (`wrap_html` and the text part).
- Scope of Appointment: `broker/core.py` `SOA_PRODUCTS`, `broker/appointments.py` `request_appointment()`, `templates/partials/booking_fields.html`, `templates/staff/appointment.html`, `broker/calendar_sync.py`.
- Consent: `broker/core.py` `CONTACT_CONSENT_TEXT` / `CONSENT_VERSION`, stored in `appointments.contact_consent` and the audit log.
- Privacy notice: `broker/db.py` (default page `privacy`), `broker/views/public.py` `privacy()`, editable under Admin → Website pages.
- Record retention: `broker/views/customer.py` `delete_document()` (hides the file, keeps it) and `documents.removed_at`.
- Admin warnings: `broker/core.py` `compliance_warnings()`, shown on the staff dashboard for admins.
- Tests: `tests/test_compliance.py` (51 tests in total pass with `python -m pytest -q`).


## Update: single carrier (MetroPlusHealth)
The agency now offers plans from one carrier, MetroPlusHealth. Changes made in the app:
- A single-carrier disclosure on every page and on the Services page: independent agency appointed to offer MetroPlusHealth plans; not MetroPlusHealth; only MetroPlusHealth plans offered; compare every plan through NY State of Health (1-855-355-5777). Medicare pages keep the TPMO disclaimer, which now counts 1 organization and the Medicare plans turned on.
- Generic claims about products the agency does not sell (Medigap, Part D stand-alone, dental, short-term, small-group) were removed from the default pages.
- Medicare plan topics trigger the Scope of Appointment.

**⚖ Confirm before relying on this:**
1. **Appointment.** Confirm you are appointed with MetroPlusHealth for every plan turned on (Medicare plans are appointed through MetroPlusHealth's field marketing organizations; the Essential Plan needs the selling agent paperwork). MetroPlusHealth's Essential Plan commission requires both a MetroPlusHealth appointment and NY State of Health certification. Turn off any plan you are not appointed for.
2. **Medicaid, Child Health Plus, HARP, PIC, MLTC.** Confirm what a broker may do for these programs in New York (application help vs. marketing a specific plan) and whether MetroPlusHealth allows it. They are on the website as plans you "help with"; turn them off if your role is limited.
3. **TPMO disclaimer with one carrier.** The CMS disclaimer is required for agents selling for more than one Medicare organization. Keeping it with "1 organization" is common and harmless, but follow MetroPlusHealth's marketing instructions; it can be switched off in Booking & settings.
4. **Brand use.** Do not add MetroPlusHealth's logo, photos or marketing text, or anything that makes the site look like MetroPlusHealth's own, without written permission. Marketing materials that describe MetroPlusHealth Medicare plans may need the carrier's review and approval.
5. **Plan descriptions.** The one-line "who it's for" texts are simplified; confirm them against MetroPlusHealth's current plan materials each year.


## Update: marketing wording rules and compliance review (Dec 2026)
Rules now applied to all public text:
1. Don't say you offer every plan or every carrier, or that a plan is the "best" or "#1", unless you can prove it.
2. Don't use the Medicare, CMS or NY State of Health names or logos in a way that suggests a connection (NY State of Health branding needs advance approval).
3. Don't promise gifts or incentives to enroll.
4. Have the compliance contact or attorney review new marketing text.

Changes made:
- **Wording fixed** in the default text: "Free expert guidance … paid by carriers" → "Free help from licensed agents … we never charge an enrollment fee"; "explains every option" → "explains your options"; About page no longer claims "family-owned", "over 15 years" or "English and Spanish" (unverified placeholders); "Ready to find the right plan?" → "Have questions about your coverage?"; tagline "The right coverage" → "Honest help"; the FAQ's enrollment periods are now accurate (Medicaid, Child Health Plus and the Essential Plan accept applications all year; Marketplace and Medicare have yearly periods).
- **NY State of Health name** is used only as a factual referral ("to compare plans from other insurance companies, contact NY State of Health … We are not connected with NY State of Health"). Headings and service cards now say "the state marketplace". No logos are used.
- **Existing site:** these changes are applied only where the admin never edited the text; the tagline and footer are updated only if they still match the old default.
- **Automatic checker** (broker/marketing.py) flags superlatives (best, #1, top-rated, leading, lowest), "every/all plans or carriers", guarantees, gifts/incentives, the CMS name, "Medicare-approved/endorsed", "official/endorsed", the NY State of Health name and price claims. The required Medicare disclaimer and the non-affiliation statement are allowed. A warning appears right after saving risky text.
- **Compliance review log** (Admin → Marketing review): every website page, email template, the branding text and the plan list must be reviewed. Editing any of them marks it "Changed since review". The admin records the reviewer's name (compliance contact or attorney) and a note; each review goes into the audit log. The admin dashboard shows a warning until everything is reviewed.

⚖ The checker only finds risky words. It does not replace the review by your compliance contact or attorney.
