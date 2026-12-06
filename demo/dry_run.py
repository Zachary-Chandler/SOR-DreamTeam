"""Dry run: the whole system end to end on FAKE data, checking every step.

This is the acceptance test a new teammate (or the sponsor) runs to confirm a fresh
install works. It generates the fake export, loads it, cleans it, applies a fake DPS
removal notice, does a full refresh, and checks after every step that the database
(and, if given, the API) shows exactly what it should. It ends with a PASS/FAIL table.

Usage:
    python3 demo/dry_run.py [connection] [--api URL] [--api-key KEY] [--data-dir DIR]

    connection   anything psql accepts (default: psql's PG* variables / local default).
                 Use a dedicated database: this RELOADS schemas sor and cleaned and
                 clears the removal ledger. It refuses to run on a database that already
                 holds real registry data.
    --api URL    also test the REST API at URL (e.g. http://127.0.0.1:8000). Without it
                 the API checks are skipped. The API must point at the same database.

Easiest ways to run it (see demo/DRY_RUN.md):
    ./demo/run_demo.sh dryrun                                   # Docker, nothing else needed
    createdb sor_dryrun && python3 demo/dry_run.py postgresql://localhost/sor_dryrun

Exit code 0 if every check passed, 1 otherwise. Standard library only; Python 3.8+.
"""
import argparse
import http.server
import json
import os
import subprocess
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "docs" / "database" / "schema.sql"
APP_SCHEMA_SQL = ROOT / "docs" / "database" / "app_schema.sql"

# What the fixed-seed fake export contains (demo/make_demo_data.py, 250 people).
EXPECT = {"people": 250, "offenses": 512, "names": 332}
REMOVED_DPS = ["99000001", "99000002", "99000003"]  # the 3 people in demo_removal_notice.txt
# Step 6 gives these fake people a photo row and serves their "DPS photo" from a local stub,
# so the photo-link check (R12) is tested without contacting DPS: two good, two broken.
PHOTO_STUB = {"99000003": "missing", "99000010": "ok", "99000011": "ok", "99000012": "html"}
PHOTO_FLAGS = {"99000003": "not_found", "99000012": "not_image"}
# The biweekly update export (make_demo_data.py --update) changes exactly these people.
UPDATE_CHANGES = {"added": ["99000251"], "dropped": ["99000013"], "changed": ["99000011", "99000012"]}
# make_demo_faces.py: registrant photos for 99000020-24, and probes of three of them.
FACE_PROBES = {"probe_photo.jpg": ("photo", "99000021"), "probe_license.jpg": ("license", "99000022")}
CCTV_DPS = "99000023"
REAL_DATA_GUARD = 1000  # more people than this, or any non-99 DPS number => looks like real data

results = []  # (step, check, ok, detail)


