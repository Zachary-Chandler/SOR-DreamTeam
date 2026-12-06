"""Biweekly update & diff (F2, R2): pick up a new DPS export, load it, and record what changed.

Usage:
    python3 refresh.py [connection]                      # newest *.zip in data/, if not already loaded
    python3 refresh.py [connection] --zip FILE           # a specific export
    python3 refresh.py [connection] --watch DIR          # newest *.zip in DIR
    python3 refresh.py [connection] --photo-check --embed      # also check photo links / embed new faces
    python3 refresh.py [connection] --loop 24            # stay running; look for a new export every 24 h

DPS needs a login to download the export, so a person (or anything with the DPS account) drops
the zip into data/; this script does everything after that. Run it from cron or launchd (see
docs/REFRESH.md) and it does nothing until a new zip appears. A zip already loaded (same
SHA-256) is skipped.

One run:
  1. load_registry_pg.py      new export -> schema sor (built aside, swapped in; no downtime)
  2. transform_to_cleaned.py  sor -> cleaned (built aside, swapped in)
  3. apply_removals.py --reapply   people DPS told us to remove stay removed
  4. diff                     a fingerprint of each person's records (names, birth dates,
                              offenses, address, events, risk level, photos) is compared with the
                              previous export's; added / changed / dropped people go to ops.change.
                              The first run is the baseline.
  5. history                  addresses and registration events seen in this export are added to
                              history.address / history.event, so the detail view shows past ones
                              (DPS only ships the current address and latest event).
  6. --photo-check / --embed  optional: check_photo_links.py, embed_faces.py. Both only process new
                              or changed people (embed_faces re-embeds a person whose photo date
                              changed), so only changed records cost anything downstream.
Every run, skipped or not, is logged in ops.run and shows on the admin dashboard (R10).

Note on "insert/update only what changed": `sor` and `cleaned` are rebuilt from the export and
swapped in atomically, so unchanged records are never duplicated and readers never see a half
load. The diff tells you exactly what changed and drives the expensive downstream work.

Exit codes: 0 done or nothing new, 1 a step failed (see ops.run and the output).
"""
import argparse
import hashlib
import subprocess
import sys
import time
from pathlib import Path

import ops_log
from apply_removals import DbError, run_sql

ROOT = Path(__file__).resolve().parent

HASH_SQL = """
CREATE TEMP TABLE _new_hash AS
WITH rows AS (
    SELECT p.ind_idn, 'P' || row(p.*)::text AS x FROM cleaned.person p
    UNION ALL SELECT p.ind_idn, 'N' || row(n.*)::text FROM cleaned.name n JOIN cleaned.person p USING (per_idn)
    UNION ALL SELECT p.ind_idn, 'B' || row(b.*)::text FROM cleaned.birth_date b JOIN cleaned.person p USING (per_idn)
    -- offense_record_id is a surrogate key regenerated on every transform: left out.
    UNION ALL SELECT o.ind_idn, 'O' || row(o.offenseid, o.coo_cod, o.coj_cod, o.joo_cod, o.off_cod, o.ver_nbr,
                                          o.goc_cod, o.dis_flg, o.ost_cod, o.cpr_cod, o.cdd_dte, o.aov_nbr,
                                          o.sov_cod, o.cpr_val)::text FROM cleaned.offense o
    UNION ALL SELECT a.ind_idn, 'A' || row(a.*)::text FROM cleaned.address a
    UNION ALL SELECT r.ind_idn, 'R' || row(r.*)::text FROM cleaned.registration_event r
    UNION ALL SELECT s.ind_idn, 'S' || row(s.*)::text FROM cleaned.individual_sor s
    UNION ALL SELECT f.ind_idn, 'F' || row(f.*)::text FROM cleaned.photo f
), per AS (
    SELECT ind_idn, md5(string_agg(x, '|' ORDER BY x)) AS h FROM rows GROUP BY ind_idn
), photo AS (
    SELECT ind_idn, max(pos_dte) AS d FROM cleaned.photo GROUP BY ind_idn
)
SELECT DISTINCT ON (1) lpad(btrim(i.dps_nbr), 8, '0') AS dps_nbr, coalesce(per.h, '') AS row_hash, photo.d AS photo_date
FROM cleaned.individual i LEFT JOIN per USING (ind_idn) LEFT JOIN photo USING (ind_idn)
ORDER BY 1;
"""

