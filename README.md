# Texas Sex Offender Registry: data pipeline

This project loads the public sex offender registry export from the Texas Department of Public Safety (DPS) into PostgreSQL, cleans it, keeps it up to date, and removes people when DPS tells us to. A small web app (API and dashboard) searches the cleaned data.

## Try it (fake data)

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/), running:

```
./demo/run_demo.sh           # loads 250 made-up people, dashboard at http://localhost:8001
./demo/run_demo.sh dryrun    # runs every step and prints a PASS/FAIL list
```

See `demo/README.md`.

## Set it up with real data

- **`DOCKER.md`**: easiest, only needs Docker Desktop.
- **`SETUP.md`**: install Postgres on your Mac and run the scripts directly.

You'll need a free TxDPS public website account to download the export.

## What's in here

| Part | What it does |
| --- | --- |
| `load_registry_pg.py`, `transform_to_cleaned.py` | Load the DPS export, then build the `cleaned` data the app uses (`docs/database/`) |
| `refresh.py`, `download_registry.py`, `run_daily.sh` | Keep the data up to date (`docs/REFRESH.md`) |
| `apply_removals.py`, `fetch_removal_emails.py` | Remove people DPS says were removed (`docs/database/REMOVALS.md`) |
| `check_photo_links.py` | Flag broken DPS photo links |
| `api/`, `manage_users.py` | Web API and dashboard, users and roles (`api/README.md`) |
| `demo/`, `tests/` | Fake-data demo, dry run and unit tests |

`docs/REQUIREMENTS.md` maps each sponsor requirement to where it's built.

## Rules

- **Never commit registry data or DPS emails.** `.gitignore` blocks zips, `data/` and `.eml` files.
- **Logins go in `.env` only** (gitignored).
- **Removal emails are a legal duty** (Texas Code of Criminal Procedure Ch. 62.251). Apply them as soon as they arrive.
- Texas law limits how registry information can be used. Read the DPS terms before sharing anything.
