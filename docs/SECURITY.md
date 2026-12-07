# Security

Who can do what, how to use HTTPS (NF3), and what gets logged (R11).

## Users and roles

Each person gets their own API key. Manage users with `manage_users.py` (add your database address first if you're not using Docker, e.g. `python3 manage_users.py postgresql://localhost/sor add ...`):

```
python3 manage_users.py add jsmith --role analyst     # prints the key once
python3 manage_users.py list
python3 manage_users.py rotate jsmith                 # new key; the old one stops working
python3 manage_users.py disable jsmith
```

Only a SHA-256 hash of the key is stored (`app.user_account`), so a lost key can't be recovered. Rotate it instead. Send the key in the `X-API-Key` header, or paste it in the box at the top of the dashboard.

| Role | Can |
| --- | --- |
| `analyst` | Search, view records, add team entries (R1) |
| `reviewer` | The same as an analyst on this branch. The `face-detection` branch uses this role to confirm or reject face matches (R8). |
| `admin` | Everything, plus the health page (R10) and the audit log (R11) |

A request without a valid key gets 401. A user whose role is too low gets 403. Both are logged.

**Before any user exists**, the API runs in *local development mode*: everyone is `local-dev` with the admin role, and the dashboard shows a banner saying so. Creating the first user turns this off. A shared `API_KEY` in `.env` also still works and counts as an admin called `shared-key`. Remove it once everyone has their own key.

## Logins the scripts use

`download_registry.py` needs the DPS website login, and `fetch_removal_emails.py` needs a Gmail app password. Both go in `.env` in the repo root. It's gitignored, and also kept out of Docker images by `.dockerignore`. Make it readable only by you with `chmod 600 .env`.

- Use a Gmail **app password**, not your Google password. It can be deleted on its own at any time, and it only lets the script read mail.
- Anyone with the DPS login can download the export as you, and DPS records who downloads it. If the password has been shared anywhere else (chat, email), change it on the DPS site and update `.env`.

## HTTPS (NF3)

Use HTTPS for anything other than your own laptop. Two ways:

**Docker:** `docker compose --profile https up -d` starts Caddy in front of the API on https://localhost:8443. Caddy makes its own certificate (`tls internal`), so your browser will warn that it doesn't trust it. For a real server name, set `SITE_ADDRESS=registry.example.org` in `.env`, remove the `tls internal` line from `docker/Caddyfile`, and open ports 80 and 443. Caddy then gets a free Let's Encrypt certificate and renews it.

**uvicorn directly:**

```
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" -keyout key.pem -out cert.pem
uvicorn api.main:app --ssl-keyfile key.pem --ssl-certfile cert.pem
```

Over HTTPS the API adds a `Strict-Transport-Security` header, which tells browsers to always use HTTPS. Every response also has `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`.

The database connection stays on your machine (or inside Docker's own network). If the database is on another machine, add `sslmode=require` to `DATABASE_URL`.

## Audit log (R11)

`audit.event` records the time, user, role and outcome of:

- searches (what was searched and how many results), and record views
- team entries added
- denied requests (bad key, role too low)
- admin actions (opening the health page, exporting the audit log)
- pipeline runs: refreshes and what changed, removal emails, and user changes from `manage_users.py`

Admins can filter it by time, user, action and outcome on the dashboard's Admin tab, or with
`GET /api/admin/audit?start=...&end=...&format=csv`. A database trigger blocks any `UPDATE` or `DELETE` on the table, so entries can't be changed or removed. The dry run checks this.

## Database permissions

The API reads registry data through a read-only connection, and only writes to its own schemas (`audit`, `app`, `user_data`). For a real deployment, give the API's database user `SELECT` on `cleaned`, `history` and `photo_check`, and `INSERT/SELECT/UPDATE` on its own schemas only. The clean step recreates `cleaned` on every refresh, so grants on it have to be given again each time (or use `ALTER DEFAULT PRIVILEGES`).

## Not done yet

- No rate limiting. Add it in the proxy if the API is reachable from outside a trusted network.
- The dashboard keeps the API key in the browser's memory while it's open. That's fine for a staff tool on a trusted network. A public site would need real sign-in (SSO or sessions).
- Docker runs one API container (with `API_WORKERS` worker processes inside it). Running several API containers behind Caddy isn't set up.
