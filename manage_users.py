"""Create and manage API users (R11: the audit log records who did what).

    python3 manage_users.py [connection] add USERNAME --role analyst|reviewer|admin
    python3 manage_users.py [connection] list
    python3 manage_users.py [connection] disable USERNAME
    python3 manage_users.py [connection] rotate USERNAME          # new key; the old one stops working

`add` and `rotate` print the user's API key once. Only its SHA-256 is stored, so a lost key
can't be recovered; rotate it. Once any user exists, the API stops running in local
development mode and every request needs a key (X-API-Key header, or the dashboard's key box).

Roles: analyst (search, view, add entries), reviewer (same as analyst here; the face-detection
branch adds match review), admin (+ health dashboard and audit log). Standard library only.
"""
import argparse
import hashlib
import re
import secrets
import sys

import ops_log
from apply_removals import DbError, run_sql
from ops_log import lit

ROLES = ("analyst", "reviewer", "admin")


def new_key():
    return "g365_" + secrets.token_urlsafe(32)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("args", nargs="+", help="[connection] add|list|disable|rotate [USERNAME]")
    ap.add_argument("--role", choices=ROLES)
    a = ap.parse_intermixed_args(argv)
    args = a.args
    conn = args.pop(0) if args and args[0] not in ("add", "list", "disable", "rotate") else ""
    if not args:
        ap.error("missing command")
    cmd, rest = args[0], args[1:]
    try:
        ops_log.ensure_app_schema(conn)
        if cmd == "list":
            out = run_sql(conn, "SELECT username, role, disabled, created_at::timestamp(0) FROM app.user_account "
                                "ORDER BY username;")
            print(f"{'username':<20} {'role':<9} {'status':<9} created")
            for line in out.splitlines():
                u, r, d, c = line.split("|")
                print(f"{u:<20} {r:<9} {'disabled' if d == 't' else 'active':<9} {c}")
            return 0
        if len(rest) != 1:
            ap.error(f"{cmd} needs a USERNAME")
        user = rest[0]
        if not re.fullmatch(r"[A-Za-z0-9._@-]{2,64}", user):
            ap.error("username: 2-64 letters, digits, . _ @ -")
        if cmd == "add":
            if not a.role:
                ap.error("add needs --role")
            key = new_key()
            run_sql(conn, "INSERT INTO app.user_account (username, role, key_hash) VALUES "
                          f"({lit(user)}, {lit(a.role)}, {lit(hashlib.sha256(key.encode()).hexdigest())});")
            ops_log.audit(conn, "manage_users.py", "user_add", user, detail={"role": a.role})
            print(f"created {user} ({a.role}). API key, shown once:\n{key}")
        elif cmd == "rotate":
            key = new_key()
            n = run_sql(conn, f"UPDATE app.user_account SET key_hash = {lit(hashlib.sha256(key.encode()).hexdigest())}, "
                              f"disabled = false WHERE username = {lit(user)} RETURNING 1;").strip()
            if not n:
                print(f"no user {user}")
                return 1
            ops_log.audit(conn, "manage_users.py", "user_rotate_key", user)
            print(f"new API key for {user}, shown once:\n{key}")
        elif cmd == "disable":
            n = run_sql(conn, f"UPDATE app.user_account SET disabled = true WHERE username = {lit(user)} RETURNING 1;").strip()
            if not n:
                print(f"no user {user}")
                return 1
            ops_log.audit(conn, "manage_users.py", "user_disable", user)
            print(f"disabled {user}")
        else:
            ap.error(f"unknown command {cmd}")
        return 0
    except DbError as e:
        msg = str(e)
        print("ERROR " + ("that username already exists" if "user_account_pkey" in msg else msg))
        return 1


if __name__ == "__main__":
    sys.exit(main())
