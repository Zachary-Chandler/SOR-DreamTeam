"""Face Match accuracy and fairness report (NF1, NF2).

Usage:
    python3 evaluate_matching.py [connection] [--threshold 0.50] [--pairs 5000] [--photo-dir DIR]
        [--out docs/FACE_MATCH_EVALUATION.md]

What it measures, per demographic subgroup (sex x race, from the registry record):

  False match rate (FMR)   pairs of DIFFERENT registrants in the same subgroup whose score is at or
                           above the threshold, i.e. how often the reviewer would be shown a wrong
                           person. Same-subgroup pairs are the hard case: people who look alike on
                           paper. This needs only the embeddings already in facematch.face.
  False non-match rate     with --photo-dir (DIR/<dps_nbr>.jpg), each photo is altered (crop, tilt,
  (FNMR, proxy)            light, JPEG quality) and compared with the person's stored embedding: how
                           often the SAME person scores below the threshold. A proxy: DPS publishes
                           one current photo per person, so there are no real second photos.

A subgroup is flagged as a significant disparity when its FMR is more than twice the overall FMR
(and it has at least 200 pairs), or its FNMR is more than twice the overall FNMR. Subgroups with
fewer than 20 people are listed as too small to measure.

Writes a Markdown report (default docs/FACE_MATCH_EVALUATION.md) and prints a summary.
Needs numpy (and opencv for --photo-dir).
"""
import argparse
import datetime
import random
import sys
from pathlib import Path

import numpy as np

from apply_removals import DbError, run_sql
from facematch.engine import MODEL_NAME, REVIEW_THRESHOLD

MIN_PEOPLE = 20
MIN_PAIRS = 200


def load(conn):
    """[(dps, sex, race, embedding)] for real (non-synthetic) faces with a registry record."""
    rows = run_sql(conn, f"""
        SELECT f.dps_nbr, coalesce(sex.label, p.sex_cod, '?'), coalesce(rac.label, p.rac_cod, '?'),
               array_to_string(f.embedding, ',')
        FROM facematch.face f
        JOIN cleaned.individual i ON lpad(btrim(i.dps_nbr), 8, '0') = f.dps_nbr
        LEFT JOIN LATERAL (SELECT pp.sex_cod, pp.rac_cod FROM cleaned.person pp WHERE pp.ind_idn = i.ind_idn
                           ORDER BY pp.per_idn LIMIT 1) p ON true
        LEFT JOIN cleaned.code_label sex ON sex.tbl = 'PERSON' AND sex.col = 'SEX_COD' AND sex.val_cod = p.sex_cod
        LEFT JOIN cleaned.code_label rac ON rac.tbl = 'PERSON' AND rac.col = 'RAC_COD' AND rac.val_cod = p.rac_cod
        WHERE f.status = 'ok' AND f.model = '{MODEL_NAME}';""")
    out = []
    for line in rows.splitlines():
        if line.count("|") < 3:
            continue
        dps, sex, race, emb = line.split("|", 3)
        out.append((dps, sex, race, np.array([float(x) for x in emb.split(",")], np.float32)))
    return out


def impostor_scores(embs, pairs, rnd):
    n = len(embs)
    if n < 2:
        return np.array([])
    all_pairs = n * (n - 1) // 2
    if all_pairs <= pairs:
        idx = [(i, j) for i in range(n) for j in range(i + 1, n)]
    else:
        idx = set()
        while len(idx) < pairs:
            i, j = rnd.randrange(n), rnd.randrange(n)
            if i != j:
                idx.add((min(i, j), max(i, j)))
        idx = list(idx)
    a = np.stack([embs[i] for i, _ in idx])
    b = np.stack([embs[j] for _, j in idx])
    return (a * b).sum(axis=1)


def genuine_scores(people, photo_dir, rnd):
    """{dps: score of an altered copy of their photo vs their stored embedding}."""
    import cv2
    from facematch.engine import FaceEngine
    engine, out = FaceEngine(), {}
    for dps, _s, _r, emb in people:
        f = Path(photo_dir) / f"{dps}.jpg"
        img = cv2.imread(str(f)) if f.exists() else None
        if img is None:
            continue
        h, w = img.shape[:2]
        c = img[int(h * rnd.uniform(0, .08)):int(h * rnd.uniform(.92, 1)), int(w * rnd.uniform(0, .08)):int(w * rnd.uniform(.92, 1))]
        m = cv2.getRotationMatrix2D((c.shape[1] / 2, c.shape[0] / 2), rnd.uniform(-10, 10), 1)
        c = cv2.warpAffine(c, m, (c.shape[1], c.shape[0]), borderMode=cv2.BORDER_REPLICATE)
        c = cv2.convertScaleAbs(c, alpha=rnd.uniform(.75, 1.2), beta=rnd.uniform(-20, 20))
        c = cv2.imdecode(cv2.imencode(".jpg", c, [cv2.IMWRITE_JPEG_QUALITY, rnd.randint(35, 80)])[1], 1)
        face = engine.embed(c)
        out[dps] = float(face.embedding @ emb) if face is not None else -1.0   # no face found counts as a miss
    return out