def check(step, name, ok, detail=""):
    results.append((step, name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    print(f"   [{mark}] {name}" + (f"  ({detail})" if detail else ""))
    return ok


def skip(step, name, why):
    results.append((step, name, None, why))
    print(f"   [SKIP] {name}  ({why})")


def run(cmd, show=True):
    """Run a command, echoing it and its output; return (exit code, output)."""
    print("   $ " + " ".join(str(c) for c in cmd))
    p = subprocess.run([str(c) for c in cmd], cwd=ROOT, capture_output=True, text=True)
    out = (p.stdout + p.stderr).rstrip()
    if show and out:
        print("\n".join("     | " + line for line in out.splitlines()[-12:]))
    return p.returncode, out


class DB:
    def __init__(self, conn):
        self.conn = [conn] if conn else []

    def q(self, sql):
        """One value from psql, or None if the query failed (e.g. table missing)."""
        p = subprocess.run(["psql", "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql] + self.conn,
                           capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None

    def rows(self, sql):
        v = self.q(sql)
        return [tuple(line.split("|")) for line in (v or "").splitlines() if line]

    def count(self, table):
        v = self.q(f"SELECT count(*) FROM {table}")
        return int(v) if v not in (None, "") else None

    def present(self, dps_list):
        """How many of these DPS numbers are still in sor and in cleaned."""
        ids = ",".join(f"'{d}'" for d in dps_list)
        return (self.count(f'sor."INDV" WHERE "DPS_NBR" IN ({ids})'),
                self.count(f"cleaned.individual WHERE dps_nbr IN ({ids})"))


class API:
    def __init__(self, url, key):
        self.url, self.key = url.rstrip("/"), key

    def call(self, path, data=None, ctype=None, key=None, raw=False):
        """(HTTP status, parsed JSON or None). key=None uses the default key; key="" sends none."""
        key = self.key if key is None else key
        headers = {"X-API-Key": key} if key else {}
        if ctype:
            headers["Content-Type"] = ctype
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read()
                return r.status, body.decode("utf-8", "replace") if raw else json.loads(body or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None
        except (urllib.error.URLError, OSError) as e:
            return None, str(e)

    def get(self, path, key=None):
        return self.call(path, key=key)

    def post_json(self, path, obj, key=None):
        return self.call(path, json.dumps(obj).encode(), "application/json", key)

    def post_image(self, path, image, fields, key=None):
        b = "dryrun" + uuid.uuid4().hex
        parts = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                         for k, v in fields.items())
        parts += (f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="{Path(image).name}"\r\n'
                  "Content-Type: image/jpeg\r\n\r\n").encode() + Path(image).read_bytes() + f"\r\n--{b}--\r\n".encode()
        return self.call(path, parts, f"multipart/form-data; boundary={b}", key)


def user_key(conn, name, role):
    """Create the dry run's own user (or give it a new key) and return the key."""
    code, out = run(py("manage_users.py", *conn, "add", name, "--role", role), show=False)
    if code != 0:
        code, out = run(py("manage_users.py", *conn, "rotate", name), show=False)
    return out.splitlines()[-1].strip() if code == 0 and out else ""


def has_cv2():
    p = subprocess.run(py("-c", "import cv2, numpy; from facematch.engine import MODEL_DIR, DETECTOR_FILE, "
                             "RECOGNIZER_FILE; assert (MODEL_DIR / DETECTOR_FILE).exists() and "
                             "(MODEL_DIR / RECOGNIZER_FILE).exists()"), cwd=ROOT, capture_output=True)
    return p.returncode == 0


class PhotoStub(http.server.BaseHTTPRequestHandler):
    """Stands in for DPS's photo URL: ?sid=<dps> answers per PHOTO_STUB."""
    def do_GET(self):
        kind = PHOTO_STUB.get(self.path.rsplit("=", 1)[-1], "missing")
        if kind == "missing":
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg" if kind == "ok" else "text/html")
        self.end_headers()
        self.wfile.write(b"\xff\xd8\xff\xe0fake" if kind == "ok" else b"<html>error page</html>")

    def log_message(self, *a):
        pass


def closed_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    return port


def py(*args):
    return [sys.executable] + list(args)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    ap.add_argument("--api", default="", help="base URL of the running API, e.g. http://127.0.0.1:8000")
    ap.add_argument("--api-key", default=os.getenv("API_KEY", ""))
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "demo"))
    a = ap.parse_args()

    db = DB(a.connection)
    api = API(a.api, a.api_key) if a.api else None
    conn = [a.connection] if a.connection else []
    data = Path(a.data_dir)
    zip_path, notice = data / "DEMO-FAKE_DATA.zip", data / "demo_removal_notice.txt"
    started = time.time()

    # ---- 0. Preconditions --------------------------------------------------------------
    print("\n== Step 0: preconditions")
    if db.q("SELECT 1") != "1":
        check(0, "database reachable with psql", False,
              "start Postgres / create the database first; see demo/DRY_RUN.md")
        return summary(started)
    check(0, "database reachable with psql", True)
    n = db.count('sor."INDV"')
    real = db.count('sor."INDV" WHERE "DPS_NBR" NOT LIKE \'99%\'')
    if (n or 0) > REAL_DATA_GUARD or (real or 0) > 0:
        check(0, "database holds no real registry data", False,
              f"sor has {n} people, {real} with real DPS numbers. Use a separate database for the dry run")
        return summary(started)
    check(0, "database holds no real registry data", True, "empty or fake data only")
    if db.q("SELECT 1 FROM information_schema.schemata WHERE schema_name = 'cleaned'") != "1":
        code, _ = run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", SCHEMA_SQL] + conn, show=False)
        check(0, "created schema cleaned from docs/database/schema.sql (first-time setup)", code == 0)
    # Start from a clean ledger so the removal steps are checked from scratch, and with no
    # run history, address history, face index or team entries from an earlier dry run. The
    # audit log and user accounts are kept (the audit log is append-only by design).
    for schema in ("removals", "photo_check", "ops", "history", "facematch", "user_data"):
        db.q(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    code, out = run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-f", APP_SCHEMA_SQL] + conn, show=False)
    check(0, "app schemas created (docs/database/app_schema.sql)", code == 0, out[-200:] if code else "")
    keys = {}
    if api:
        # The dry run's own users, one per role. Once any user exists the API needs a key.
        keys = {r: user_key(conn, f"dryrun-{r}", r) for r in ("analyst", "reviewer", "admin")}
        check(0, "dry-run users created (dryrun-analyst, dryrun-reviewer, dryrun-admin)", all(keys.values()))
        api.key = keys["admin"]
    # Every photo check in this dry run gets a local URL, so it never contacts DPS.
    nowhere = f"http://127.0.0.1:{closed_port()}/photo?sid={{dps_nbr}}"

    # ---- 1. Unit tests -----------------------------------------------------------------
    print("\n== Step 1: unit tests (no database needed)")
    code, out = run(py("-m", "unittest", "discover", "tests"), show=False)
    check(1, "unit tests pass", code == 0, out.splitlines()[-1] if out else "")

    # ---- 2. Fake export ----------------------------------------------------------------
    print("\n== Step 2: generate the fake DPS export and removal notice")
    code, _ = run(py("demo/make_demo_data.py", data))
    check(2, "fake export zip written", code == 0 and zip_path.exists(), str(zip_path))
    check(2, "fake removal notice written", notice.exists(), str(notice))

    # ---- 3. Raw load -------------------------------------------------------------------
    print("\n== Step 3: raw load (load_registry_pg.py -> schema sor)")
    code, _ = run(py("load_registry_pg.py", zip_path, *conn))
    check(3, "loader exits 0", code == 0)
    for table, key in [('sor."PERSON"', "people"), ('sor."Offense"', "offenses")]:
        got = db.count(table)
        check(3, f"{table} has {EXPECT[key]} rows", got == EXPECT[key], f"got {got}")
    check(3, "sor._load_info records the source zip",
          (db.q('SELECT count(*) FROM sor._load_info') or "0") != "0")

    # ---- 4. Cleaning transform ---------------------------------------------------------
    print("\n== Step 4: cleaning transform (transform_to_cleaned.py -> schema cleaned)")
    code, _ = run(py("transform_to_cleaned.py", *conn))
    check(4, "transform exits 0", code == 0)
    for table, key in [("cleaned.individual", "people"), ("cleaned.offense", "offenses"), ("cleaned.name", "names")]:
        got = db.count(table)
        check(4, f"{table} has {EXPECT[key]} rows", got == EXPECT[key], f"got {got}")
    got = db.count("cleaned.search_results")
    check(4, "search view cleaned.search_results returns rows", (got or 0) > 0, f"{got} rows")
    got = db.count("cleaned.registration_event")
    check(4, "registration events linked (cleaned.registration_event)", got == EXPECT["people"], f"got {got}")

    # ---- 5. Ledger re-apply on an empty ledger -----------------------------------------
    print("\n== Step 5: re-apply removal ledger (nothing removed yet)")
    code, out = run(py("apply_removals.py", "--reapply", *conn))
    check(5, "reapply exits 0 with no ledger", code == 0)

    # ---- 6. Photo link check (R12) -----------------------------------------------------
    print("\n== Step 6: photo link check (R12): broken photo links are flagged, not skipped")
    in_list = ",".join(f"'{d}'" for d in PHOTO_STUB)
    db.q(f"INSERT INTO cleaned.photo (photoid, ind_idn, pos_dte) SELECT 'DRYRUN' || dps_nbr, ind_idn, now() "
         f"FROM cleaned.individual WHERE dps_nbr IN ({in_list})")
    check(6, "4 fake people now have a photo row", db.count("cleaned.individual_photo WHERE has_photo") == 4)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PhotoStub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    stub = f"http://127.0.0.1:{srv.server_address[1]}/photo?sid={{dps_nbr}}"
    try:
        code, _ = run(py("check_photo_links.py", *conn, "--url-template", stub))
    finally:
        srv.shutdown()
    check(6, "photo check exits 0", code == 0, f"exit {code}")
    flags = dict(db.rows("SELECT dps_nbr, status FROM photo_check.result WHERE status <> 'ok'"))
    check(6, "the 2 broken links are flagged (404 -> not_found, error page -> not_image)",
          flags == PHOTO_FLAGS, f"flagged: {flags}")
    check(6, "the 2 good links are recorded as ok",
          db.count("photo_check.result WHERE status = 'ok'") == 2)
    check(6, "the run is logged in photo_check.run",
          db.rows("SELECT checked, ok, flagged, outcome FROM photo_check.run") == [("4", "2", "2", "done")])
    code, _ = run(py("check_photo_links.py", *conn, "--url-template", nowhere))
    flags_after = dict(db.rows("SELECT dps_nbr, status FROM photo_check.result WHERE status <> 'ok'"))
    check(6, "if DPS is unreachable the run stops (exit 1) and flags nobody new",
          code == 1 and flags_after == PHOTO_FLAGS, f"exit {code}, flagged: {flags_after}")
    code, out = run(py("check_photo_links.py", *conn, "--report"))
    check(6, "--report lists the 2 flagged records", code == 0 and "FLAGGED: 2" in out)

    # ---- 7. API --------------------------------------------------------------------------
    target_ind = db.q("SELECT ind_idn FROM cleaned.individual WHERE dps_nbr = '99000003'")
    print("\n== Step 7: REST API and dashboard")
    if not api:
        skip(7, "API checks", "no --api URL given")
    else:
        status, body = api.get("/health")
        if check(7, "GET /health returns ok", status == 200 and body == {"status": "ok"},
                 f"status {status}" + (f": {body}" if status is None else "")):
            status, body = api.get("/api/individuals?name=STUBBS")
            ids = [x["ind_idn"] for x in (body or {}).get("items", [])]
            check(7, "search by name 'STUBBS' finds STUBBS,DEREK", status == 200 and target_ind in ids,
                  f"status {status}, {len(ids)} people")
            status, body = api.get(f"/api/individuals/{target_ind}")
            check(7, "detail view returns the person's names", status == 200 and body and body.get("names"),
                  f"status {status}")
            status, body = api.get(f"/api/individuals/{target_ind}/offenses")
            check(7, "offense history returns at least one offense",
                  status == 200 and body and len(body.get("items", [])) > 0, f"status {status}")
            pc = {}
            for d in ("99000012", "99000010"):
                ind = db.q(f"SELECT ind_idn FROM cleaned.individual WHERE dps_nbr = '{d}'")
                status, body = api.get(f"/api/individuals/{ind}")
                pc[d] = (body or {}).get("photo_check") or {}
            check(7, "detail view flags the broken photo link (R12)",
                  pc["99000012"].get("flagged") is True and pc["99000012"].get("status") == "not_image",
                  str(pc["99000012"]))
            check(7, "detail view shows a good photo link as not flagged",
                  pc["99000010"].get("flagged") is False, str(pc["99000010"]))
            status, _ = api.get("/api/individuals?name=%25%25")
            check(7, "wildcard-only search '%%' is refused (no bulk listing)", status == 422, f"status {status}")
            req = urllib.request.Request(api.url + "/")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    ok = r.status == 200 and b"searchForm" in r.read()
            except (urllib.error.URLError, OSError):
                ok = False
            check(7, "dashboard page is served at /", ok)

    # ---- 8. Removal notice: preview ----------------------------------------------------
    print("\n== Step 8: removal notice, dry-run preview (changes nothing)")
    code, _ = run(py("apply_removals.py", notice, *conn, "--dry-run"))
    check(8, "dry-run exits 0", code == 0)
    check(8, "nobody removed by the preview", db.present(REMOVED_DPS) == (3, 3))

    # ---- 9. Removal notice: apply ------------------------------------------------------
    print("\n== Step 9: apply the removal notice")
    code, _ = run(py("apply_removals.py", notice, *conn))
    check(9, "removal exits 0 (all 5 steps done)", code == 0, f"exit {code}")
    check(9, "the 3 people are gone from sor and cleaned", db.present(REMOVED_DPS) == (0, 0),
          f"still present (sor, cleaned): {db.present(REMOVED_DPS)}")
    check(9, f"cleaned.individual now has {EXPECT['people'] - 3}",
          db.count("cleaned.individual") == EXPECT["people"] - 3)
    check(9, "ledger removals.removed_individual has 3 people", db.count("removals.removed_individual") == 3)
    check(9, "removed person's photo-check result is deleted too",
          db.count("photo_check.result WHERE dps_nbr = '99000003'") == 0)
    if api:
        status, _ = api.get(f"/api/individuals/{target_ind}")
        check(9, "API returns 404 for the removed person", status == 404, f"status {status}")

    # ---- 10. Full refresh keeps them removed --------------------------------------------
    print("\n== Step 10: full refresh (load + transform + reapply); removed people must stay removed")
    c1, _ = run(py("load_registry_pg.py", zip_path, *conn), show=False)
    c2, _ = run(py("transform_to_cleaned.py", *conn), show=False)
    c3, _ = run(py("apply_removals.py", "--reapply", *conn))
    check(10, "refresh steps all exit 0", (c1, c2, c3) == (0, 0, 0), f"exit codes {c1}, {c2}, {c3}")
    check(10, "the 3 removed people did not come back", db.present(REMOVED_DPS) == (0, 0),
          f"present (sor, cleaned): {db.present(REMOVED_DPS)}")
    check(10, f"everyone else is back ({EXPECT['people'] - 3} people)",
          db.count("cleaned.individual") == EXPECT["people"] - 3 == db.count('sor."INDV"'))
    # The refresh dropped step 6's added photo rows, so nobody has a photo now.
    code, _ = run(py("check_photo_links.py", *conn, "--url-template", nowhere))
    check(10, "photo check after refresh prunes results for people with no photo",
          code == 0 and db.count("photo_check.result") == 0, f"exit {code}")

    # ---- 11. Idempotence and health check ----------------------------------------------
    print("\n== Step 11: re-applying the same notice is safe; health check")
    code, _ = run(py("apply_removals.py", notice, *conn), show=False)
    check(11, "same notice again exits 0", code == 0, f"exit {code}")
    check(11, "ledger still has exactly 3 people", db.count("removals.removed_individual") == 3)
    code, out = run(py("apply_removals.py", "--status", *conn))
    check(11, "health check (--status) exits 0 and reports photo links", code == 0 and "photo links:" in out)

    # ---- 12. Biweekly refresh with change detection (R2) ---------------------------------
    print("\n== Step 12: biweekly refresh (refresh.py): only what changed is recorded")
    update_zip = data / "DEMO-FAKE_DATA-UPDATE.zip"
    code, _ = run(py("demo/make_demo_data.py", data, "--update"), show=False)
    check(12, "update export written (1 added, 1 dropped, 2 changed)", code == 0 and update_zip.exists())
    code, out = run(py("refresh.py", *conn, "--zip", zip_path, "--force"))
    check(12, "first refresh records a baseline", code == 0 and "baseline" in out, f"exit {code}")
    code, out = run(py("refresh.py", *conn, "--zip", zip_path))
    check(12, "the same export again is skipped (already loaded)", code == 0 and "already" in out, f"exit {code}")
    code, out = run(py("refresh.py", *conn, "--zip", update_zip))
    check(12, "refresh with the update export exits 0", code == 0, f"exit {code}")
    changes = {}
    for dps, kind in db.rows("SELECT dps_nbr, change FROM ops.change WHERE run_id = (SELECT max(run_id) FROM ops.change)"):
        changes.setdefault(kind, []).append(dps)
    check(12, "the diff found exactly the changed people", {k: sorted(v) for k, v in changes.items()} == UPDATE_CHANGES,
          str(changes))
    check(12, "removed people stay removed after the refresh", db.present(REMOVED_DPS) == (0, 0))
    check(12, "address history keeps the old and new address of the person who moved (R6)",
          db.count("history.address WHERE dps_nbr = '99000011'") == 2)
    check(12, "each refresh is logged in ops.run",
          db.count("ops.run WHERE job = 'refresh'") == 3 and db.count("ops.run WHERE outcome = 'skipped'") == 1)

    # ---- 13. Face index (F5) ------------------------------------------------------------
    print("\n== Step 13: face index (embed_faces.py), with AI-generated demo faces")
    faces = data / "faces"
    cv_ok = has_cv2()
    if not cv_ok:
        skip(13, "face index and face-match checks", "this Python has no opencv/numpy or the models are missing: "
             "pip install -r facematch/requirements.txt && python3 models/download_models.py")
    else:
        code, _ = run(py("demo/make_demo_faces.py", faces), show=False)
        check(13, "demo face photos and probes written", code == 0 and (faces / "probe_photo.jpg").exists())
        code, out = run(py("embed_faces.py", *conn, "--photo-dir", faces / "photos"))
        check(13, "embed_faces exits 0", code == 0, f"exit {code}")
        check(13, "5 registrant faces indexed", db.count("facematch.face WHERE status = 'ok'") == 5)
        code, out = run(py("evaluate_matching.py", *conn, "--photo-dir", faces / "photos", "--out",
                           data / "FACE_MATCH_EVALUATION.md"))
        check(13, "accuracy/fairness report runs (NF1, NF2)", code == 0 and (data / "FACE_MATCH_EVALUATION.md").exists())

    # ---- 14. API: roles, readable records, entries, matching, review, alerts (R1, R4-R9) --
    print("\n== Step 14: API features with users and roles")
    if not api:
        skip(14, "API feature checks", "no --api URL given")
    else:
        ka, kr, kadm = keys["analyst"], keys["reviewer"], keys["admin"]
        status, _ = api.get("/api/individuals?q=SAMPLE", key="")
        check(14, "no API key -> 401", status == 401, f"status {status}")
        ind = db.q("SELECT ind_idn FROM cleaned.individual WHERE dps_nbr = '99000011'")
        for by, q in (("id", "99000011"), ("address", "NEWPLACE"), ("offense", "DEMO OFFENSE")):
            status, body = api.get(f"/api/individuals?q={urllib.parse.quote(q)}&by={by}", key=ka)
            found = [x["ind_idn"] for x in (body or {}).get("items", [])]
            check(14, f"analyst can search by {by} (R4)", status == 200 and (ind in found if by != "offense" else found),
                  f"status {status}, {len(found)} people")
        status, d = api.get(f"/api/individuals/{ind}", key=ka)
        d = d or {}
        check(14, "detail shows readable person fields (R5)", status == 200 and (d.get("person") or {}).get("sex") == "MALE",
              str((d.get("person") or {}).get("sex")))
        check(14, "detail shows current and previous address (R6)",
              len(d.get("addresses", {}).get("current", [])) == 1 and len(d.get("addresses", {}).get("previous", [])) == 1)
        check(14, "detail shows the registration timeline (R6)", any(e.get("event_type") for e in d.get("events", [])))
        status, o = api.get(f"/api/individuals/{ind}/offenses", key=ka)
        check(14, "offenses have readable descriptions (R5)",
              status == 200 and all(x.get("offense_description") for x in (o or {}).get("items", [None]) if x))
        status, _ = api.post_json(f"/api/individuals/{ind}/entries", {"entry_type": "sighting", "body": "dry run entry"}, key=ka)
        status2, d = api.get(f"/api/individuals/{ind}", key=ka)
        check(14, "analyst adds an entry and it shows on the record (R1)",
              status in (200, 201) and any(e.get("body") == "dry run entry" for e in (d or {}).get("entries", [])), f"status {status}")
        if not cv_ok:
            skip(14, "face matching checks", "no opencv in this Python")
        else:
            # The API reloads its face index within 30 s of embed_faces.py.
            for _ in range(40):
                status, st = api.get("/api/match/status", key=ka)
                if (st or {}).get("faces_indexed") == 5:
                    break
                time.sleep(1)
            check(14, "API face index loaded 5 faces", (st or {}).get("faces_indexed") == 5, str(st))
            cand = None
            for probe, (source, want) in FACE_PROBES.items():
                status, m = api.post_image("/api/match", faces / probe, {"source": source, "note": "dry run"}, key=ka)
                top = ((m or {}).get("candidates") or [{}])[0]
                check(14, f"{source} probe matches {want} and needs review (R7, F8)",
                      status == 200 and top.get("dps_nbr") == want and top.get("review_status") == "pending",
                      f"top {top.get('dps_nbr')} score {top.get('score')}")
                cand = cand or top.get("candidate_id")
            status, m = api.post_image("/api/match", faces / "probe_stranger.jpg", {"source": "photo"}, key=ka)
            check(14, "a stranger matches nobody above the threshold", status == 200 and (m or {}).get("status") == "no_candidates",
                  f"best {max([c['score'] for c in (m or {}).get('candidates', [])] or [0]):.2f}")
            bad = data / "not_an_image.jpg"
            bad.write_text("this is not an image")
            status, _ = api.post_image("/api/match", bad, {"source": "photo"}, key=ka)
            check(14, "a file that isn't an image is rejected and logged as a match error", status in (400, 422),
                  f"status {status}")
            status, _ = api.get("/api/review/queue", key=ka)
            check(14, "analyst cannot open the review queue -> 403", status == 403, f"status {status}")
            status, q = api.get("/api/review/queue", key=kr)
            check(14, "reviewer sees the 2 pending matches (R8)", status == 200 and len((q or {}).get("items", [])) == 2)
            status, _ = api.post_json(f"/api/review/{cand}", {"decision": "confirm", "note": "dry run"}, key=kr)
            check(14, "reviewer confirms a match", status == 200, f"status {status}")
            status, _ = api.post_json(f"/api/review/{cand}", {"decision": "reject"}, key=kr)
            check(14, "a decided match can't be decided again -> 409", status == 409, f"status {status}")
            code, out = run(py("cctv_client.py", "--source", faces / "cctv", "--camera", "DRYRUN-CAM", "--api", api.url,
                               "--api-key", ka, "--every", "0", "--cooldown", "0"))
            check(14, "CCTV client raises an alert for the registrant in frame (R9)", code == 0 and CCTV_DPS in out)
            status, al = api.get("/api/alerts", key=ka)
            items = (al or {}).get("items", [])
            check(14, "GET /api/alerts lists it with the camera, frame and score",
                  any(a.get("dps_nbr") == CCTV_DPS and a.get("camera") == "DRYRUN-CAM" and a.get("frame_url") for a in items))

    # ---- 15. Admin health and audit trail (R10, R11) --------------------------------------
    print("\n== Step 15: admin health dashboard and audit trail")
    if not api:
        skip(15, "admin checks", "no --api URL given")
    else:
        status, _ = api.get("/api/admin/health", key=keys["analyst"])
        check(15, "analyst cannot open admin health -> 403", status == 403, f"status {status}")
        status, h = api.get("/api/admin/health", key=keys["admin"])
        check(15, "admin health shows counts and the refresh runs (R10)",
              status == 200 and (h or {}).get("counts", {}).get("cleaned_people") and
              any(r.get("job") == "refresh" for r in (h or {}).get("runs", [])))
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started - 5))
        status, au = api.get(f"/api/admin/audit?start={since}&limit=5000", key=keys["admin"])
        acts = {(a["action"], a["actor"]) for a in (au or {}).get("items", [])}
        want = {("search", "dryrun-analyst"), ("entry_add", "dryrun-analyst"), ("refresh", "refresh.py")}
        if cv_ok:
            want |= {("match_request", "dryrun-analyst"), ("match_error", "dryrun-analyst"), ("review", "dryrun-reviewer")}
        check(15, "audit trail has searches, entries, refreshes, match requests/errors and reviewer decisions (R11)",
              status == 200 and want <= acts, f"missing {sorted(want - acts)}")
        status, csv_text = api.call(f"/api/admin/audit?start={since}&format=csv", key=keys["admin"], raw=True)
        check(15, "audit trail downloads as CSV", status == 200 and (csv_text or "").startswith("event_id,"),
              (csv_text or "")[:40])
        check(15, "audit log is append-only (DELETE is refused)",
              db.q("DELETE FROM audit.event WHERE event_id = (SELECT min(event_id) FROM audit.event)") is None)

    if api:
        print(f"\nDashboard login for the dry-run admin (shown once): {keys['admin']}")
    return summary(started)


def summary(started):
    passed = sum(1 for r in results if r[2] is True)
    failed = [r for r in results if r[2] is False]
    skipped = sum(1 for r in results if r[2] is None)
    print("\n" + "=" * 72)
    print(f"DRY RUN {'PASSED' if not failed else 'FAILED'}: {passed} passed, {len(failed)} failed, "
          f"{skipped} skipped, {time.time() - started:.0f}s")
    for step, name, _, detail in failed:
        print(f"  FAIL step {step}: {name}" + (f" ({detail})" if detail else ""))
    if not failed:
        print("The fake data is still loaded. Open the dashboard and search SAMPLE or EXAMPLE to look around.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
