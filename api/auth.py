"""Who is calling (R11 "who made them") and what they may do.

Users are created with manage_users.py; each has a role and an API key, sent as X-API-Key.
Only a SHA-256 of the key is stored.

    analyst   search, view, add entries (R1), submit images for matching (R7), see alerts (R9)
    reviewer  everything an analyst can, plus confirm/reject candidate matches (R8)
    admin     everything, plus the health dashboard (R10) and the audit log (R11)

With no users and no API_KEY set, the API runs in local development mode: every caller is
"local-dev" with the admin role, and the dashboard says so. Create a user to turn that off.
The older shared API_KEY still works and maps to user "shared-key" with the admin role.
"""
import hashlib
import os
import time
from typing import Optional

from fastapi import Depends, Header, HTTPException, Request

from . import audit
from .db import fetch_one, rw

ROLES = {"analyst": 1, "reviewer": 2, "admin": 3}
SHARED_KEY = os.getenv("API_KEY", "")
_users_cache = {"at": 0.0, "any": False}


class User:
    def __init__(self, username, role, dev=False):
        self.username, self.role, self.dev = username, role, dev

    def can(self, role):
        return ROLES[self.role] >= ROLES[role]


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def users_exist():
    now = time.monotonic()
    if now - _users_cache["at"] > 10:
        row = fetch_one("SELECT EXISTS (SELECT 1 FROM app.user_account WHERE NOT disabled) AS any", pool=rw)
        _users_cache.update(at=now, any=bool(row and row["any"]))
    return _users_cache["any"]


def current_user(request: Request, x_api_key: Optional[str] = Header(default=None)) -> User:
    if x_api_key:
        row = fetch_one("SELECT username, role FROM app.user_account WHERE key_hash = %s AND NOT disabled",
                        (key_hash(x_api_key),), pool=rw)
        if row:
            return User(row["username"], row["role"])
        if SHARED_KEY and x_api_key == SHARED_KEY:
            return User("shared-key", "admin")
    elif not SHARED_KEY and not users_exist():
        return User("local-dev", "admin", dev=True)
    audit.log(None, "auth", request.url.path, "denied", {"reason": "missing or invalid API key"})
    raise HTTPException(status_code=401, detail="Missing or invalid API key")


def require(role):
    def dep(user: User = Depends(current_user)) -> User:
        if not user.can(role):
            audit.log(user, "auth", None, "denied", {"needs_role": role})
            raise HTTPException(status_code=403, detail=f"Needs the {role} role")
        return user
    return dep
