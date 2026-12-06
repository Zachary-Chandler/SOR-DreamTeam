"""Admin: health dashboard data (R10) and the audit trail (R11). Admin role only."""
import csv
import io
import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from . import audit, matching
from .auth import User, current_user, require
from .db import exists, fetch_all, fetch_one, ro

router = APIRouter(prefix="/api")


@router.get("/me")
def me(user: User = Depends(current_user)):
    return {"username": user.username, "role": user.role, "dev_mode": user.dev}


def _count(sql):
    row = fetch_one(sql)
    return row["n"] if row else None


@router.get("/admin/health")
def health_dashboard(user: User = Depends(require("admin"))):
    """R10: recent pipeline runs, record counts, and anything that went wrong or needs attention."""
    out = {"generated_at": datetime.now(timezone.utc), "warnings": []}
    schemas = {r["nspname"] for r in fetch_all(
        "SELECT nspname FROM pg_namespace WHERE nspname IN "
        "('sor','cleaned','removals','photo_check','facematch','ops','sor_new','cleaned_new','cleaned_old')")}
    out["counts"] = {
        "sor_people": _count('SELECT count(*) AS n FROM sor."INDV"') if "sor" in schemas else None,
        "cleaned_people": _count("SELECT count(*) AS n FROM cleaned.individual") if "cleaned" in schemas else None,
        "cleaned_offenses": _count("SELECT count(*) AS n FROM cleaned.offense") if "cleaned" in schemas else None,
        "people_with_photo": _count("SELECT count(*) AS n FROM cleaned.individual_photo WHERE has_photo")
        if "cleaned" in schemas else None,
    }
    if out["counts"]["sor_people"] != out["counts"]["cleaned_people"]:
        out["warnings"].append("sor and cleaned have different numbers of people: run the transform and "
                               "apply_removals.py --reapply")
    staging = sorted(schemas & {"sor_new", "cleaned_new", "cleaned_old"})
    if staging:
        out["warnings"].append(f"staging schema(s) {', '.join(staging)} exist: a load is running or one failed")
    out["last_load"] = fetch_one("SELECT source_zip, loaded_at FROM sor._load_info ORDER BY loaded_at DESC LIMIT 1") \
        if exists("sor._load_info") else None
    out["runs"] = fetch_all("""
        SELECT run_id, job, started_at, finished_at, outcome, source, summary,
               extract(epoch FROM finished_at - started_at)::int AS seconds
        FROM ops.run ORDER BY started_at DESC LIMIT 25""") if exists("ops.run") else []
    stuck = [r for r in out["runs"] if r["outcome"] == "running"
             and r["started_at"] < datetime.now(timezone.utc) - timedelta(hours=6)]
    if stuck:
        out["warnings"].append(f"{len(stuck)} run(s) still 'running' after 6 hours (crashed?)")
    bad = [r for r in out["runs"][:10] if r["outcome"] in ("error", "warning")]
    out["warnings"] += [f"{r['job']} run #{r['run_id']} ({r['outcome']}): {r['summary']}" for r in bad]
    last_refresh = next((r for r in out["runs"] if r["job"] == "refresh" and r["outcome"] in ("ok", "warning")), None)
    if out["runs"] and (not last_refresh or last_refresh["started_at"] < datetime.now(timezone.utc) - timedelta(days=16)):
        out["warnings"].append("no successful refresh in the last 16 days (DPS updates about every 2 weeks)")
    out["removals"] = fetch_one("""
        SELECT (SELECT count(*) FROM removals.removed_individual) AS people,
               (SELECT count(*) FROM removals.notice) AS notices,
               (SELECT max(applied_at) FROM removals.notice) AS last_applied""") if exists("removals.notice") else None
    out["photo_links"] = fetch_one("""
        SELECT count(*) FILTER (WHERE status = 'ok') AS ok, count(*) FILTER (WHERE status <> 'ok') AS flagged,
               (SELECT max(started_at) FROM photo_check.run) AS last_check
        FROM photo_check.result""") if exists("photo_check.result") else None
    if out["photo_links"] and out["photo_links"]["flagged"]:
        out["warnings"].append(f"{out['photo_links']['flagged']} photo link(s) flagged as not resolving (R12)")
    out["faces"] = {r["status"]: r["n"] for r in fetch_all(
        "SELECT status, count(*) AS n FROM facematch.face GROUP BY status")} if exists("facematch.face") else {}
    out["face_matching"] = matching.status(user)
    out["review"] = fetch_one("""
        SELECT count(*) FILTER (WHERE review_status = 'pending') AS pending,
               min(r.at) FILTER (WHERE review_status = 'pending') AS oldest_pending,
               count(*) FILTER (WHERE review_status = 'confirmed') AS confirmed,
               count(*) FILTER (WHERE review_status = 'rejected') AS rejected
        FROM facematch.candidate c JOIN facematch.request r USING (request_id)""") if exists("facematch.candidate") else None
    out["match_requests_24h"] = fetch_one("""
        SELECT count(*) AS total, count(*) FILTER (WHERE status = 'error') AS errors,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS median_ms,
               percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms
        FROM facematch.request WHERE at > now() - interval '24 hours'""") if exists("facematch.request") else None
    out["audit_problems_24h"] = fetch_all("""
        SELECT action, outcome, count(*) AS n FROM audit.event
        WHERE at > now() - interval '24 hours' AND outcome <> 'ok' GROUP BY 1, 2 ORDER BY 3 DESC""") \
        if exists("audit.event") else []
    audit.log(user, "admin_health")
    return out


@router.get("/admin/audit")
def audit_log(start: Optional[datetime] = None, end: Optional[datetime] = None,
              actor: Optional[str] = Query(None, max_length=100), action: Optional[str] = Query(None, max_length=50),
              outcome: Optional[str] = Query(None, pattern="^(ok|error|denied)$"),
              format: str = Query("json", pattern="^(json|csv)$"), limit: int = Query(500, ge=1, le=50000),
              user: User = Depends(require("admin"))):
    """R11: everything that happened in a time range (default: the last 7 days): searches, views,
    match requests, match errors, reviewer decisions and who made them, entries, pipeline runs.
    format=csv downloads it."""
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(days=7)
    if start > end:
        raise HTTPException(status_code=422, detail="start is after end")
    rows = fetch_all("""
        SELECT event_id, at, actor, role, action, target, outcome, detail FROM audit.event
        WHERE at >= %s AND at <= %s AND (%s::text IS NULL OR actor = %s) AND (%s::text IS NULL OR action = %s)
          AND (%s::text IS NULL OR outcome = %s)
        ORDER BY at, event_id LIMIT %s""", (start, end, actor, actor, action, action, outcome, outcome, limit), pool=ro)
    audit.log(user, "audit_export", None, detail={"start": start, "end": end, "actor": actor, "action": action,
                                                   "outcome": outcome, "rows": len(rows), "format": format})
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["event_id", "at", "actor", "role", "action", "target", "outcome", "detail"])
        for r in rows:
            w.writerow([r["event_id"], r["at"].isoformat(), r["actor"], r["role"], r["action"], r["target"],
                        r["outcome"], json.dumps(r["detail"], default=str)])
        return Response(buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="audit_{start:%Y%m%d}_{end:%Y%m%d}.csv"'})
    return {"start": start, "end": end, "count": len(rows), "truncated": len(rows) == limit, "items": rows}
