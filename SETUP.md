# Local setup (Mac, no Docker)

> Prefer Docker? `DOCKER.md` does the same thing and only needs Docker Desktop.

This gets the whole pipeline running on your Mac. The DPS export is loaded into schema `sor`, cleaned into schema `cleaned`, and people from DPS removal emails are removed from both. Three scripts do the main work:

1. **Load** (`load_registry_pg.py`, Roman) loads the DPS zip into `sor`.
2. **Clean** (`transform_to_cleaned.py`, Zach) builds `cleaned` from `sor`.
3. **Removals** (`apply_removals.py`, Kavan) deletes people DPS says must be removed, and remembers them so they stay removed. Details: `docs/database/REMOVALS.md`.

## What you need

- macOS with [Homebrew](https://brew.sh)
- PostgreSQL 18. Older versions can't read `docs/database/schema.sql`.
  ```
  brew install postgresql@18
  brew services start postgresql@18
  ```
- `psql` on your PATH:
  ```
  echo 'export PATH="/opt/homebrew/opt/postgresql@18/bin:$PATH"' >> ~/.zshrc
  source ~/.zshrc
  psql --version          # should say 18
  ```
- Python 3.8 or newer. The pipeline scripts need nothing else.
- For the API and dashboard only:
  ```
  python3 -m venv .venv
  .venv/bin/pip install -r api/requirements.txt
  ```
- A free TxDPS account, to download the export zip from https://sor.dps.texas.gov (Download Registry)

## First time

```
createdb sor
```

That's all. The clean step creates the `cleaned` schema itself.

## Every refresh (about every 2 weeks)

Save the new zip in the `data/` folder (it's gitignored), or let `python3 download_registry.py` download it for you (see "Automatic" below). Then run:

```
python3 refresh.py postgresql://localhost/sor
```

This loads the newest zip in `data/`, cleans it and re-applies removals. It also records who was added, changed or dropped since the last refresh, and keeps old addresses and events. If you run it again on the same zip, it sees that zip was already loaded and does nothing. To run it on a schedule, see `docs/REFRESH.md`.

Add `--photo-check` to also check DPS photo links at the end. The first check visits about 100,000 photo links on the DPS site, so read `docs/database/PHOTOS.md` first. It explains how to spread that over several runs with `--limit`.

You can also run the steps one at a time:

```
# 1. Load the zip into `sor`
python3 load_registry_pg.py data/20261007_DATA-CURRENT.zip postgresql://localhost/sor

# 2. Build `cleaned` from `sor`. This also re-applies removals to `cleaned`.
python3 transform_to_cleaned.py postgresql://localhost/sor

# 3. Re-apply removals to `sor` (step 1 rebuilt it from the zip)
python3 apply_removals.py --reapply postgresql://localhost/sor

# 4. Optional: check DPS photo links and flag broken ones (docs/database/PHOTOS.md)
python3 check_photo_links.py postgresql://localhost/sor
```

Until the first removal email has been applied, step 3 prints `no ledger found ... nothing to reapply`. That's normal.

The one-at-a-time steps don't record what changed. Only `refresh.py` does that.

## Automatic: download, refresh and removal emails every day

Three scripts can do the routine above for you:

- `download_registry.py` logs in to the DPS website and downloads a new export into `data/`.
- `refresh.py` loads it.
- `fetch_removal_emails.py` checks Gmail for DPS removal emails and applies them.

1. Create `.env` in the repo root (it's gitignored) from the example, and fill in the `SOR_*` and `GMAIL_*` lines:
   ```
   cp api/.env.example .env
   chmod 600 .env
   ```
   `GMAIL_APP_PASSWORD` is a Gmail app password, not your normal password. How to make one: `docs/database/REMOVALS.md`.
2. Test each part. These change nothing:
   ```
   python3 download_registry.py --check
   python3 fetch_removal_emails.py postgresql://localhost/sor --check
   ```
3. Run everything once:
   ```
   ./run_daily.sh postgresql://localhost/sor
   ```
4. Schedule it once a day with launchd (Mac) or cron: `docs/REFRESH.md`.

## Users (for the API)

```
python3 manage_users.py postgresql://localhost/sor add yourname --role admin
```

This prints your API key once. Save it. Then start the API (`api/README.md`) and paste the key into the box at the top of the dashboard. More on roles and HTTPS: `docs/SECURITY.md`.

## Check it worked

```
psql sor -c 'SELECT count(*) FROM cleaned.individual'
psql sor -c 'SELECT count(*) FROM cleaned.offense'
psql sor -c 'SELECT * FROM sor._load_info'
python3 apply_removals.py --status postgresql://localhost/sor     # health check
```

`--status` shows whether `sor` and `cleaned` exist, how many people are in each, the last load, how many people have been removed, and the last photo check.

Unit tests (no database needed): `python3 -m unittest discover tests`

To test everything end to end on fake data, see `demo/DRY_RUN.md`.

## When a DPS removal email arrives

DPS emails a list of people who must be removed from any copy of the registry we keep (Texas Code of Criminal Procedure Ch. 62.251). The email comes from `TxSOR@dps.texas.gov` with the subject "Removal from Texas Sex Offender Registry". Apply it as soon as it arrives. Don't wait for the next refresh.

If you set up `fetch_removal_emails.py` (above), it finds and applies these for you. It also checks the email really came from DPS. To do one by hand:

1. In Gmail, open the email, click ⋮ → **Download message**. Save the `.eml` file **outside the repo**, for example in `~/Downloads`. It has real names and dates of birth. (Saving just the email text as a `.txt` file also works.)
2. Run:
   ```
   python3 apply_removals.py ~/Downloads/notice.eml postgresql://localhost/sor --dry-run   # optional: preview, changes nothing
   python3 apply_removals.py ~/Downloads/notice.eml postgresql://localhost/sor             # remove them
   ```
3. Delete the `.eml` file afterwards, or keep it somewhere private if the team needs a record.

The script prints 5 steps:

```
[1/5] database ok (sor 108280, cleaned 108280 individuals; ledger has 158 people)
[2/5] parsed 158 people from the notice
[3/5] 93 of 158 are in the database (sor 93, cleaned 93); the rest are already gone from the export
[4/5] deleted 1234 rows:
      ...one line per table...
[5/5] confirmed: none of the 158 people are left in sor or cleaned, and all 158 are in the ledger. Done.
```

What to watch for:

- **Step 1** stops if the database can't be reached, or if `sor` or `cleaned` hasn't been loaded yet. Nothing is changed.
- **Step 3** `WARNING ... notice says ...` means the last name in the email doesn't match the database for that DPS number. The person is still removed, because the DPS number is what counts. Take a quick look in case the email is wrong.
- **Step 5** `PARTIAL` means someone is still in the database. Their DPS numbers are listed. Run the same command again and read any error above it.

Exit codes: `0` done, `1` error (database not ready, psql problem, can't read the file), `2` refused (no people found in the file, or more than `--max` people, default 1000), `3` removed but someone was missed.

Good to know:

- Only the DPS number is used to find people. Names and birth dates from the email are only used for the warning, and are never saved.
- The removal list is saved in `removals.removed_individual`. That schema is never rebuilt, so a refresh can't bring removed people back.
- The removal also deletes that person's team notes, photo-check result and saved address/event history.
- It's safe to run the same email twice.
- The script doesn't check who sent the email. Only run it on real DPS emails.
- Using Docker? It's the same commands with `docker compose run --rm pipeline ...` in front. See `DOCKER.md`.
