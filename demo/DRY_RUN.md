# Dry run: check that a fresh install works

Use this to check that someone new can get the system running. It runs the whole pipeline on **fake data** and checks the result after every step. You don't need a DPS account or any real data.

The automated version is `demo/dry_run.py`. With the API it runs 71 checks in about 20 seconds and ends with `DRY RUN PASSED` or a list of what failed. Further down, the same test is written out step by step, so you can follow it by hand.

## Option A: Docker (only Docker Desktop needed)

Start Docker Desktop, then from the repo root:

```
./demo/run_demo.sh dryrun
```

It ends with `70 passed` (one fewer than below, because in Docker the database already creates `cleaned` when it first starts, so that check isn't needed). When it finishes, open http://localhost:8001 and paste the admin key it prints at the end into the box at the top. Run `./demo/run_demo.sh down` to delete the demo database when you're done.

## Option B: Local Postgres (as in SETUP.md)

```
createdb sor_dryrun
python3 demo/dry_run.py postgresql://localhost/sor_dryrun
```

That runs the pipeline checks only: 47 pass and the 3 API steps show `SKIP`. To include the API, install it once:

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r api/requirements.txt
```

Start the API against the same database in a second terminal:

```
DATABASE_URL=postgresql://localhost/sor_dryrun uvicorn api.main:app --port 8000
```

Then run the dry run with `--api`:

```
python3 demo/dry_run.py postgresql://localhost/sor_dryrun --api http://127.0.0.1:8000
```

With `--api`, the dry run creates three users, `dryrun-analyst`, `dryrun-reviewer` and `dryrun-admin`, to test the roles. After that, the API needs a key. The admin key is printed at the end so you can log in to the dashboard.

Run `dropdb sor_dryrun` when you're done.

**Always use a separate database.** The dry run reloads `sor` and `cleaned`, and wipes the removal list, photo-check results, run log, address history and team entries. It keeps the audit log, which can't be deleted. It refuses to run if the database has more than 1,000 people or any DPS number that doesn't start with `99` (the fake range). Don't point it at your real `sor` database.

## What you should see

```
== Step 0: preconditions
   [PASS] database reachable with psql
   [PASS] database holds no real registry data  (empty or fake data only)
...
== Step 14: admin health dashboard and audit trail
   [PASS] analyst cannot open admin health -> 403  (status 403)
   [PASS] admin health shows counts and the refresh runs (R10)
   [PASS] audit trail has searches, entries and refreshes (R11)
   [PASS] audit trail downloads as CSV
   [PASS] audit log is append-only (DELETE is refused)

Dashboard login for the dry-run admin (shown once): g365_...
========================================================================
DRY RUN PASSED: 71 passed, 0 failed, 0 skipped, 21s
```

Without `--api` the result is `47 passed, 0 failed, 3 skipped`. The exit code is `0` if everything passed and `1` if anything failed, so it also works in CI.

## The test, step by step

To do it by hand, run the commands from `demo/README.md` ("Without Docker") and compare with this table. The numbers are always the same because the fake data uses a fixed random seed.

| Step | What to do | What you should see | Requirement |
| --- | --- | --- | --- |
| 0 | Connect to an empty database | Database reachable; `cleaned` schema created from `docs/database/schema.sql` | Setup |
| 1 | `python3 -m unittest discover tests` | `OK` | |
| 2 | `python3 demo/make_demo_data.py` | `DEMO-FAKE_DATA.zip` (250 people, 512 offenses) and `demo_removal_notice.txt` (3 people) | |
| 3 | `load_registry_pg.py DEMO-FAKE_DATA.zip` | `sor."PERSON"` = 250, `sor."Offense"` = 512, one row in `sor._load_info` | F1 |
| 4 | `transform_to_cleaned.py` | `cleaned.individual` = 250, `cleaned.offense` = 512, `cleaned.name` = 332 (with aliases), `cleaned.registration_event` = 250; prints raw vs cleaned counts per table | F1 |
| 5 | `apply_removals.py --reapply` | `no ledger found ... nothing to reapply`, exit 0 | F2 |
| 6 | Give 4 fake people a photo row, then `check_photo_links.py --url-template <local test server>` | 2 links ok; 2 flagged (`99000003` not_found, `99000012` not_image) and listed by `--report`. A second run with the test server down stops with exit 1 and flags nobody new | R12 |
| 7 | Open the dashboard and search `STUBBS` | STUBBS,DEREK is listed; clicking a row shows names, aliases and offenses; STUBBS,IVAN's detail shows the photo-link warning; searching `%%` is refused (422) | F3, F4, R4, R12 |
| 8 | `apply_removals.py demo_removal_notice.txt --dry-run` | Lists SANDBOX,DIANA, EXAMPLE,GARY and STUBBS,DEREK; `[5/5] dry run: rolled back, nothing changed` | R3 |
| 9 | `apply_removals.py demo_removal_notice.txt` | `[5/5] confirmed: none of the 3 people are left`; `cleaned.individual` = 247; removal list = 3; STUBBS,DEREK's photo-check row is deleted; the API returns 404 for STUBBS,DEREK | R3 |
| 10 | Full reload: steps 3, 4 and 5 again, then `check_photo_links.py` | All exit 0; the 3 removed people do **not** come back; 247 people in both `sor` and `cleaned`; photo results for people with no photo any more are removed | F2, R3, R12 |
| 11 | Apply the same email again, then `apply_removals.py --status` | Exit 0, removal list still 3; status shows schemas, counts, last load, removal list size and photo links | R3 |
| 12 | `make_demo_data.py --update`; `refresh.py --zip DEMO-FAKE_DATA.zip --force`, the same again, then `refresh.py --zip DEMO-FAKE_DATA-UPDATE.zip` | First run is the baseline; the second is skipped (already loaded); the update finds exactly `99000251` added, `99000011` and `99000012` changed, `99000013` dropped (`ops.change`). Removed people stay removed. `history.address` keeps both of `99000011`'s addresses | F2, R2, R6 |
| 13 | As `dryrun-analyst`: no key, then search by ID, address and offense; open `99000011`; add an entry | No key → 401. Readable sex, current and previous address, timeline, offense descriptions; the new entry shows on the record | R1, R4, R5, R6 |
| 14 | Admin health and audit log as `dryrun-admin` (and as the analyst) | Analyst → 403; health shows counts and the refresh runs; the audit log has the searches, entries and refreshes; CSV download works; `DELETE FROM audit.event` is refused | R10, R11 |

The dry run never contacts DPS. Step 6 serves the "photos" from a tiny web server inside the script.

## If something fails

| What failed | Likely cause |
| --- | --- |
| Step 0 `database reachable` | Postgres isn't running, the database doesn't exist (`createdb`), or `psql` isn't on your PATH (see `SETUP.md`) |
| Step 0 `no real registry data` | You pointed it at the real database. Use `sor_dryrun`. |
| Step 0 `created schema cleaned` | Your `psql` is older than 18. `schema.sql` needs psql 18. |
| Step 0 `dry-run users created` | `manage_users.py` couldn't write to the database. Read its output. |
| Step 7 `GET /health` | The API isn't running, or it's on another port. Check the `--api` address. |
| Step 7 anything else, or step 9 `404` | The API is connected to a different database than the dry run. Check `DATABASE_URL`. |

Each failed check prints the command that ran and the last lines of its output.