def pct(x):
    return "n/a" if x is None else f"{100 * x:.2f}%"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    ap.add_argument("--threshold", type=float, default=REVIEW_THRESHOLD)
    ap.add_argument("--pairs", type=int, default=5000, help="impostor pairs sampled per subgroup")
    ap.add_argument("--photo-dir", help="DIR/<dps_nbr>.jpg photos for the false non-match proxy")
    ap.add_argument("--out", default=str(Path(__file__).parent / "docs" / "FACE_MATCH_EVALUATION.md"))
    a = ap.parse_args(argv)
    rnd = random.Random(42)
    t = a.threshold
    try:
        people = load(a.connection)
    except DbError as e:
        print(f"ERROR {e}")
        return 1
    if len(people) < 2:
        print("fewer than 2 embedded faces; run embed_faces.py first")
        return 1

    groups = {}
    for p in people:
        groups.setdefault((p[1], p[2]), []).append(p)
    overall_imp = impostor_scores([p[3] for p in people], a.pairs * 4, rnd)
    overall_fmr = float((overall_imp >= t).mean()) if len(overall_imp) else None
    gen = genuine_scores(people, a.photo_dir, rnd) if a.photo_dir else {}
    overall_fnmr = (sum(1 for s in gen.values() if s < t) / len(gen)) if gen else None

    rows, flags = [], []
    for (sex, race), members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        n = len(members)
        if n < MIN_PEOPLE:
            rows.append((f"{sex} / {race}", n, None, None, None, None, None, "too few people to measure"))
            continue
        imp = impostor_scores([m[3] for m in members], a.pairs, rnd)
        fmr = float((imp >= t).mean())
        g = [gen[m[0]] for m in members if m[0] in gen]
        fnmr = (sum(1 for s in g if s < t) / len(g)) if g else None
        note = []
        if overall_fmr is not None and len(imp) >= MIN_PAIRS and fmr > 2 * max(overall_fmr, 1 / len(imp)):
            note.append("FMR more than 2x overall")
        if fnmr is not None and overall_fnmr is not None and fnmr > 2 * max(overall_fnmr, 1 / len(g)):
            note.append("FNMR more than 2x overall")
        if note:
            flags.append(f"{sex} / {race}: {', '.join(note)}")
        rows.append((f"{sex} / {race}", n, len(imp), fmr, float(np.percentile(imp, 99)), len(g) or None, fnmr,
                     "; ".join(note) or "ok"))

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "# Face Match evaluation", "",
        f"Generated {now} by `evaluate_matching.py` from {len(people)} embedded registrant photos "
        f"(model `{MODEL_NAME}`), threshold **{t:.2f}**. Regenerate after each `embed_faces.py` run; see "
        "`docs/FACE_MATCH.md` for what the score means.", "",
        "## Overall", "",
        "| Measure | Value |", "| --- | --- |",
        f"| Different-person pairs compared | {len(overall_imp):,} |",
        f"| False match rate at {t:.2f} | {pct(overall_fmr)} |",
        f"| Different-person score, 99th percentile | {np.percentile(overall_imp, 99):.3f} |",
        f"| Different-person score, maximum | {overall_imp.max():.3f} |",
        f"| Same-person (altered photo) comparisons | {len(gen) if gen else 'not run (no --photo-dir)'} |",
        f"| False non-match rate at {t:.2f} (proxy) | {pct(overall_fnmr)} |",
        "", "## By subgroup (sex / race, as recorded by DPS)", "",
        "| Subgroup | People | Pairs | FMR | 99th pct impostor score | Same-person tests | FNMR (proxy) | Finding |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"]
    for name, n, pairs, fmr, p99, gn, fnmr, note in rows:
        lines.append(f"| {name} | {n} | {pairs or '—'} | {pct(fmr)} | {'—' if p99 is None else f'{p99:.3f}'} | "
                     f"{gn or '—'} | {pct(fnmr)} | {note} |")
    lines += ["", "## Disclosure", ""]
    lines += ([f"- **Significant disparity:** {f}" for f in flags] if flags else
              ["- No subgroup with enough data showed a false match or false non-match rate more than twice the overall rate."])
    lines += ["", "## Limits of this evaluation", "",
              "- DPS publishes one current photo per person, so false non-match is measured on altered copies of the same photo, "
              "not a second real photo. Real-world misses (aging, different camera, pose) will be higher.",
              "- Race and sex are DPS's recorded categories; ethnicity and age are not broken out.",
              "- Subgroups with fewer than 20 people are not measured. Small subgroups have wide error bars.",
              "- Every candidate at or above the threshold still goes to a human reviewer (R8); the score alone is never an identification."]
    Path(a.out).write_text("\n".join(lines) + "\n")
    print(f"{len(people)} faces, {len(groups)} subgroups; overall FMR {pct(overall_fmr)}, FNMR {pct(overall_fnmr)}")
    print("\n".join(flags) if flags else "no significant disparity flagged")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
