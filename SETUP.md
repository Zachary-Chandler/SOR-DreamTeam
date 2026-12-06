# Local setup

> Prefer Docker? `DOCKER.md` runs the same pipeline with nothing installed but Docker Desktop.

This covers getting a full local copy of the pipeline running: raw export -> `sor` schema -> `cleaned` schema, with DPS removal notices applied to both. Three scripts, three owners:

1. **Raw load** (`load_registry_pg.py`, Roman) — loads the DPS export zip into schema `sor`.
2. **Cleaning transform** (`transform_to_cleaned.py`, Zach) — builds the `cleaned` schema from `sor`.
3. **Removal notices** (`apply_removals.py`, Kavan) — deletes people DPS says must be removed, and keeps a ledger so they stay removed. How it works: `docs/database/REMOVALS.md`.

## Requirements

- macOS with [Homebrew](https://brew.sh)
- PostgreSQL 18 (matches the version `docs/database/schema.sql` was dumped from — an older major version will reject some of its `SET` options): `brew install postgresql@18 && brew services start postgresql@18`
- `psql` on your PATH:
  ```
  echo 'export PATH="/opt/homebrew/opt/postgresql@18/bin:$PATH"' >> ~/.zshrc
  source ~/.zshrc
  ```
- Python 3.8+. The pipeline scripts need nothing else. For the API, the dashboard and face matching: `python3 -m venv .venv && .venv/bin/pip install -r api/requirements.txt`
- A free TxDPS Public Website account, to download the export zip from https://sor.dps.texas.gov (Download Registry)

## First-time setup

```
createdb sor
psql sor -f docs/database/schema.sql          # creates the `cleaned` schema
```

## Every refresh cycle (~every 2 weeks)

The one-command way: save the new zip in `data/` and run

```
.venv/bin/python refresh.py postgresql://localhost/sor --photo-check --embed
```

That runs the four steps below, then records who was added, changed or dropped, and keeps address
and event history (R2). To schedule it, see `docs/REFRESH.md`. The steps, if you'd rather run them
one at a time:

```
# 1. Raw load (Roman's loader) - replaces schema `sor` with the new export, zero downtime
python3 load_registry_pg.py 20261007_DATA-CURRENT.zip postgresql://localhost/sor

# 2. Cleaning transform - rebuilds schema `cleaned` from the latest `sor` data, zero downtime.
#    Also re-applies the removal ledger, so removed people never come back into `cleaned`.
python3 transform_to_cleaned.py postgresql://localhost/sor

# 3. Re-apply the removal ledger to `sor` (step 1 rebuilt it from the export)
python3 apply_removals.py --reapply postgresql://localhost/sor

# 4. Check the DPS photo links and flag the broken ones (R12; docs/database/PHOTOS.md)
python3 check_photo_links.py postgresql://localhost/sor
```

Step 3 prints `no ledger found ... nothing to reapply` until the first removal notice has been applied; that's fine.

### Face matching (once, then `--embed` keeps it current)

```
.venv/bin/python models/download_models.py                  # about 40 MB
.venv/bin/python embed_faces.py postgresql://localhost/sor  # first run fetches every DPS photo
.venv/bin/python evaluate_matching.py postgresql://localhost/sor   # accuracy/fairness report (NF2)
```

### Users

```
python3 manage_users.py postgresql://localhost/sor add yourname --role admin    # prints your API key once
```

Then start the API (`api/README.md`) and paste the key into the dashboard. Roles and HTTPS: `docs/SECURITY.md`.

## Verify

```
psql sor -c '\dt sor.*'
psql sor -c '\dt cleaned.*'
psql sor -c 'SELECT COUNT(*) FROM cleaned.individual'
psql sor -c 'SELECT COUNT(*) FROM cleaned.offense'
psql sor -c '\d cleaned.registration_event'   # one of the layout tables; see docs/database/LAYOUT.md
psql sor -c 'SELECT * FROM sor._load_info'
psql sor -c 'SELECT count(*) FROM removals.removed_individual'   # after the first removal notice
psql sor -c 'SELECT * FROM removals.notice ORDER BY applied_at'
```

Tests (no database needed): `python3 -m unittest discover tests`

Database health check (schemas present, row counts, last load, ledger size): `python3 apply_removals.py --status postgresql://localhost/sor`

## Removing people per DPS removal notices

DPS emails a list of people who must be removed from any registry copy we maintain (Texas Code of Criminal Procedure Ch. 62.251). The email comes from `TxSOR@dps.texas.gov` with the subject "Removal from Texas Sex Offender Registry". Apply each one as soon as it arrives; don't wait for the next refresh. It's one script, run by hand. There's no n8n, scheduler, or approval email.

1. Download the email from Gmail (⋮ → Download message, gives a `.eml`) to somewhere **outside the repo**, such as `~/Downloads`. It lists real names and dates of birth; `.gitignore` excludes `*.eml` as a backstop. Saving just the body as a `.txt` also works.
2. Run it:

```
python3 apply_removals.py --status postgresql://localhost/sor                             # optional: is the database ready?
python3 apply_removals.py ~/Downloads/notice.eml postgresql://localhost/sor --dry-run   # optional: preview, changes nothing
python3 apply_removals.py ~/Downloads/notice.eml postgresql://localhost/sor             # remove them
```

One run does five steps and prints a line for each:

```
[1/5] database ok (sor 108280, cleaned 108280 individuals; ledger has 158 people)
[2/5] parsed 158 people from the notice
[3/5] 93 of 158 are in the database (sor 93, cleaned 93); the rest are already gone from the export
[4/5] deleted 1234 rows: ...per table...
[5/5] confirmed: none of the 158 people are left in sor or cleaned, and all 158 are in the ledger. Done.
```

- **Step 1** stops the run if the database is unreachable or `sor`/`cleaned` haven't been loaded yet. Nothing is changed.
- **Step 3** `WARNING ... notice says ...` means the surname in the email doesn't match the database for that DPS number. The person is still removed (the DPS number is the key); glance at it in case the email is wrong.
- **Step 5** `PARTIAL` (exit code 3) lists the DPS numbers still present. Re-run the same command and look at any error above it.

3. Delete the `.eml` once it's applied, or keep it somewhere private if the team needs a paper trail.

Exit codes: `0` done, `1` error (database not ready, psql, unreadable file), `2` refused (no records in the file, or more than `--max` people, default 1000), `3` applied but someone was missed.

- Keyed on `dps_nbr` only (zero-padded to 8 digits). Names and dates of birth in the email are used for a warning on mismatch and are never stored.
- Deletes from `cleaned` and `sor` in one transaction, and records the DPS numbers in a ledger, `removals.removed_individual`, which lives outside both rebuilt schemas.
- `transform_to_cleaned.py` re-applies the ledger to `cleaned_new` before the swap, so a refresh never brings a removed person back into `cleaned`. After each raw load, run `python3 apply_removals.py --reapply postgresql://localhost/sor` to clear them from `sor` as well.
- Safe to re-run with the same notice.
- The script does not check who sent the email. Only run it on the real DPS email.
- Anything outside this database that holds registry data (exports, a deployed copy for the API) needs the same notice applied there too.
- Using Docker instead? Same commands via `docker compose run --rm pipeline ...`; see `DOCKER.md`.