DIFF_SQL = """
BEGIN;
{hash}
CREATE TEMP TABLE _diff AS
SELECT coalesce(n.dps_nbr, o.dps_nbr) AS dps_nbr,
       CASE WHEN o.dps_nbr IS NULL THEN 'added' WHEN n.dps_nbr IS NULL THEN 'dropped' ELSE 'changed' END AS change,
       (n.photo_date IS DISTINCT FROM o.photo_date AND n.dps_nbr IS NOT NULL) AS photo_changed
FROM _new_hash n FULL JOIN ops.person_hash o USING (dps_nbr)
WHERE o.dps_nbr IS NULL OR n.dps_nbr IS NULL OR n.row_hash <> o.row_hash;
-- Change rows only once there is a previous export to compare with (not on the baseline).
INSERT INTO ops.change (run_id, dps_nbr, change, photo_changed)
SELECT {run_id}, dps_nbr, change, photo_changed FROM _diff WHERE {have_baseline};
DELETE FROM ops.person_hash;
INSERT INTO ops.person_hash (dps_nbr, row_hash, photo_date, seen_run_id)
SELECT dps_nbr, row_hash, photo_date, {run_id} FROM _new_hash;
SELECT (SELECT count(*) FROM _new_hash), count(*) FILTER (WHERE change = 'added'),
       count(*) FILTER (WHERE change = 'changed'), count(*) FILTER (WHERE change = 'dropped'),
       count(*) FILTER (WHERE photo_changed)
FROM _diff;
COMMIT;
"""

HISTORY_SQL = """
INSERT INTO history.address (dps_nbr, address_key, street, city, state, zip, county)
SELECT lpad(btrim(i.dps_nbr), 8, '0'), md5(concat_ws('|', a.street, a.city, a.state_cod, a.zip)),
       a.street, a.city, a.state, a.zip, a.county
FROM cleaned.address_detail a JOIN cleaned.individual i USING (ind_idn)
ON CONFLICT (dps_nbr, address_key) DO UPDATE SET last_seen = now();
INSERT INTO history.event (dps_nbr, eventid, event_date, event_type, agency_ori, address_status)
SELECT lpad(btrim(i.dps_nbr), 8, '0'), e.eventid, e.event_date, e.event_type, e.agency_ori, e.address_status
FROM cleaned.event_timeline e JOIN cleaned.individual i USING (ind_idn)
ON CONFLICT (dps_nbr, eventid) DO NOTHING;
"""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def newest_zip(folder):
    zips = [p for p in Path(folder).glob("*.zip") if p.is_file()]
    return max(zips, key=lambda p: p.stat().st_mtime) if zips else None


def already_loaded(conn, digest):
    return run_sql(conn, "SELECT EXISTS (SELECT 1 FROM ops.run WHERE job = 'refresh' AND outcome IN ('ok', 'warning') "
                         f"AND details->>'sha256' = '{digest}');").strip() == "t"


def step(name, cmd, conn, say):
    """Run one pipeline script. Returns (ok, seconds, last lines of output)."""
    t0 = time.time()
    full = [sys.executable] + cmd + ([conn] if conn else [])
    say(f"--> {name}: {' '.join(Path(c).name if i == 1 else c for i, c in enumerate(full[1:], 1))}")
    p = subprocess.run(full, cwd=ROOT, capture_output=True, text=True)
    out = (p.stdout + p.stderr).strip().splitlines()
    for line in out[-6:]:
        say(f"    {line}")
    return p.returncode == 0, round(time.time() - t0, 1), out[-15:]


