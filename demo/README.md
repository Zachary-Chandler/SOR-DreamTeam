# Demo: try the pipeline on fake data

This folder lets anyone run the whole system (load → clean → removal emails → API and dashboard) **without a DPS account and without any real registry data**. Every person in the demo is made up.

## Quick start (Docker)

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/), and it has to be running.

```
./demo/run_demo.sh
```

The first time takes a minute or two (it builds the containers). Then open **http://localhost:8001** and search for `SAMPLE`, `EXAMPLE` or `STUBBS`. Click a row to see that person's names, aliases and offenses.

| Command | What it does |
| --- | --- |
| `./demo/run_demo.sh` | Makes the fake data, then runs the load (`load_registry_pg.py`), the clean step (`transform_to_cleaned.py`, which prints raw vs cleaned row counts) and re-applies removals |
| `./demo/run_demo.sh remove` | Applies a fake DPS removal email: first a preview, then the real 5-step removal. Search for those names afterwards and they're gone. |
| `./demo/run_demo.sh` (again) | A full reload. The removed people **stay** removed, because the removal list is re-applied. |
| `./demo/run_demo.sh dryrun` | The automated test: runs every step and checks the result, then prints PASS/FAIL. See `DRY_RUN.md`. |
| `./demo/run_demo.sh status` | Database health check: schemas, row counts, last load, removal list size |
| `./demo/run_demo.sh test` | Runs all the unit tests |
| `./demo/run_demo.sh down` | Stops the demo and deletes its database |

The demo runs as its own Docker project (`sor-demo`) on ports 5434 (Postgres) and 8001 (API), so it can't touch a real database you loaded with `docker compose up`. To use other ports, set `DEMO_DB_PORT` and `DEMO_API_PORT`.

No users are created by `./demo/run_demo.sh`, so the dashboard opens in development mode (no key needed). After `dryrun`, the dashboard needs the admin key printed at the end.

## Without Docker

You need Postgres 18 and `psql`, set up as in `SETUP.md`. These commands use a separate database called `sor_demo`:

```
python3 demo/make_demo_data.py                      # writes data/demo/ (gitignored)
createdb sor_demo
python3 load_registry_pg.py data/demo/DEMO-FAKE_DATA.zip postgresql://localhost/sor_demo
python3 transform_to_cleaned.py postgresql://localhost/sor_demo
python3 apply_removals.py data/demo/demo_removal_notice.txt postgresql://localhost/sor_demo --dry-run
python3 apply_removals.py data/demo/demo_removal_notice.txt postgresql://localhost/sor_demo
DATABASE_URL=postgresql://localhost/sor_demo uvicorn api.main:app     # needs: pip install -r api/requirements.txt
dropdb sor_demo                                     # when you're done
```

## What's in the fake data

`make_demo_data.py` writes a zip laid out like the real DPS export: tab-separated `.txt` tables plus `SqlBcpFormatFiles/*.xml`. The loader treats it exactly like the real file.

- 250 people with obviously fake last names (SAMPLE, EXAMPLE, PLACEHOLDER, ...). About 30% have an alias.
- 1 to 3 offenses each, plus birth dates, addresses, registration events and a few school records.
- DPS numbers start with `99` (`99xxxxxx`), so they can't be mistaken for real ones.
- No photo rows, so the dashboard never tries to load a real person's DPS photo for a fake number.
- `demo_removal_notice.txt` looks like a DPS removal email and lists 3 of the fake people.

The output is the same every time because the random seed is fixed. Use `--people N` for a different size, and `--update` to also write a second "next export" zip with a few changes (the dry run uses this to test `refresh.py`).

## Using the real data

Follow `DOCKER.md` or `SETUP.md`. The real export comes from https://sor.dps.texas.gov with a free account. Never commit it to this repo.
