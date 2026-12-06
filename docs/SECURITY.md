# Security

Who can do what, how the traffic is encrypted (NF3), and what is logged (R11).

## Users and roles

Each person gets their own API key. Create users with `manage_users.py`:

```
python3 manage_users.py add jsmith --role analyst     # prints the key once
python3 manage_users.py list
python3 manage_users.py rotate jsmith                 # new key; the old one stops working
python3 manage_users.py disable jsmith
```

Only the key's SHA-256 is stored (`app.user_account`), so a lost key can't be recovered; rotate it.
The key goes in the `X-API-Key` header, or in the key box at the top of the dashboard.

| Role | Can |
| --- | --- |
| `analyst` | Search, view records, add entries (R1), submit photos and licenses for matching (R7), see CCTV alerts (R9) |
| `reviewer` | Everything an analyst can, plus confirm or reject matches in the review queue (R8). Not their own submissions. |
| `admin` | Everything, plus the health dashboard (R10) and the audit trail (R11) |

Requests without a valid key get 401; a role that's too low gets 403. Both are logged.

**Before any user exists**, the API runs in *local development mode*: everyone is `local-dev` with the
admin role, and the dashboard shows a banner saying so. Creating the first user turns this off. A
shared `API_KEY` in `.env` also still works and counts as an admin called `shared-key`; remove it
once everyone has their own key.

## Encryption in transit (NF3)

Use HTTPS for anything other than your own laptop. Two ways:

**Docker (recommended):** `docker compose --profile https up -d` starts Caddy in front of the API on
https://localhost:8443. With `tls internal`, Caddy is its own certificate authority. For a real
hostname, set `SITE_ADDRESS=registry.example.org` in `.env`, remove `tls internal` from
`docker/Caddyfile`, and open ports 80/443; Caddy then gets and renews a Let's Encrypt certificate.
Caddy also balances requests across API containers (`--scale api=3`).

**uvicorn directly:**

```
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" -keyout key.pem -out cert.pem
uvicorn api.main:app --ssl-keyfile key.pem --ssl-certfile cert.pem
```

Tested: over https the API answers with `Strict-Transport-Security`, plain http to the TLS port is
refused, and a client that doesn't trust the certificate is refused. `cctv_client.py` and
`loadtest_match.py` take `--ca cert.pem` to trust a self-signed certificate.

Every response also carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and
`Referrer-Policy: no-referrer`. The database connection is local (or inside the Docker network); if the
database is on another machine, add `sslmode=require` to `DATABASE_URL`.

## Audit trail (R11)

`audit.event` records, with time, user, role and outcome:

- searches (the query and the number of results), record views and image views;
- match requests (source, camera, faces found, every candidate and score, latency) and match errors;
- reviewer decisions (confirm or reject, score, note) and who made them;
- entries added;
- denied requests (bad key, role too low);
- pipeline runs: refreshes and their diffs, removal notices, user management.

Admins query it by time range, user, action and outcome in the dashboard's Admin tab, or with
`GET /api/admin/audit?start=...&end=...&format=csv`. A database trigger makes the table append-only:
`UPDATE` and `DELETE` raise an error, and the dry run checks this.

## Database privileges

The API reads registry data through a read-only connection (`default_transaction_read_only`), and
writes only to the app schemas (`audit`, `app`, `user_data`, `facematch`). In production, give the
API's database user `SELECT` on `cleaned`, `history` and `photo_check`, and `INSERT/SELECT/UPDATE` on
those app schemas only. The transform recreates `cleaned` on every refresh, so grants need
reapplying (or use `ALTER DEFAULT PRIVILEGES`).

## Not done

- No rate limiting. Put it in the proxy if the API is exposed beyond a trusted network.
- API keys live in the browser's memory while the dashboard is open. That's fine for a staff tool on a
  trusted network. A public site would need proper sign-in (SSO / sessions) instead.
- Submitted images are kept in `facematch.request` indefinitely. Decide on a retention period and
  delete older ones.
