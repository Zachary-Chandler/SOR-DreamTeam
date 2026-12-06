"""Append-only audit log (R11): every search, view, match request, match error, review
decision, entry and admin action, with who did it and when. Table audit.event."""
import json
import logging

from .db import rw

log = logging.getLogger("api")


def log_event(actor, role, action, target=None, outcome="ok", detail=None):
    try:
        with rw.connection() as conn:
            conn.execute("INSERT INTO audit.event (actor, role, action, target, outcome, detail) "
                         "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
                         (actor, role, action, None if target is None else str(target), outcome,
                          json.dumps(detail or {}, default=str)))
    except Exception:
        # Never fail the user's request because the audit insert failed, but make it loud.
        log.exception("AUDIT WRITE FAILED: %s %s %s", actor, action, target)


def log(user, action, target=None, outcome="ok", detail=None):
    log_event(user.username if user else "unknown", user.role if user else None, action, target, outcome, detail)
