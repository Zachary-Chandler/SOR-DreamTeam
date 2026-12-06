# Dry run: test that a fresh install works

Use this to check that someone new can get the system running. It runs the whole pipeline on **fake data** and checks the result after every step. You don't need a DPS account or any real registry data.

The automated version is `demo/dry_run.py`. With the API and face matching it runs 85 checks in about 20 seconds and ends with `DRY RUN PASSED` or a list of what failed. Below the commands is the same test written out by hand, so you can follow it step by step and see what each part of the system does.

## Option A: Docker (only Docker Desktop needed)

Start Docker Desktop, then from the repo root:

```
./demo/run_demo.sh dryrun
```

It downloads the face models (about 40 MB, once) before it starts. When it's done, open http://localhost:8001 and log in with the admin key it prints at the end. Run `./demo/run_demo.sh down` to delete the demo database when you're finished.

## Option B: Local Postgres (as in SETUP.md)

```
createdb sor_dryrun
python3 demo/dry_run.py postgresql://localhost/sor_dryrun
```

That runs the pipeline checks only (47 checks; the API and face steps show `SKIP`). For everything, set up a venv with the API and face-matching packages once:

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r api/requirements.txt          # includes numpy and opencv
python3 models/download_models.py            # face models, about 40 MB
```

Start the API against the same database in a second terminal:

```
DATABASE_URL=postgresql://localhost/sor_dryrun uvicorn api.main:app --port 8000
```

Then run the dry run with the venv's Python:

```
python3 demo/dry_run.py postgresql://localhost/sor_dryrun --api http://127.0.0.1:8000
```

With `--api`, the dry run creates three users, `dryrun-analyst`, `dryrun-reviewer` and `dryrun-admin`, to test the roles. From then on that API needs a key. The admin key is printed at the end so you can log in to the dashboard.

Run `dropdb sor_dryrun` when you're done.

**Always use a separate database.** The dry run reloads `sor` and `cleaned`, and clears the removal ledger, photo-check results, run log, address history, face index and team entries. It keeps the audit log, which is append-only. It refuses to run if the database has more than 1,000 people or any DPS number outside the fake `99xxxxxx` range. Don't point it at your real `sor` database.

## Expected output

```
== Step 0: preconditions
   [PASS] database reachable with psql
   [PASS] database holds no real registry data  (empty or fake data only)
...
== Step 15: admin health dashboard and audit trail
   [PASS] analyst cannot open admin health -> 403  (status 403)
   [PASS] admin health shows counts and the refresh runs (R10)
   [PASS] audit trail has searches, entries, refreshes, match requests/errors and reviewer decisions (R11)
   [PASS] audit trail downloads as CSV
   [PASS] audit log is append-only (DELETE is refused)

