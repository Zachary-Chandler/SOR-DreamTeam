# Requirements: where each one is built

Each sponsor requirement ("Dream team requirements", signed 2026-09-20), and where it's built and tested. **Dry run** means a check in `demo/dry_run.py` (71 checks on fake data; see `demo/DRY_RUN.md`).

Status: **Done** = built and tested. **Partial** = built, with a gap explained in the notes. **face-detection branch** = built on the [`face-detection`](../../../tree/face-detection) branch, not on `main`.

## Features

| # | Feature | Status | Where | Tested by |
| --- | --- | --- | --- | --- |
| F1 | One-time SOR import | Done | `load_registry_pg.py` (raw `sor`), `transform_to_cleaned.py` (`cleaned`: base and alias names, events linked) | Dry run steps 3-4. Real export: 108,280 people loaded in about 10 s on our laptop |
| F2 | Biweekly update & diff | Done | `refresh.py`: compares each person with the previous export and writes changes to `ops.change`; history kept in `history.*` | Dry run step 12 (exactly 1 added, 2 changed, 1 dropped) |
| F3 | Search & browse UI | Done | Dashboard Search tab; `GET /api/individuals?q=&by=name\|id\|address\|offense`; codes shown as readable labels from `cleaned.code_label` / `place_label` | Dry run steps 7, 13 |
| F4 | Offender detail view | Done | Dashboard detail panel: photo, aliases, current and previous addresses, offense history, event timeline, team entries | Dry run step 13 |
| F5 | Vectorized photo store | face-detection branch | | |
| F6 | Face Match API | face-detection branch | | |
| F7 | Scaling & performance | face-detection branch | The target in the requirement is for face-match requests | |
| F8 | Driver's license lookup | face-detection branch | | |
| F9 | Reviewer overflow | face-detection branch | | |
| F10 | CCTV client (proof of concept) | face-detection branch | | |

## User stories

| # | Story | Pri | Status | Where | Notes |
| --- | --- | --- | --- | --- | --- |
| R1 | Users add their own data | 1 | Done | `POST /api/individuals/{id}/entries`, `POST /api/entries` (someone not in the registry); stored in `user_data.entry` | Kept apart from DPS data, so a refresh never touches it. Removal emails delete entries about removed people. Dry run step 13. |
| R2 | Biweekly updates | 1 | Done | `download_registry.py` (logs in to DPS and downloads), `refresh.py` (loads and compares), `run_daily.sh` + scheduler (`docs/REFRESH.md`) | The DPS login is kept in `.env` (gitignored). Tested against the live DPS site: the 2026-12-02 export downloaded and loaded (108,674 people). Downloading by hand still works. |
| R3 | Apply email status change | 2 | Done | `apply_removals.py`; `fetch_removal_emails.py` finds the emails in Gmail, checks they came from DPS, and applies them | Dry run steps 8-11; `tests/test_fetch_removal_emails.py`. Not yet run against a live Gmail inbox (needs your app password). |
| R4 | Search by name / ID | 1 | Done | Search tab; `by=name` / `by=id` (also address and offense) | Dry run steps 7, 13 |
| R5 | Readable offenses and places | 1 | Done | `cleaned.offense_detail` view: description, citation, status, category, jurisdiction. Person fields are shown as words too. | DPS's `COS` event code has no description in the export, so it's shown as the raw code. |
| R6 | Photo, address history, timeline | 1 | Done | Detail view; `history.address` and `history.event` | DPS only ships the current address and latest event, so history builds up from one refresh to the next, starting with the first. Dry run steps 12-13. |
| R7 | Submit items for matching | 2 | face-detection branch | | Text-only reports can go in as R1 entries on `main`. |
| R8 | Review a candidate match | 1 | face-detection branch | | |
| R9 | CCTV alert | 3 | face-detection branch | | |
| R10 | Health dashboard | 2 | Done | Admin tab; `GET /api/admin/health` | Counts, last load, recent runs and how they went, removals, flagged photos, and warnings (for example, no refresh in 16 days). Dry run step 14. |
| R11 | Audit trail | 2 | Done | Admin tab; `GET /api/admin/audit` (JSON or CSV); `audit.event` (can't be changed or deleted) | Dry run step 14 |
| R12 | Unresolved photo links | 2 | Done | `check_photo_links.py`; warning in the detail view | Dry run step 6 |

## Non-functional

| # | Requirement | Status | Notes |
| --- | --- | --- | --- |
| NF1 | Confidence score documented | face-detection branch | |
| NF2 | Fairness by subgroup | face-detection branch | |
| NF3 | Encryption in transit | Done (deploy step) | HTTPS through Caddy (`--profile https`) or uvicorn with a certificate; HSTS header (`docs/SECURITY.md`). DPS downloads and photo checks use https. Use `sslmode=require` if the database is on another machine. |
| NF4 | 20 queries/s under load test | face-detection branch | The target is for face-match requests |
| NF5 | Chrome, Edge, Safari on Windows and macOS | Partial | Plain HTML/CSS/JS, no build step, no browser-specific features. **Only tested in Chrome on macOS.** Safari, Edge and Windows still need a manual check. |

## Things we did differently

- **"SQL Server"** in the user profile: the project uses PostgreSQL, as the platform line says.
- **Pinecone and SageMaker** apply to face matching. See `docs/REQUIREMENTS.md` on the `face-detection` branch.
