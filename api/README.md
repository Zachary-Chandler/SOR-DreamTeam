# Griffin365 REST API

A FastAPI app over the `cleaned` registry data, plus the app's own data: team entries, face
matching, reviews, the audit log and the run log. It does **not** load the registry. Run
`SETUP.md` (or `DOCKER.md`) first.

## Start

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r api/requirements.txt
cp api/.env.example .env    # Windows: copy api\.env.example .env; then edit DATABASE_URL
python3 models/download_models.py          # face models, for /api/match (optional)
uvicorn api.main:app --reload
```

Open http://127.0.0.1:8000 for the dashboard, or http://127.0.0.1:8000/docs for the API.
On start-up the API creates its own schemas if they're missing (`docs/database/app_schema.sql`).

**Users:** create one per person with `python3 manage_users.py add NAME --role analyst|reviewer|admin`
and send the key as `X-API-Key`. Until the first user exists, the API runs in local development
mode (everyone is an admin). See `docs/SECURITY.md`.

**Production:** `uvicorn api.main:app --workers 4` behind HTTPS (`docker compose --profile https up`).
See `docs/SECURITY.md` and `docs/FACE_MATCH.md`.

## Endpoints

| Method | Endpoint | Role | Purpose |
|---|---|---|---|
| GET | `/health` | none | Server liveness (doesn't test the database) |
| GET | `/api/me` | any | Who the key belongs to, and whether dev mode is on |
| GET | `/api/individuals?q=&by=name\|id\|address\|offense&limit=&offset=` | analyst | Search (R4, F3). `name=` still works for name search |
| GET | `/api/individuals/{ind_idn}` | analyst | Detail (R6, F4): names, decoded person fields, photo URL and `photo_check` flag, current and previous addresses, event timeline, team entries, face-index status |
| GET | `/api/individuals/{ind_idn}/offenses` | analyst | Offense history with descriptions, citation, status, jurisdiction (R5) |
| POST | `/api/individuals/{ind_idn}/entries` | analyst | Add a note, sighting, address or report to a registrant (R1) |
| POST / GET | `/api/entries` | analyst | Entries about someone not in the registry (`subject_name`), and listing entries |
| POST | `/api/match` | analyst | Multipart `image`, `source=photo\|license\|cctv`, optional `camera`, `note`, `top_k`. Returns candidates with scores (R7, F6, F8) |
| GET | `/api/match/status` | analyst | Whether face matching is ready, and how many faces are indexed |
| GET | `/api/match/{id}`, `/api/match/{id}/image` | analyst | A past request and its (downscaled) image |
| GET | `/api/review/queue` | reviewer | Candidates waiting for a decision (R8, F9) |
| POST | `/api/review/{candidate_id}` | reviewer | `{"decision": "confirm"\|"reject", "note": "..."}`. 409 if already decided |
| GET | `/api/alerts?after=` | analyst | CCTV candidates at or above the threshold (R9, F10) |
| GET | `/api/admin/health` | admin | Health dashboard data (R10) |
| GET | `/api/admin/audit?start=&end=&actor=&action=&outcome=&format=json\|csv` | admin | Audit trail (R11) |

### Example

```bash
curl -H "X-API-Key: $KEY" "http://127.0.0.1:8000/api/individuals?q=SMITH&by=name"
curl -H "X-API-Key: $KEY" -F image=@photo.jpg -F source=photo http://127.0.0.1:8000/api/match
```

## Dashboard

http://127.0.0.1:8000/ is a single HTML page served by the API (no Node.js or build step). Tabs:

- **Search:** by name, ID, address or offense; click a row for the detail view. The detail view shows
  the photo (or a warning if the photo link is broken), aliases, addresses, timeline, offenses and
  team entries, with a form to add one.
- **Face match:** upload a photo or license and see the candidates.
- **Review queue** (reviewers): the submitted image next to the registrant's photo, with Confirm and Reject.
- **CCTV alerts:** updates every 10 seconds, and a badge counts new alerts.
- **Admin** (admins): health and recent runs, and the audit trail with CSV download.

Tabs are shown or hidden by role. Paste your key in the box at the top. It's held in memory only,
so reloading the page clears it.

## Data handling

- Registry reads go through a read-only database connection. The API writes only to its own schemas
  (`audit`, `app`, `user_data`, `facematch`).
- Street addresses are shown to logged-in staff (R6). No bulk export: searches need at least 2
  characters, a wildcard-only search is refused, and results are paged.
- Every search, view, match, review and denied request is logged in `audit.event`.
- Removal notices (`apply_removals.py`) also delete the person's face embedding, match candidates,
  team entries and history. Any copy of the data outside this database needs them applied too.
- Review DPS terms and Texas law before any use beyond the project team.
