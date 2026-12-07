# Registry API and dashboard

A FastAPI app that reads the `cleaned` registry data and serves a dashboard to search it. It also keeps its own data: team entries, users, the audit log and the run log.

It does **not** load the registry. Load the data first with `SETUP.md` or `DOCKER.md`.

Face matching (the `/api/match`, review queue and CCTV alert endpoints) is on the `face-detection` branch, not here.

## Start it

From the repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r api/requirements.txt
cp api/.env.example .env           # then check DATABASE_URL in .env points at your database
uvicorn api.main:app --reload
```

Open http://127.0.0.1:8000 for the dashboard, or http://127.0.0.1:8000/docs to try the API in your browser.

When it starts, the API creates the tables it writes to if they're missing (`docs/database/app_schema.sql`).

With Docker, `docker compose up -d` starts it on http://localhost:8000 (`DOCKER.md`).

## Logging in

Create one user per person:

```
python3 manage_users.py add NAME --role analyst      # or reviewer, or admin
```

It prints an API key once. Send it as the `X-API-Key` header, or paste it in the box at the top of the dashboard.

**Until the first user is created**, the API runs in "local development mode": anyone who opens it is treated as an admin, and the dashboard shows a banner saying so. Create a user before you share it with anyone. More in `docs/SECURITY.md`.

## Endpoints

| Method | Endpoint | Who can use it | What it does |
|---|---|---|---|
| GET | `/health` | anyone | Says the server is up. It doesn't check the database. |
| GET | `/api/me` | any user | Who your key belongs to, and whether development mode is on |
| GET | `/api/individuals?q=&by=name\|id\|address\|offense&limit=&offset=` | analyst | Search. `by` defaults to `name`. Needs at least 2 characters. |
| GET | `/api/individuals/{ind_idn}` | analyst | One person: names and aliases, readable details (sex, race, height, ...), photo link and photo-check result, current and previous addresses, event timeline, and team entries |
| GET | `/api/individuals/{ind_idn}/offenses` | analyst | Offense history with readable descriptions, citation, status and place |
| POST | `/api/individuals/{ind_idn}/entries` | analyst | Add a note, sighting, address or report to a person. JSON: `{"entry_type": "note", "body": "..."}` |
| POST | `/api/entries` | analyst | Add an entry about someone who isn't in the registry (needs `subject_name`) |
| GET | `/api/entries` | analyst | Recent entries, newest first |
| GET | `/api/admin/health` | admin | Health page data: counts, last load, recent runs, removals, flagged photos and warnings |
| GET | `/api/admin/audit?start=&end=&actor=&action=&outcome=&format=json\|csv` | admin | The audit log. Defaults to the last 7 days. |

Roles go up in order: an admin can do everything a reviewer can, and a reviewer everything an analyst can. On this branch the reviewer role has no extra powers. It's kept so the `face-detection` branch can use it for reviewing matches.

### Example

```bash
curl -H "X-API-Key: $KEY" "http://127.0.0.1:8000/api/individuals?q=SMITH&by=name"
```

## Dashboard

http://127.0.0.1:8000/ is a single HTML page served by the API. There's no Node.js or build step. It has two tabs:

- **Search:** search by name, ID, address or offense, then click a row to see the person. The detail view shows their photo (or a warning if the DPS photo link is broken), aliases, addresses, timeline, offenses and your team's entries, with a form to add one.
- **Admin** (admins only): the health page and recent pipeline runs, and the audit log with a CSV download.

Your key is only kept in the page's memory, so reloading the page clears it.

## How it handles data

- Registry data is read through a read-only database connection. The API only writes to its own schemas: `audit`, `app`, `user_data`, plus the run log the scripts use.
- Street addresses are shown to logged-in users. There's no bulk export. Searches need at least 2 characters, a search that is only wildcards is refused, and results come 20 to 50 at a time.
- Every search, record view, entry and denied request is written to the audit log (`audit.event`). The log can't be edited or deleted.
- When a removal email is applied (`apply_removals.py`), that person's team entries, photo-check result and saved history are deleted too.
- Check the DPS terms and Texas law before using this outside the project team.