def refresh(conn, zip_path, force=False, photo_check=False, embed=False, say=print):
    ops_log.ensure_app_schema(conn)
    digest = sha256(zip_path)
    if not force and already_loaded(conn, digest):
        run_id = ops_log.start(conn, "refresh", source=zip_path.name)
        ops_log.finish(conn, run_id, "skipped", f"{zip_path.name} was already loaded; nothing new",
                       {"sha256": digest})
        say(f"{zip_path.name} was already loaded (same SHA-256); nothing to do.")
        return 0
    run_id = ops_log.start(conn, "refresh", source=zip_path.name)
    details = {"sha256": digest, "zip": zip_path.name, "steps": {}}
    say(f"refresh run #{run_id}: {zip_path}")

    def fail(name, out):
        details["failed_step"], details["output"] = name, out
        ops_log.finish(conn, run_id, "error", f"{name} failed; nothing after it ran", details)
        ops_log.audit(conn, "refresh.py", "refresh", zip_path.name, "error", {"failed_step": name})
        say(f"FAILED at {name}. The previous data is still in place (loads are swapped in only when complete).")
        return 1

    for name, cmd in [("load", ["load_registry_pg.py", str(zip_path)]),
                      ("transform", ["transform_to_cleaned.py"]),
                      ("reapply_removals", ["apply_removals.py", "--reapply"])]:
        ok, secs, out = step(name, cmd, conn, say)
        details["steps"][name] = {"ok": ok, "seconds": secs}
        if not ok:
            return fail(name, out)

    say("--> diff against the previous export")
    have_baseline = run_sql(conn, "SELECT EXISTS (SELECT 1 FROM ops.person_hash);").strip() == "t"
    t0 = time.time()
    row = run_sql(conn, DIFF_SQL.format(hash=HASH_SQL, run_id=run_id, have_baseline="true" if have_baseline else "false"))
    total, added, changed, dropped, photos = (int(x) for x in row.strip().splitlines()[-1].split("|"))
    diff = {"people": total, "added": added, "changed": changed, "dropped": dropped, "photo_changed": photos,
            "baseline": not have_baseline, "seconds": round(time.time() - t0, 1)}
    details["diff"] = diff
    if have_baseline:
        say(f"    {total} people: {added} added, {changed} changed ({photos} new photos), {dropped} dropped")
    else:
        say(f"    baseline: {total} people fingerprinted; the next refresh reports what changed")

    say("--> history (addresses and events seen in this export)")
    t0 = time.time()
    run_sql(conn, HISTORY_SQL)
    details["steps"]["history"] = {"ok": True, "seconds": round(time.time() - t0, 1)}

    outcome = "ok"
    if photo_check:
        ok, secs, out = step("photo_check", ["check_photo_links.py"], conn, say)
        details["steps"]["photo_check"] = {"ok": ok, "seconds": secs}
        outcome = outcome if ok else "warning"
    if embed:
        ok, secs, out = step("embed_faces", ["embed_faces.py"], conn, say)
        details["steps"]["embed_faces"] = {"ok": ok, "seconds": secs, "output": out[-3:]}
        outcome = outcome if ok else "warning"

    summary = (f"{zip_path.name}: {total} people" +
               (f", {added} added, {changed} changed, {dropped} dropped" if have_baseline else " (baseline)"))
    ops_log.finish(conn, run_id, outcome, summary, details)
    ops_log.audit(conn, "refresh.py", "refresh", zip_path.name, outcome, diff)
    say(f"Done: {summary}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--zip", type=Path, help="the export to load")
    src.add_argument("--watch", type=Path, default=ROOT / "data", help="folder to take the newest *.zip from")
    ap.add_argument("--force", action="store_true", help="load even if this zip was loaded before")
    ap.add_argument("--photo-check", action="store_true", help="run check_photo_links.py afterwards")
    ap.add_argument("--embed", action="store_true", help="run embed_faces.py afterwards (new/changed photos)")
    ap.add_argument("--loop", type=float, metavar="HOURS", help="keep running, checking every HOURS")
    a = ap.parse_args(argv)

    while True:
        zip_path = a.zip or newest_zip(a.watch)
        try:
            if zip_path is None or not zip_path.exists():
                print(f"no export zip found in {a.watch}; put the DPS download there")
                code = 1 if not a.loop else 0
            else:
                code = refresh(a.connection, zip_path, a.force, a.photo_check, a.embed)
        except DbError as e:
            print(f"ERROR {e}")
            code = 1
        if not a.loop:
            return code
        print(f"next check in {a.loop:g} h")
        time.sleep(a.loop * 3600)
        a.force = False


if __name__ == "__main__":
    sys.exit(main())
