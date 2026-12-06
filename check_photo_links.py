"""Check every registrant's DPS photo link and FLAG the ones that don't resolve (R12).

Usage:
    python3 check_photo_links.py [connection] [--limit N] [--recheck-days D] [--workers W]
    python3 check_photo_links.py [connection] --report        # list flagged records, no network

Photos aren't stored; the app links to DPS's current photo for each person
(cleaned.individual_photo.photo_url, see docs/database/PHOTOS.md). This script requests
that URL for everyone the export says has a photo and records the outcome in schema
`photo_check`, so a broken link shows up as a flagged record instead of a silently
missing picture:

    ok            DPS returned an image
    not_found     HTTP 404: the export lists a photo but DPS has none at that URL
    not_image     HTTP 200 but not an image (an error page, an empty body)
    http_error    any other HTTP status (detail has the code)
    unreachable   no HTTP answer for this record (timeout, connection reset)

Run it after transform_to_cleaned.py on each refresh (SETUP.md). Notes:
- Results live in `photo_check`, outside the rebuilt `sor`/`cleaned` schemas, so flags
  survive a refresh. Rows for people no longer in `cleaned` (or with no photo any more) are
  pruned each run, and apply_removals.py deletes rows for anyone on a DPS removal notice.
- Each run checks records never checked, then flagged ones (so fixed links clear), then
  ones older than --recheck-days (default 14). --limit spreads a first full check of
  ~100k people over several runs and keeps the load on DPS's server modest.
- If DPS itself is down (the first batch gets no HTTP answer at all) the run stops and
  flags nobody, so an outage never marks everyone as broken. Exit code 1.
- --url-template overrides the URL, with {dps_nbr} for the 8-digit DPS number. Used by the
  dry run to check against a local test server instead of DPS.

Exit codes: 0 done (flags found or not; see the summary), 1 error or DPS unreachable.
Standard library only; Python 3.8+.
"""
import argparse
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from apply_removals import DbError, run_sql

USER_AGENT = "sor-photo-link-check/1.0"
BATCH = 200          # results are saved after every batch, so an interrupted run keeps its progress
OUTAGE_SAMPLE = 20   # if this many of the first checks all get no HTTP answer, DPS is treated as down

DDL = """
CREATE SCHEMA IF NOT EXISTS photo_check;
CREATE TABLE IF NOT EXISTS photo_check.run (
  run_id bigserial PRIMARY KEY,
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  checked integer NOT NULL DEFAULT 0,
  ok integer NOT NULL DEFAULT 0,
  flagged integer NOT NULL DEFAULT 0,
  outcome text            -- done | aborted: <reason>
);
-- One row per person checked, keyed on the 8-digit DPS number like removals.removed_individual.
-- No views onto `cleaned` here: the transform drops and recreates that schema, which would
-- drop any view depending on it.
CREATE TABLE IF NOT EXISTS photo_check.result (
  dps_nbr text PRIMARY KEY,
  photo_url text NOT NULL,
  status text NOT NULL,   -- ok | not_found | not_image | http_error | unreachable
  http_status integer,
  detail text,
  checked_at timestamptz NOT NULL DEFAULT now(),
  run_id bigint
);
CREATE INDEX IF NOT EXISTS result_flagged_idx ON photo_check.result (status) WHERE status <> 'ok';
"""

DPS = "lpad(btrim(p.dps_nbr), 8, '0')"


def classify(http_status, content_type, first_bytes):
    """(status, detail) for one HTTP response."""
    if http_status == 404:
        return "not_found", "HTTP 404"
    if http_status != 200:
        return "http_error", f"HTTP {http_status}"
    if not (content_type or "").lower().startswith("image/"):
        return "not_image", f"HTTP 200, content type {content_type or 'missing'}"
    if not first_bytes:
        return "not_image", "HTTP 200, empty body"
    return "ok", None


