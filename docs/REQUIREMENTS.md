# Requirements traceability

Each sponsor requirement ("Dream team requirements", signed 2026-09-20) and where it's built and
tested. **Dry run** means a check in `demo/dry_run.py` (85 checks, run on fake data;
see `demo/DRY_RUN.md`).

Status: **Done** = built and tested. **Partial** = built, with a gap described in the Notes column.

## Features

| # | Feature | Status | Where | Tested by |
| --- | --- | --- | --- | --- |
| F1 | One-time SOR import | Done | `load_registry_pg.py` (raw `sor`), `transform_to_cleaned.py` (`cleaned`: base/supplemental names, events linked) | Dry run steps 3-4; real export: 108,280 people in about 10 s |
| F2 | Biweekly update & diff | Done | `refresh.py`: per-person fingerprint diff into `ops.change`; history kept in `history.*`; only changed photos are re-checked or re-embedded | Dry run step 12 (exactly 1 added, 2 changed, 1 dropped) |
| F3 | Search & browse UI | Done | Dashboard Search tab; `GET /api/individuals?q=&by=name\|id\|address\|offense`; decoded labels from `cleaned.code_label` / `place_label` | Dry run steps 7, 14 |
| F4 | Offender detail view | Done | Dashboard detail panel: photo, aliases, current and previous addresses, offense history, event timeline, team entries | Dry run step 14; screenshot check |
| F5 | Vectorized photo store | Done | `embed_faces.py` → `facematch.face` (128-d SFace embeddings); local in-memory index behind the `VectorStore` interface | Dry run step 13; `tests/test_facematch.py` |
| F6 | Face Match API | Done | `POST /api/match` → ranked candidates with scores | Dry run step 14 |
| F7 | Scaling & performance | Done | Multiple uvicorn workers; Caddy load balancing (`least_conn`); embedding cache by image hash | `loadtest_match.py`: 237-360 matches/s (see NF4) |
| F8 | Driver's license lookup | Done | `source=license`: the largest face on the card (the portrait) goes through the same pipeline | Dry run step 14 (sample card matches at 0.92) |
| F9 | Reviewer overflow | Done | Every candidate at or above the threshold is `pending` until a reviewer confirms or rejects it; logged with the reviewer's name | Dry run step 14 |
| F10 | CCTV client (proof of concept) | Done | `cctv_client.py` (webcam, stream, video file or folder); alerts in the dashboard's CCTV tab | Dry run step 14; tested on a frames folder and an mp4 |

## User stories

| # | Story | Pri | Status | Where | Notes |
| --- | --- | --- | --- | --- | --- |
| R1 | Users add their own data | 1 | Done | `POST /api/individuals/{id}/entries`, `POST /api/entries` (a person not in the registry); `user_data.entry` | Kept apart from DPS data, so a refresh never touches it. Removal notices delete entries about removed people. |
| R2 | Biweekly updates | 1 | Partial | `refresh.py` + scheduler (`docs/REFRESH.md`) | Checking, diffing and ingesting are automatic. **Downloading isn't:** the export is behind a DPS login, so someone drops the zip into `data/` (agreed with the team; we don't store the DPS password). |
| R3 | Apply email status change | 2 | Done | `apply_removals.py` | Dry run steps 8-11 |
| R4 | Search by name / ID | 1 | Done | Search tab; `by=name` / `by=id` (also address, offense) | Dry run steps 7, 14 |
| R5 | Readable offenses and places | 1 | Done | `cleaned.offense_detail` view: description, citation, status, category, jurisdiction. Person fields decoded too. | DPS's `COS` event code has no decode in the export; shown raw. |
| R6 | Photo, address history, timeline | 1 | Done | Detail view; `history.address` and `history.event` | DPS ships only the current address and latest event, so the history builds up from refresh to refresh, starting with the first one. |
| R7 | Submit items for matching | 2 | Done | Face match tab; `POST /api/match` (photo or license) with a note | Saved as a request with the image (`facematch.request`). Text-only reports go in as R1 entries. |
| R8 | Review a candidate match | 1 | Done | Review queue tab (reviewer role) | Can't review your own submission; a decided candidate can't be re-decided (409). |
| R9 | CCTV alert | 3 | Done | CCTV alerts tab: frame, registrant, photo, score; polls every 10 s | Alerts appear as soon as a frame clears the threshold, marked "waiting for a reviewer", and change to "confirmed" when a reviewer confirms. Security staff see possible matches right away, and no alert counts as an identification until confirmed. |
| R10 | Health dashboard | 2 | Done | Admin tab; `GET /api/admin/health` | Counts, last load, recent runs and their outcomes, removals, flagged photos, face index, review backlog, match errors and latency, warnings (for example no refresh in 16 days). |
| R11 | Audit trail | 2 | Done | Admin tab; `GET /api/admin/audit` (JSON or CSV), `audit.event` (append-only) | Dry run step 15 |
| R12 | Unresolved photo links | 2 | Done | `check_photo_links.py`; flag in the detail view | Dry run step 6. `embed_faces.py` also flags photos it can't fetch (`fetch_failed`) or that have no face. |

## Non-functional

| # | Requirement | Status | Evidence |
| --- | --- | --- | --- |
| NF1 | Confidence score documented | Done | `docs/FACE_MATCH.md`: what the score is, what ranges mean, why the threshold is 0.50, what the reviewer sees |
| NF2 | Fairness by subgroup | Partial | `evaluate_matching.py` reports false match / false non-match rates by sex × race and flags any group at more than twice the overall rate. **Not yet run on the real photos:** that needs `embed_faces.py` against DPS (about 108,000 downloads). The demo data is too small to show anything. |
| NF3 | Encryption in transit | Done (deploy step) | HTTPS through Caddy (`--profile https`) or uvicorn TLS; HSTS; tested with a self-signed certificate (`docs/SECURITY.md`). DPS downloads and photo fetches are https. Embeddings stay inside the database connection; use `sslmode=require` if the database is on another host. |
| NF4 | 20 queries/s under load test | Done | `loadtest_match.py`: 237-360 matches/s, p95 63 ms, 0 errors, 108,005 faces in the index, distinct images (no cache help), 4 workers on a 10-core laptop |
| NF5 | Chrome, Edge, Safari on Windows and macOS | Partial | Plain HTML/CSS/JS, no build step, no browser-specific APIs; layout checked at desktop and 390 px phone widths with no horizontal scrolling. **Tested only in Chrome on macOS** (headless). Safari and Edge, and Windows, still need a manual check. |

## System requirements we did differently

- **Vector database (Pinecone) and SageMaker:** we run the open-source models locally and keep the vectors in
  Postgres plus an in-memory index (the team chose "local first, swappable"). It meets the 20 queries/s
  target on a laptop CPU with no GPU, and no data leaves our machines. `docs/FACE_MATCH.md` says how
  to swap in Pinecone.
- **"SQL Server"** in the user profile: the project uses PostgreSQL, as the platform line says.
