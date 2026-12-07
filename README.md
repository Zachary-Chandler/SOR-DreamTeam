# Texas Sex Offender Registry: data pipeline

This project takes the public sex offender registry export from the Texas Department of Public Safety (DPS), loads it into a PostgreSQL database, cleans it, keeps it up to date, and removes people when DPS tells us to. It also has a small web app (an API plus a dashboard) to search the cleaned data.

> **Looking for face matching?** It lives on the [`face-detection`](../../tree/face-detection) branch. That branch has everything on `main` plus face matching (photo and license matching, the review queue, and CCTV alerts). `main` is only the data side.

## Try it in one command (fake data)

You don't need a DPS account or any real data to try it.

**With Docker** (you only need [Docker Desktop](https://www.docker.com/products/docker-desktop/), and it must be running):

```
./demo/run_demo.sh
```

This loads 250 made-up people through the whole pipeline and starts the dashboard at http://localhost:8001. Search for `SAMPLE`, `EXAMPLE` or `STUBBS`. See `demo/README.md` for more.

**To check that everything works**, run `./demo/run_demo.sh dryrun`. It runs every step on the fake data, checks the result after each one, and prints a PASS/FAIL list. See `demo/DRY_RUN.md`.

## What's in here

| File | What it does | More info |
| --- | --- | --- |
| `load_registry_pg.py` | Loads the DPS export zip into the database, in a schema called `sor` (the raw data) | this file |
| `transform_to_cleaned.py` | Builds the `cleaned` schema from `sor`. This is the data the app uses. | `docs/database/TRANSFORM.md` |
| `apply_removals.py` | Removes people listed in a DPS removal email, keeps a list of them so they stay removed, and has a `--status` health check | `docs/database/REMOVALS.md` |
| `check_photo_links.py` | Checks each person's DPS photo link and flags the ones that don't work | `docs/database/PHOTOS.md` |
| `refresh.py` | The regular update: load, clean and re-apply removals in one go, then record who was added, changed or dropped | `docs/REFRESH.md` |
| `download_registry.py` | Logs in to the DPS website with your account and downloads the newest export into `data/`, if it's new | `docs/REFRESH.md` |
| `fetch_removal_emails.py` | Checks Gmail for DPS removal emails, makes sure they really came from DPS, and applies new ones | `docs/database/REMOVALS.md` |
| `run_daily.sh` | Runs download → refresh → removal emails in order. Schedule it once a day. | `docs/REFRESH.md` |
| `api/` | The web API and dashboard: search, person details, team notes, admin health page and audit log | `api/README.md` |
| `manage_users.py` | Creates users and their API keys (roles: analyst, reviewer, admin) | `docs/SECURITY.md` |
| `inspect_registry.py` | Lists the files in an export zip with their line counts and a masked first line (no personal data shown) | |
| `ops_log.py` | Helper the other scripts use to log each run (shown on the admin page) | |
| `demo/` | Fake-data generator, one-command demo and the dry-run test | `demo/README.md` |
| `tests/` | Unit tests. No database needed: `python3 -m unittest discover tests` | |
| `docker-compose.yml`, `docker/` | Runs Postgres, the API and the scripts in Docker | `DOCKER.md` |

`docs/REQUIREMENTS.md` lists each sponsor requirement and where it is built.

## Set it up with real data

Pick one:

- **`DOCKER.md`**: you only need Docker Desktop. This is the easiest way.
- **`SETUP.md`**: install Postgres on your Mac and run the scripts directly.

Both cover first-time setup, the regular refresh, and removal emails. The rest of this file explains the loader in more detail.

## Read this first

- **Never commit registry data.** Everyone downloads the export themselves from DPS. `.gitignore` already blocks zip files, `data/` and `.eml` files. Keep it that way.
- **Logins go in `.env` only.** The DPS website login and the Gmail app password live in `.env` in the repo root, which is gitignored. Never put them in any other file.
- **Removal emails are a legal duty.** When DPS emails that someone was removed from the registry, we must remove them from our copy (Texas Code of Criminal Procedure Ch. 62.251). Run `apply_removals.py` as soon as one arrives (see `SETUP.md`). Never commit these emails. They contain names and dates of birth.
- Texas law limits how registry information can be used. For example, you can't use it to harass someone. Read the terms you accept when you create your DPS account before you share anything.
- Not everyone on the registry is in the public data. DPS says only fingerprints can positively link a person to a record. The export changes twice a week, so always note which download you are using.

## What you need

- PostgreSQL 18 and its `psql` command on your PATH. The scripts run `psql` for you. `docs/database/schema.sql` uses a psql 18 feature, so older versions won't work for the `cleaned` schema.
- Python 3.8 or newer. The pipeline scripts only use Python's standard library. The API needs a few packages: `pip install -r api/requirements.txt`.
- A free account on the TxDPS public website, to download the export.

## Load the export (quick version)

1. Download the export from https://sor.dps.texas.gov (Download Registry). You get a file like `20261007_DATA-CURRENT.zip`. Don't unzip it. (Or let `download_registry.py` do it. See `docs/REFRESH.md`.)
2. Create the database: `createdb sor`
3. Load it:
   ```
   python3 load_registry_pg.py 20261007_DATA-CURRENT.zip postgresql://localhost/sor
   ```
   It prints one line per table and `Done` at the end.
4. Keep going with `SETUP.md` to build `cleaned` and re-apply removals. **This step matters.** A fresh load can bring back people DPS told us to remove, until `apply_removals.py --reapply` runs.

You can leave out the `postgresql://...` part. The scripts then use the standard `PG*` environment variables (`PGHOST`, `PGDATABASE`, ...), which is what the Docker setup does.

### Check it worked

```
psql sor -c '\dt sor.*'
psql sor -c 'SELECT count(*) FROM sor."PERSON"'
psql sor -c 'SELECT * FROM sor._load_info'
```

Table names in `sor` need double quotes and the exact capital letters, like `sor."PERSON"`. For the 2026-10-07 export we got about 30 tables, 108,280 rows in `PERSON` and 161,562 in `Offense`. The full load took about 10 seconds on our laptop.

## How the loader works

- It reads the tab-separated `.txt` files straight from the zip.
- It gets column names and types from the `SqlBcpFormatFiles/*.xml` files in the zip.
- It removes NUL bytes from rows, because Postgres can't store them, and tells you how many rows it changed.
- If any value in a column doesn't fit the type DPS says it should be, that column is stored as text and a `WARNING` is printed.
- It skips macOS junk files, the documentation folder and the duplicate social-network data.
- It adds an index on every column whose name ends in `id`, and writes a `sor._load_info` table with the zip name and load time.
- It builds the new data in a separate schema (`sor_new`) and swaps it in at the end in one step. Anyone using the database sees either the old data or the new data, never half of each. If a run fails, the next run cleans up the half-built `sor_new` by itself.

## Known open questions

- Some tables have NUL bytes in a lot of rows (for example 112,717 of 161,562 `Offense` rows). If DPS uses NUL as a real value, removing it changes the meaning. We haven't checked this yet.
- 18 rows in `OFF_CODE_SOR` have a date in `VER_NBR`, which DPS says is a number, so that column is stored as text. Check those rows aren't shifted.
- `OFF_CODE_SOR.txt` has 8,219 lines but 8,213 rows load. We haven't looked at the 6 that don't.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `command not found: createdb` or `psql` | Postgres isn't on your PATH. See "What you need" in `SETUP.md`. |
| `could not connect to server` | Postgres isn't running. Start it (`brew services start postgresql@18`, or open Postgres.app). |
| `relation "sor.PERSON" does not exist` | Add the double quotes (`sor."PERSON"`), and check the loader printed `Done`. |
| `extra data after last expected column` | You have an old copy of the loader. Pull the latest code. |

## Before building anything public

- Anything that shows registry data must read from `cleaned`, never `sor`.
- Any copy of the data outside this database (an export or a deployed copy) needs removal emails applied to it too.