def fetch(url, timeout):
    """(status, http_status, detail) for one URL. Reads only the first bytes of the image."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, detail = classify(r.status, r.headers.get("Content-Type"), r.read(64))
            return status, r.status, detail
    except urllib.error.HTTPError as e:
        status, detail = classify(e.code, None, b"")
        return status, e.code, detail
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", e)
        return "unreachable", None, str(reason)[:200]


def check_all(rows, fetcher, workers, save, say=print):
    """Check [(dps_nbr, url)] in batches, calling save(batch_results) after each.

    Returns (counts dict, aborted reason or None). Stops before saving anything if the
    first OUTAGE_SAMPLE checks all got no HTTP answer.
    """
    counts = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            results = [(dps, url) + res for (dps, url), res in
                       zip(batch, pool.map(lambda r: fetcher(r[1]), batch))]
            if start == 0:
                sample = results[:OUTAGE_SAMPLE]
                if len(sample) >= min(OUTAGE_SAMPLE, len(rows)) and all(r[2] == "unreachable" for r in sample):
                    return counts, f"no HTTP answer for the first {len(sample)} photo URLs ({sample[0][4]})"
            save(results)
            for r in results:
                counts[r[2]] = counts.get(r[2], 0) + 1
            say(f"  checked {start + len(batch)} of {len(rows)}")
    return counts, None


def q(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


def save_sql(results, run_id):
    values = ",\n".join(f"({q(d)}, {q(u)}, {q(s)}, {q(h) if h is None else int(h)}, {q(det)}, now(), {run_id})"
                        for d, u, s, h, det in results)
    return ("INSERT INTO photo_check.result (dps_nbr, photo_url, status, http_status, detail, checked_at, run_id) "
            f"VALUES {values}\nON CONFLICT (dps_nbr) DO UPDATE SET photo_url = EXCLUDED.photo_url, "
            "status = EXCLUDED.status, http_status = EXCLUDED.http_status, detail = EXCLUDED.detail, "
            "checked_at = EXCLUDED.checked_at, run_id = EXCLUDED.run_id;")


def candidates(conn, recheck_days, limit, url_template):
    """[(dps_nbr, url)]: never checked first, then flagged, then stale."""
    sql = f"""
        SELECT {DPS}, p.photo_url
        FROM cleaned.individual_photo p
        LEFT JOIN photo_check.result r ON r.dps_nbr = {DPS}
        WHERE p.has_photo
          AND (r.dps_nbr IS NULL OR r.status <> 'ok'
               OR r.checked_at < now() - interval '{int(recheck_days)} days')
        ORDER BY (r.dps_nbr IS NOT NULL), (r.status = 'ok'), r.checked_at, 1
        {f'LIMIT {int(limit)}' if limit else ''};"""
    rows = [line.split("|", 1) for line in run_sql(conn, sql).splitlines() if "|" in line]
    if url_template:
        rows = [(d, url_template.replace("{dps_nbr}", d)) for d, _u in rows]
    return [tuple(r) for r in rows]


def report(conn, say=print):
    """Print the flagged records with names. Returns the number flagged."""
    if run_sql(conn, "SELECT to_regclass('photo_check.result') IS NOT NULL;").strip() != "t":
        say("no photo check has run yet (schema photo_check is missing)")
        return 0
    last = run_sql(conn, "SELECT run_id, started_at::timestamp(0), checked, ok, flagged, outcome "
                         "FROM photo_check.run ORDER BY run_id DESC LIMIT 1;").strip()
    if last:
        rid, at, checked, ok, flagged, outcome = last.split("|")
        say(f"last run #{rid} at {at}: {checked} checked, {ok} ok, {flagged} flagged ({outcome})")
    totals = run_sql(conn, "SELECT status, count(*) FROM photo_check.result GROUP BY 1 ORDER BY 1;")
    say("all results: " + (", ".join(f"{s} {n}" for s, n in (l.split("|") for l in totals.splitlines())) or "none"))
    rows = run_sql(conn, """
        SELECT r.dps_nbr, coalesce(b.nam_txt, '?'), r.status, coalesce(r.detail, ''), r.checked_at::timestamp(0)
        FROM photo_check.result r
        LEFT JOIN cleaned.individual i ON lpad(btrim(i.dps_nbr), 8, '0') = r.dps_nbr
        LEFT JOIN LATERAL (SELECT n.nam_txt FROM cleaned.person pe JOIN cleaned.name n ON n.per_idn = pe.per_idn
                           WHERE pe.ind_idn = i.ind_idn AND n.typ_cod = 'B' LIMIT 1) b ON true
        WHERE r.status <> 'ok' ORDER BY r.status, r.dps_nbr;""").splitlines()
    if rows:
        say(f"\nFLAGGED: {len(rows)} record(s) whose photo link does not resolve")
        say(f"{'dps_nbr':<9} {'name':<28} {'status':<12} {'checked':<20} detail")
        for line in rows:
            d, name, st, det, at = line.split("|")
            say(f"{d:<9} {name[:28]:<28} {st:<12} {at:<20} {det}")
    else:
        say("no flagged records")
    return len(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    ap.add_argument("--report", action="store_true", help="list flagged records and exit (no network)")
    ap.add_argument("--limit", type=int, default=0, help="check at most N records this run")
    ap.add_argument("--recheck-days", type=int, default=14, help="re-check ok links older than this")
    ap.add_argument("--workers", type=int, default=4, help="parallel requests (default 4; be gentle with DPS)")
    ap.add_argument("--timeout", type=float, default=10, help="seconds per request")
    ap.add_argument("--url-template", default="", help="override the photo URL; {dps_nbr} is replaced")
    a = ap.parse_args(argv)
    conn = a.connection

    try:
        if a.report:
            report(conn)
            return 0
        if run_sql(conn, "SELECT to_regclass('cleaned.individual_photo') IS NOT NULL;").strip() != "t":
            print("cleaned.individual_photo not found; run transform_to_cleaned.py first (SETUP.md)")
            return 1
        run_sql(conn, DDL)
        pruned = run_sql(conn, f"""
            WITH d AS (DELETE FROM photo_check.result WHERE dps_nbr NOT IN
                         (SELECT {DPS} FROM cleaned.individual_photo p WHERE p.has_photo) RETURNING 1)
            SELECT count(*) FROM d;""").strip()
        rows = candidates(conn, a.recheck_days, a.limit, a.url_template)
        run_id = run_sql(conn, "INSERT INTO photo_check.run DEFAULT VALUES RETURNING run_id;").strip()
        print(f"run #{run_id}: {len(rows)} photo links to check"
              + (f"; pruned {pruned} results for people no longer in cleaned" if pruned not in ("", "0") else ""))

        counts, aborted = check_all(rows, lambda url: fetch(url, a.timeout), a.workers,
                                    lambda res: run_sql(conn, save_sql(res, run_id)))
        ok = counts.get("ok", 0)
        checked = sum(counts.values())
        outcome = f"aborted: {aborted}" if aborted else "done"
        run_sql(conn, f"UPDATE photo_check.run SET finished_at = now(), checked = {checked}, ok = {ok}, "
                      f"flagged = {checked - ok}, outcome = {q(outcome[:500])} WHERE run_id = {run_id};")
    except DbError as e:
        print(f"ERROR {e}")
        return 1

    if aborted:
        print(f"STOPPED: DPS looks unreachable, {aborted}. No records were flagged. Try again later.")
        return 1
    print(f"checked {checked}: {ok} ok, {checked - ok} flagged"
          + "".join(f", {s} {n}" for s, n in sorted(counts.items()) if s != "ok"))
    print()
    report(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
