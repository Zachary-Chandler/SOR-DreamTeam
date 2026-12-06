"""Run log for the pipeline scripts (R10): one row per run in ops.run, read by the admin dashboard.

    run_id = ops_log.start(conn, "refresh", source="20261007_DATA-CURRENT.zip")
    ...
    ops_log.finish(conn, run_id, "ok", "loaded 108,280 people", {"added": 12})

Also applies docs/database/app_schema.sql (idempotent), since every writer needs it.
Standard library only.
"""
import json
import subprocess
from pathlib import Path

from apply_removals import DbError, psql_cmd, run_sql

APP_SCHEMA_SQL = Path(__file__).parent / "docs" / "database" / "app_schema.sql"


def ensure_app_schema(conn):
    # Same advisory lock as the API (api/db.py), so concurrent writers don't deadlock on the DDL.
    path = str(APP_SCHEMA_SQL).replace("'", "''")
    sql = f"SELECT pg_advisory_lock(7262001);\n\\i '{path}'\nSELECT pg_advisory_unlock(7262001);\n"
    p = subprocess.run(psql_cmd(conn, "-f", "-"), input=sql, capture_output=True, text=True)
    if p.returncode != 0:
        raise DbError(f"applying app_schema.sql failed: {p.stderr.strip()[:500]}")


def lit(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


def start(conn, job, source=None):
    ensure_app_schema(conn)
    return int(run_sql(conn, f"INSERT INTO ops.run (job, source) VALUES ({lit(job)}, {lit(source)}) "
                             "RETURNING run_id;").strip())


def finish(conn, run_id, outcome, summary, details=None):
    run_sql(conn, f"UPDATE ops.run SET finished_at = now(), outcome = {lit(outcome)}, "
                  f"summary = {lit(summary[:1000])}, details = {lit(json.dumps(details or {}, default=str))}::jsonb "
                  f"WHERE run_id = {int(run_id)};")


def audit(conn, actor, action, target=None, outcome="ok", detail=None):
    """Pipeline actions go into the same audit log as API calls (R11)."""
    run_sql(conn, "INSERT INTO audit.event (actor, role, action, target, outcome, detail) VALUES "
                  f"({lit(actor)}, 'pipeline', {lit(action)}, {lit(target)}, {lit(outcome)}, "
                  f"{lit(json.dumps(detail or {}, default=str))}::jsonb);")
