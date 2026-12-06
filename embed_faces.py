"""Vectorized photo store (F5): fetch registrant photos, embed the face, store the vector.

Usage:
    python3 embed_faces.py [connection] [--limit N] [--workers W] [--all]
    python3 embed_faces.py [connection] --photo-dir DIR       # photos from DIR/<dps_nbr>.jpg instead of DPS

For everyone the export says has a photo, it downloads the current DPS photo
(cleaned.individual_photo.photo_url), finds the face, and stores its embedding in
facematch.face, which the Face Match API searches (docs/FACE_MATCH.md). Only new people and
people whose photo date changed are processed, so the biweekly refresh only re-embeds what
changed (F2). --all redoes everyone.

Each person gets a status, so nothing is skipped silently (R12):
    ok             face found, embedding stored
    no_face        photo downloaded but no face found in it
    fetch_failed   the photo URL did not return an image (detail says why)

Photos themselves are not kept, only the 128-number embedding. If the first batch of
downloads all fail, DPS is treated as down and the run stops without marking anyone.

Needs numpy and opencv (pip install -r facematch/requirements.txt) and the models
(python3 models/download_models.py). Exit codes: 0 done, 1 error or DPS unreachable.
"""
import argparse
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ops_log
from apply_removals import DbError, run_sql
from facematch.engine import MODEL_NAME, FaceEngine, ImageError, decode_image

BATCH = 100
OUTAGE_SAMPLE = 20
DPS = "lpad(btrim(p.dps_nbr), 8, '0')"


def q(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


def candidates(conn, everyone, limit, photo_dir):
    """[(dps_nbr, photo_url, photo_date)] to embed."""
    where = "p.has_photo" if not photo_dir else "true"
    changed = "" if everyone else (
        "AND (f.dps_nbr IS NULL OR f.photo_date IS DISTINCT FROM p.latest_photo_date "
        "OR f.model IS DISTINCT FROM " + q(MODEL_NAME) + ")")
    rows = run_sql(conn, f"""
        SELECT {DPS}, p.photo_url, coalesce(p.latest_photo_date::text, '')
        FROM cleaned.individual_photo p LEFT JOIN facematch.face f ON f.dps_nbr = {DPS}
        WHERE {where} {changed}
        ORDER BY (f.dps_nbr IS NOT NULL), 1 {f'LIMIT {int(limit)}' if limit and not photo_dir else ''};""")
    out = [tuple(line.split("|", 2)) for line in rows.splitlines() if "|" in line]
    if photo_dir:  # only people who have a file in the folder
        files = {f.stem: f for f in Path(photo_dir).iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png")}
        out = [(d, str(files[d]), when) for d, _u, when in out if d in files]
        out = out[:limit] if limit else out
    return out


def fetch(url, timeout=15):
    if not url.startswith("http"):
        return Path(url).read_bytes()
    req = urllib.request.Request(url, headers={"User-Agent": "sor-face-embed/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if not (r.headers.get("Content-Type") or "").lower().startswith("image/"):
            raise ImageError(f"not an image ({r.headers.get('Content-Type')})")
        return r.read()


def process(engine, row):
    dps, url, _when = row
    try:
        data = fetch(url)
    except urllib.error.HTTPError as e:
        return dps, "fetch_failed", f"HTTP {e.code}", None, False
    except (urllib.error.URLError, OSError) as e:
        return dps, "fetch_failed", f"no answer: {getattr(e, 'reason', e)}"[:200], None, True
    except ImageError as e:
        return dps, "fetch_failed", str(e)[:200], None, False
    try:
        face = engine.embed(decode_image(data))
    except ImageError as e:
        return dps, "fetch_failed", str(e)[:200], None, False
    if face is None:
        return dps, "no_face", "no face found in the photo", None, False
    return dps, "ok", None, face.embedding, False


def save_sql(results, dates):
    vals = []
    for dps, status, detail, emb, _net in results:
        arr = "NULL" if emb is None else "'{" + ",".join(f"{x:.6f}" for x in emb) + "}'::real[]"
        when = dates.get(dps) or None
        vals.append(f"({q(dps)}, {q(status)}, {q(detail)}, {arr}, {q(MODEL_NAME)}, "
                    f"{q(when) + '::timestamp' if when else 'NULL'}, now())")
    return ("INSERT INTO facematch.face (dps_nbr, status, detail, embedding, model, photo_date, embedded_at) VALUES "
            + ",\n".join(vals) + "\nON CONFLICT (dps_nbr) DO UPDATE SET status = EXCLUDED.status, "
            "detail = EXCLUDED.detail, embedding = EXCLUDED.embedding, model = EXCLUDED.model, "
            "photo_date = EXCLUDED.photo_date, embedded_at = EXCLUDED.embedded_at;")


def run(conn, everyone=False, limit=0, workers=4, photo_dir=None, say=print):
    """Returns (exit code, counts)."""
    engine = FaceEngine()
    run_id = ops_log.start(conn, "embed_faces", source=photo_dir or "DPS photo URLs")
    pruned = run_sql(conn, f"""
        WITH d AS (DELETE FROM facematch.face WHERE dps_nbr NOT IN
                     (SELECT {DPS} FROM cleaned.individual_photo p) RETURNING 1)
        SELECT count(*) FROM d;""").strip()
    rows = candidates(conn, everyone, limit, photo_dir)
    dates = {d: when for d, _u, when in rows}
    say(f"{len(rows)} photos to embed" + (f"; pruned {pruned} faces of people no longer in cleaned"
                                           if pruned not in ("", "0") else ""))
    counts = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            results = list(pool.map(lambda r: process(engine, r), batch))
            if start == 0:
                sample = results[:OUTAGE_SAMPLE]
                if sample and all(r[4] for r in sample):
                    msg = f"no answer for the first {len(sample)} photos ({sample[0][2]})"
                    ops_log.finish(conn, run_id, "error", f"stopped: {msg}", {"aborted": msg})
                    say(f"STOPPED: photo host looks unreachable, {msg}. Nobody was marked.")
                    return 1, counts
            run_sql(conn, save_sql(results, dates))
            for r in results:
                counts[r[1]] = counts.get(r[1], 0) + 1
            say(f"  embedded {start + len(batch)} of {len(rows)}")
    total = run_sql(conn, "SELECT count(*) FROM facematch.face WHERE status = 'ok';").strip()
    flagged = sum(n for s, n in counts.items() if s != "ok")
    summary = (f"{len(rows)} processed: {counts.get('ok', 0)} embedded, {flagged} flagged; "
               f"{total} faces searchable")
    ops_log.finish(conn, run_id, "warning" if flagged else "ok", summary,
                   {"counts": counts, "searchable": int(total or 0), "pruned": int(pruned or 0)})
    say(summary + "".join(f", {s} {n}" for s, n in sorted(counts.items()) if s != "ok"))
    return 0, counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    ap.add_argument("--all", action="store_true", help="re-embed everyone, not just new/changed photos")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--photo-dir", help="read photos from DIR/<dps_nbr>.jpg instead of DPS (demo, testing)")
    a = ap.parse_args(argv)
    try:
        code, _ = run(a.connection, a.all, a.limit, a.workers, a.photo_dir)
        return code
    except (DbError, FileNotFoundError) as e:
        print(f"ERROR {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