Dashboard login for the dry-run admin (shown once): g365_...
========================================================================
DRY RUN PASSED: 85 passed, 0 failed, 0 skipped, 20s
```

Without `--api`, and with a Python that has no opencv, the API and face steps show `SKIP` and the total is 47 passed, 4 skipped. The exit code is `0` on a pass and `1` if anything fails, so the dry run also works in CI.

## The test case, step by step

To do it by hand, run the commands from `demo/README.md` ("Without Docker") and compare against this table. The numbers are always the same because the fake data uses a fixed random seed.

| Step | Action | Expected result | Requirement |
| --- | --- | --- | --- |
| 0 | Connect to an empty database | Database reachable; `cleaned` schema created from `docs/database/schema.sql` | Setup |
| 1 | `python3 -m unittest discover tests` | `OK` | |
| 2 | `python3 demo/make_demo_data.py` | `DEMO-FAKE_DATA.zip` (250 people, 512 offenses) and `demo_removal_notice.txt` (3 people) | |
| 3 | `load_registry_pg.py DEMO-FAKE_DATA.zip` | `sor."PERSON"` = 250, `sor."Offense"` = 512, one row in `sor._load_info` | F1 |
| 4 | `transform_to_cleaned.py` | `cleaned.individual` = 250, `cleaned.offense` = 512, `cleaned.name` = 332 (with aliases), `cleaned.registration_event` = 250; prints raw vs cleaned counts per table | F1 |
| 5 | `apply_removals.py --reapply` | `no ledger found ... nothing to reapply`, exit 0 | F2 refresh |
| 6 | Give 4 fake people a photo row, then `check_photo_links.py --url-template <local stub>` | 2 links ok; 2 flagged (`99000003` not_found, `99000012` not_image) and listed by `--report`. A second run with the stub down stops with exit 1 and flags nobody new | R12 |
| 7 | Open the dashboard and search `STUBBS` | STUBBS,DEREK is listed; clicking a row shows names, aliases and offenses; STUBBS,IVAN's detail shows the photo-link warning; searching `%%` is refused (422) | F3, F4, R4, R12 |
| 8 | `apply_removals.py demo_removal_notice.txt --dry-run` | Lists SANDBOX,DIANA, EXAMPLE,GARY and STUBBS,DEREK; `[5/5] dry run: rolled back, nothing changed` | R3 |
| 9 | `apply_removals.py demo_removal_notice.txt` | `[5/5] confirmed: none of the 3 people are left`; `cleaned.individual` = 247; ledger = 3; STUBBS,DEREK's photo-check row is deleted; the API returns 404 for STUBBS,DEREK | R3 |
| 10 | Full refresh: steps 3, 4 and 5 again, then `check_photo_links.py` | All exit 0; the 3 removed people do **not** come back; 247 people in both `sor` and `cleaned`; photo results for people with no photo any more are pruned | F2, R3, R12 |
| 11 | Apply the same notice again, then `apply_removals.py --status` | Exit 0, ledger still 3; status shows schemas, counts, last load, ledger size and photo links | R3 |
| 12 | `make_demo_data.py --update`; `refresh.py --zip DEMO-FAKE_DATA.zip --force`, the same again, then `refresh.py --zip DEMO-FAKE_DATA-UPDATE.zip` | Baseline; the second run is skipped (already loaded); the update finds exactly `99000251` added, `99000011` and `99000012` changed, `99000013` dropped (`ops.change`). Removed people stay removed. `history.address` keeps both of `99000011`'s addresses | F2, R2, R6 |
| 13 | `make_demo_faces.py`; `embed_faces.py --photo-dir faces/photos`; `evaluate_matching.py` | 5 faces indexed; the fairness report is written | F5, NF1, NF2 |
| 14 | As `dryrun-analyst`: search by ID, address and offense; open `99000011`; add an entry; submit `probe_photo.jpg` and `probe_license.jpg` and `probe_stranger.jpg`; then as `dryrun-reviewer` confirm a match; run `cctv_client.py` on `faces/cctv` | No key → 401. Readable sex, current and previous address, timeline, offense descriptions; the entry shows. Photo → `99000021`, license → `99000022` (both "needs review"); stranger → no candidates; a text file → rejected. Analyst → 403 on the review queue; the reviewer sees 2 pending, confirms one, and a second decision → 409. The CCTV client alerts on `99000023`, and `/api/alerts` shows the camera, frame and score | R1, R4-R9, F6, F8-F10 |
| 15 | Admin health and audit as `dryrun-admin` (and as the analyst) | Analyst → 403; health lists counts and the refresh runs; the audit trail has the searches, entries, refreshes, match requests and errors, and the reviewer's decision with their name; CSV download works; `DELETE FROM audit.event` is refused | R10, R11 |

The dry run never contacts DPS. Step 6 serves the "photos" from a small web server inside the script, and the faces in steps 13-14 are AI-generated (`demo/faces`), not real people.

## If something fails

| Failure | Likely cause |
| --- | --- |
| Step 0 `database reachable` | Postgres not running, the database doesn't exist (`createdb`), or `psql` isn't on your PATH (`SETUP.md` step 3) |
| Step 0 `no real registry data` | You pointed it at the real database. Use `sor_dryrun` |
| Step 0 `created schema cleaned` | `psql` older than 18. `schema.sql` needs psql 18 |
| Step 7 `GET /health` | The API isn't running, or it's on another port. Check the `--api` URL |
| Step 7 everything else, or step 9 `404` | The API points at a different database than the dry run. Check `DATABASE_URL` |
| Step 0 `dry-run users created` | `manage_users.py` couldn't write to the database. See its output |
| Step 13 `SKIP` | Run the dry run with the venv's Python (`.venv/bin/python demo/dry_run.py ...`), and run `models/download_models.py` |
| Step 14 `API face index loaded 5 faces` | The API has no opencv (install `api/requirements.txt` in its environment) or points at another database |

Each failed check prints the command that ran and the last lines of its output.
