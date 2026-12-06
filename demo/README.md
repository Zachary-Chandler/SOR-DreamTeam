# Demo: try the whole pipeline on fake data

This folder lets anyone run the full system (raw load → cleaning → removal notices → API and dashboard) **without a DPS account and without any real registry data**. Every person in the demo is made up.

## Quick start (Docker)

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/), and it has to be running.

```
./demo/run_demo.sh            # build, generate fake data, load and clean it (about a minute the first time)
```

Then open **http://localhost:8001** and search for `SAMPLE`, `EXAMPLE` or `STUBBS`. Click a row to see that person's names, aliases and offenses.

| Command | What it shows |
| --- | --- |
| `./demo/run_demo.sh` | The refresh routine: raw load (`load_registry_pg.py`), the cleaning transform (`transform_to_cleaned.py`) with its raw vs. cleaned row-count report, and the removal ledger being re-applied |
| `./demo/run_demo.sh remove` | A DPS removal notice being applied: a dry-run preview, then the 5-step removal with confirmation. Search for the removed names afterward and they're gone |
| `./demo/run_demo.sh` (again) | A full refresh. Removed people **stay** removed, because the ledger is re-applied |
| `./demo/run_demo.sh dryrun` | The whole thing as an automated acceptance test: load, clean, API, removal, refresh, with a PASS/FAIL check after every step. See `DRY_RUN.md` |
| `./demo/run_demo.sh status` | Database health check: schemas, row counts, last load, ledger size |
| `./demo/run_demo.sh test` | Unit tests for the removal-notice parser |
| `./demo/run_demo.sh down` | Stops the demo and deletes its database |

The demo runs as a separate Docker Compose project (`sor-demo`) on ports 5434 (Postgres) and 8001 (API). It can't overwrite a real database loaded with `docker compose up`. To use other ports, set `DEMO_DB_PORT` and `DEMO_API_PORT`.

## Without Docker

You need Postgres 18 and `psql` installed, as described in `SETUP.md`. These commands use a separate `sor_demo` database:

```
python3 demo/make_demo_data.py                      # writes data/demo/ (gitignored)
createdb sor_demo
psql sor_demo -f docs/database/schema.sql
python3 load_registry_pg.py data/demo/DEMO-FAKE_DATA.zip postgresql://localhost/sor_demo
python3 transform_to_cleaned.py postgresql://localhost/sor_demo
python3 apply_removals.py data/demo/demo_removal_notice.txt postgresql://localhost/sor_demo --dry-run
python3 apply_removals.py data/demo/demo_removal_notice.txt postgresql://localhost/sor_demo
DATABASE_URL=postgresql://localhost/sor_demo uvicorn api.main:app     # needs: pip install -r api/requirements.txt
dropdb sor_demo                                     # when done
```

## What's in the fake data

`make_demo_data.py` writes a zip with the same layout as the DPS export: tab-delimited `.txt` tables plus `SqlBcpFormatFiles/*.xml`. The loader treats it exactly like the real file.

- 250 people with clearly fictional surnames (SAMPLE, EXAMPLE, PLACEHOLDER, ...). About 30% have an alias.
- 1 to 3 offenses each, plus birth dates, addresses, registration events and a few education records.
- DPS numbers in the `99xxxxxx` range.
- No photo rows, so the dashboard never tries to load a real person's DPS photo for a fake number.
- `demo_removal_notice.txt` is in the DPS email format and lists 3 of the fake people.

The output is the same on every run because the random seed is fixed. Use `--people N` for a different size.

## Using the real data instead

Follow `DOCKER.md` or `SETUP.md`. The real export comes from https://sor.dps.texas.gov with a free account. It must never be committed to this repo.
