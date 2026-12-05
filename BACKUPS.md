# Backups, export, import and scheduling

Everything is in **Admin → Backups** (administrators only). Every action is written to the audit log.

## What a backup contains
One `.zip` file:

| File | What it is |
|---|---|
| `manifest.json` | When, by whom, which kind, row counts, and a SHA-256 checksum of the database |
| `database.sqlite` | A consistent snapshot of the whole database, taken with SQLite's online-backup API while the site keeps running |
| `data.json` | A readable export of every table (passwords, login tokens and calendar tokens left out), useful for moving to another system |
| `customers.csv` | Customer list for spreadsheets, including `enrollment_status` and `enrolled_at` (formula-safe) |
| `media/…` | Website images and logo |
| `documents/…` | Customer documents (optional: "Include customer documents") |

## Manual backup to an external disk
1. Plug in your external drive.
2. Open **Admin → Backups** and click **💾 Save to external disk**.
3. In Chrome or Edge, a save window opens: choose your external drive and click **Save**. In other browsers the file downloads normally; move it from *Downloads* to the drive.

Keep the drive encrypted (BitLocker on Windows, FileVault on Mac), because backups contain personal and immigration documents. A good habit is one copy a week, keeping at least the last four. A copy of each manual backup is also kept on the server (newest 10).

## Automatic backups
- **Built in, free:** "Back up automatically every day" at the time you choose (your agency's time zone). It keeps the last *N* automatic backups and deletes older ones. Only one web worker runs each day's backup.
- **Optional external trigger:** a Render Cron Job calls the cron endpoint (see below and `deploy/render-cron-backup.yaml`). Use one method or the other, not both.

Automatic backups are stored on the server disk. Render also takes its own daily disk snapshots, so keep copies on your external disk too: a server copy alone doesn't protect against losing the server.

## Restore (import)
- From a backup saved on the server (**Restore** next to it) or by uploading a file from your external disk (**Upload & restore**, up to `BACKUP_MAX_UPLOAD_MB`, default 2048 MB).
- You must type `RESTORE` and enter your password.

What happens:
1. The file is checked: it must come from this app, contain only expected files (no `../` paths), have a matching database checksum, and pass SQLite's integrity check.
2. **A safety backup of your current data is made** ("Safety (before restore)").
3. All tables are replaced **inside one database transaction**: `BEGIN IMMEDIATE`, deletes, inserts, a check that an active administrator exists and a foreign-key check, then `COMMIT`. **Any error → `ROLLBACK`, and nothing changes.**
4. Only after the database commits are the documents and images swapped in (folder rename).
5. The **audit log is never rolled back.** The current history is kept, and the restore itself is logged.

Older backups made before newer columns existed still restore; missing columns get their defaults (customers from a backup made before enrollment tracking restore as **Not Enrolled**).

Enrollment data is validated before anything changes: an unknown `enrollment_status` or a malformed `enrolled_at` date refuses the restore. An enrollment date on a customer who isn't Enrolled is cleared, to keep the data consistent.

## API endpoints

| Method | Path | Who | What it does |
|---|---|---|---|
| GET | `/admin/backups` | Admin | Backups screen |
| POST | `/admin/backups/export` | Admin + CSRF | Creates a backup and returns it as a `.zip` download (form field `include_documents=1`). Header `X-Backup-Name` gives the file name. With `X-Requested-With: fetch`, errors come back as JSON `{"error": …}` with status 409. |
| POST | `/admin/backups/create` | Admin + CSRF | Creates a backup and keeps it on the server |
| GET | `/admin/backups/<name>/download` | Admin | Downloads a stored backup (strict name check; no path tricks) |
| POST | `/admin/backups/<name>/restore` | Admin + CSRF + `confirm=RESTORE` + `password` | Restores a stored backup (transaction with rollback) |
| POST | `/admin/backups/import` | Admin + CSRF + `confirm=RESTORE` + `password` | Uploads (`backup` file field) and restores |
| POST | `/admin/backups/<name>/delete` | Admin + CSRF | Deletes a stored backup |
| POST | `/admin/backups/settings` | Admin + CSRF | Saves the schedule: `backup_schedule_enabled`, `backup_time` (HH:MM), `backup_keep` (1–90), `backup_include_documents` |
| POST | `/api/backups/cron` | `Authorization: Bearer <BACKUP_CRON_TOKEN>` | Cron handler: makes an automatic backup and prunes old ones. Returns `{"status":"ok","backup":…,"size":…,"pruned":[…]}`. Returns **404** if no token is configured and **401** for a wrong token (both logged). |

Only one backup or restore runs at a time (a lock file); a second request waits briefly, then gets a clear "already running" message.

## Exact Render cron configuration (optional)
Render cron jobs can't attach the web service's disk, so the cron job calls the web service:

```yaml
  - type: cron
    name: diall-my-business-backup
    runtime: python
    region: virginia
    plan: starter
    schedule: "0 7 * * *"          # UTC; 07:00 UTC = 2 AM New York (winter) / 3 AM (summer)
    buildCommand: echo "no build needed"
    startCommand: >-
      curl -fsS --max-time 900 -X POST
      -H "Authorization: Bearer $BACKUP_CRON_TOKEN"
      "$BACKUP_URL"
    envVars:
      - key: BACKUP_URL
        value: https://diall-my-business-qnv9.onrender.com/api/backups/cron
      - key: BACKUP_CRON_TOKEN
        sync: false
```

Steps:
1. Generate a token: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Set `BACKUP_CRON_TOKEN` on the **web service** to that token.
3. Add the block above to `render.yaml` (or create the cron job in the dashboard) and give it the same token.
4. In Admin → Backups, turn off "Back up automatically every day".

Render bills cron jobs per second with a **$1/month minimum**.

**Any other host** (crontab on a Linux server):
```
0 2 * * *  curl -fsS -X POST -H "Authorization: Bearer YOUR_TOKEN" https://YOUR-DOMAIN/api/backups/cron >> /var/log/broker-backup.log 2>&1
```

## Settings (environment variables)
| Variable | Default | Purpose |
|---|---|---|
| `BACKUP_DIR` | `DATA_DIR/backups` | Where server backups are stored |
| `BACKUP_CRON_TOKEN` | *(empty = cron endpoint off)* | Secret for `/api/backups/cron` |
| `BACKUP_MAX_UPLOAD_MB` | `2048` | Largest backup file you can upload to restore |

Large backups can take a few minutes, so the web server's request timeout is 600 seconds (`--timeout 600`).

## Tests
`tests/test_backup.py`: contents and checksums, download, round-trip restore (data and files come back, audit trail kept), **rollback when a failure happens mid-restore**, refusal of damaged, tampered, path-traversal and admin-less backups, older-format backups, confirmation and password, upload restore, cron token rules and pruning, once-a-day scheduling, admin-only access.
