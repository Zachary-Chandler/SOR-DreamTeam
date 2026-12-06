"""Database access for the API: a read-only pool for registry data and a writer pool for the
app schemas (audit log, user entries, match requests, reviews; docs/database/app_schema.sql)."""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()
log = logging.getLogger("api")
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://localhost/sor")
SCHEMA_LOCK = 7262001
APP_SCHEMA_SQL = Path(__file__).resolve().parent.parent / "docs" / "database" / "app_schema.sql"

# Registry reads can never write, whatever the SQL says.
ro = ConnectionPool(conninfo=DATABASE_URL, min_size=1, max_size=int(os.getenv("DB_POOL_SIZE", "10")), open=False,
                    kwargs={"row_factory": dict_row, "autocommit": True,
                            "options": "-c default_transaction_read_only=on -c statement_timeout=5000"})
rw = ConnectionPool(conninfo=DATABASE_URL, min_size=1, max_size=5, open=False,
                    kwargs={"row_factory": dict_row, "autocommit": True, "options": "-c statement_timeout=10000"})


def open_pools():
    ro.open()
    rw.open()
    try:
        with rw.connection() as conn:
            # Several API workers start at once; one at a time applies the DDL.
            conn.execute("SELECT pg_advisory_lock(%s)", (SCHEMA_LOCK,))
            try:
                conn.execute(APP_SCHEMA_SQL.read_text())
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (SCHEMA_LOCK,))
    except Exception:  # the registry search still works without the app schemas
        log.exception("could not apply app_schema.sql; writes (audit, entries, matching) will fail")


def close_pools():
    ro.close()
    rw.close()


def fetch_all(sql, params=(), pool=None):
    try:
        with (pool or ro).connection() as conn:
            return conn.execute(sql, params).fetchall()
    except Exception:
        log.exception("query failed")
        # Don't leak connection strings, SQL, or internals to the client.
        raise HTTPException(status_code=503, detail="Database unavailable or query failed")


def fetch_one(sql, params=(), pool=None):
    rows = fetch_all(sql, params, pool)
    return rows[0] if rows else None


def write(sql, params=()):
    """Run one statement on the writer pool; returns rows if it has RETURNING."""
    try:
        with rw.connection() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else []
    except Exception:
        log.exception("write failed")
        raise HTTPException(status_code=503, detail="Database unavailable or write failed")


def exists(regclass):
    row = fetch_one("SELECT to_regclass(%s) IS NOT NULL AS ok", (regclass,))
    return bool(row and row["ok"])
