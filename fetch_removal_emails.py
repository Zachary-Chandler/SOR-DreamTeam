"""Check Gmail for new DPS removal emails and apply each one with apply_removals.py.

Usage:
    python3 fetch_removal_emails.py [connection]                # check once, apply anything new
    python3 fetch_removal_emails.py [connection] --check        # only log in and list what it finds; changes nothing
    python3 fetch_removal_emails.py [connection] --dry-run      # preview each new email, change nothing
    python3 fetch_removal_emails.py [connection] --loop 24      # keep running, check every 24 hours
      [--days 30] [--mailbox "[Gmail]/All Mail"]

Settings come from the environment or the repo's .env file (gitignored):
    GMAIL_ADDRESS        the Gmail address DPS sends the notices to
    GMAIL_APP_PASSWORD   a Gmail *app password* (Google Account > Security > App passwords),
                         not your normal password. Needs 2-Step Verification turned on.
    REMOVAL_NOTICE_DIR   optional: where to keep a copy of each email (default data/removal_notices,
                         which is gitignored)

What one run does
1. Logs in to Gmail over IMAP (SSL) and looks for emails from TxSOR@dps.texas.gov received in
   the last --days days (default 30). It reads them without marking them as read.
2. Skips any email it has already handled (by Message-ID, kept in removals.fetched_email).
3. Checks the email is really from DPS: the subject must be "Removal from Texas Sex Offender
   Registry", the From address must be @dps.texas.gov, and Gmail's own check
   (Authentication-Results from mx.google.com) must say dmarc=pass for dps.texas.gov. An email
   that fails is NOT applied; it's recorded as rejected and reported.
4. Saves a copy of the email (private folder, owner-only permissions), then runs the same five
   steps as `apply_removals.py NOTICE` on it.
5. Records the result in removals.fetched_email, the run log (ops.run) and the audit log.

Exit codes: 0 done (or nothing new), 1 error (Gmail login, database), 2 an email was rejected or
refused (see the output), 3 an email was applied but someone was missed.
Standard library only; Python 3.8+.
"""
import argparse
import email
import email.policy
import email.utils
import imaplib
import os
import re
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import apply_removals as ar

ROOT = Path(__file__).resolve().parent
DPS_FROM = "TxSOR@dps.texas.gov"
DPS_DOMAIN = "dps.texas.gov"
SUBJECT = "Removal from Texas Sex Offender Registry"
IMAP_HOST = "imap.gmail.com"
EXIT_OK, EXIT_ERROR, EXIT_REJECTED, EXIT_PARTIAL = 0, 1, 2, 3

TRACK_DDL = """
CREATE SCHEMA IF NOT EXISTS removals;
CREATE TABLE IF NOT EXISTS removals.fetched_email (
  message_id text PRIMARY KEY,
  received text,                 -- the email's Date header
  outcome text NOT NULL,         -- applied | partial | rejected_sender | refused
  notice_hash text,
  detail text,
  processed_at timestamptz NOT NULL DEFAULT now()
);
"""


def load_dotenv(path=ROOT / ".env"):
    """Read KEY=VALUE lines from .env into os.environ (values already set win)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def lit(v):
    return "NULL" if v is None else "'" + str(v).replace("'", "''") + "'"


# ---------- is it really from DPS? ----------

def gmail_auth_results(msg):
    """The Authentication-Results header Gmail itself added (the first one, from mx.google.com).
    Headers further down could have been written by the sender, so only the first is trusted."""
    for value in msg.get_all("Authentication-Results") or []:
        value = " ".join(str(value).split())
        return value if value.lower().startswith("mx.google.com;") else None
    return None


def check_sender(msg):
    """(ok, reason) for whether this email is a genuine DPS removal notice."""
    subject = " ".join(str(msg.get("Subject", "")).split())
    if SUBJECT.lower() not in subject.lower():
        return False, f"subject is {subject!r}, not {SUBJECT!r}"
    _name, addr = email.utils.parseaddr(str(msg.get("From", "")))
    if not addr.lower().endswith("@" + DPS_DOMAIN):
        return False, f"From address {addr!r} is not @{DPS_DOMAIN}"
    auth = gmail_auth_results(msg)
    if not auth:
        return False, "no Authentication-Results header from mx.google.com (was this downloaded from Gmail?)"
    if not re.search(r"\bdmarc=pass\b[^;]*\bheader\.from=" + re.escape(DPS_DOMAIN) + r"\b", auth, re.I):
        return False, f"Gmail did not record a DMARC pass for {DPS_DOMAIN}: {auth[:200]}"
    return True, f"DMARC pass for {DPS_DOMAIN} (checked by mx.google.com)"


# ---------- Gmail ----------

class Gmail:
    """Read-only access to one Gmail mailbox over IMAP."""

    def __init__(self, address, app_password, mailbox=None, host=IMAP_HOST):
        self.imap = imaplib.IMAP4_SSL(host)
        self.imap.login(address, app_password)
        # All Mail also finds notices that were archived or labeled; fall back to the inbox.
        for box in ([mailbox] if mailbox else ['"[Gmail]/All Mail"', "INBOX"]):
            if self.imap.select(box, readonly=True)[0] == "OK":
                self.mailbox = box
                break
        else:
            raise imaplib.IMAP4.error(f"could not open mailbox {mailbox or 'All Mail / INBOX'}")

    def find(self, days):
        """Raw bytes of every email from DPS in the last `days` days, oldest first."""
        since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = self.imap.uid("SEARCH", None, f'(FROM "{DPS_FROM}" SINCE {since})')
        if typ != "OK":
            raise imaplib.IMAP4.error(f"search failed: {data}")
        out = []
        for uid in data[0].split():
            typ, parts = self.imap.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: don't mark as read
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if typ == "OK" and raw:
                out.append(raw)
        return out

    def close(self):
        try:
            self.imap.logout()
        except Exception:
            pass


# ---------- one run ----------

def already_handled(conn, message_ids):
    if not message_ids:
        return set()
    ar.run_sql(conn, TRACK_DDL)
    ids = ",".join(lit(m) for m in message_ids)
    return set(ar.run_sql(conn, f"SELECT message_id FROM removals.fetched_email WHERE message_id IN ({ids});")
               .splitlines())


def record(conn, message_id, received, outcome, notice_hash=None, detail=None):
    ar.run_sql(conn, TRACK_DDL + "INSERT INTO removals.fetched_email (message_id, received, outcome, notice_hash, detail) "
                     f"VALUES ({lit(message_id)}, {lit(received)}, {lit(outcome)}, {lit(notice_hash)}, "
                     f"{lit((detail or '')[:1000])}) ON CONFLICT (message_id) DO NOTHING;")


def save_copy(raw, msg, folder):
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    when = email.utils.parsedate_to_datetime(msg["Date"]) if msg["Date"] else None
    stamp = when.strftime("%Y%m%d-%H%M%S") if when else "undated"
    path = folder / f"{stamp}_{ar.hashlib.sha256(raw).hexdigest()[:12]}.eml"
    path.write_bytes(raw)
    os.chmod(path, 0o600)
    return path


def process(conn, raws, dry_run=False, check_only=False, folder=None, say=print):
    """Handle a list of raw emails. Returns (exit code, counts)."""
    msgs = [(raw, email.message_from_bytes(raw, policy=email.policy.default)) for raw in raws]
    ids = [str(m.get("Message-ID") or ar.hashlib.sha256(r).hexdigest()).strip() for r, m in msgs]
    done = already_handled(conn, ids) if not check_only else set()
    counts = {"found": len(msgs), "new": 0, "applied": 0, "rejected": 0, "refused": 0, "partial": 0}
    code = EXIT_OK
    for (raw, msg), mid in zip(msgs, ids):
        received = str(msg.get("Date", ""))
        if mid in done:
            continue
        counts["new"] += 1
        ok, why = check_sender(msg)
        say(f"\n== email from {msg.get('From')} dated {received}")
        say(f"   sender check: {'ok' if ok else 'REJECTED'}, {why}")
        if check_only:
            n = len(ar.parse_notice(ar.read_notice(raw)))
            say(f"   {n} people listed (--check: nothing applied)")
            continue
        if not ok:
            counts["rejected"] += 1
            code = max(code, EXIT_REJECTED)
            if not dry_run:
                record(conn, mid, received, "rejected_sender", detail=why)
                _audit(conn, "removal_email_rejected", mid, "denied", {"reason": why})
            continue
        try:
            result = ar.process_notice(raw, conn, dry_run=dry_run, say=lambda s: say("   " + s))
        except ar.Refusal as e:
            say(f"   refused: {e}")
            counts["refused"] += 1
            code = max(code, EXIT_REJECTED)
            if not dry_run:
                record(conn, mid, received, "refused", detail=str(e))
            continue
        if dry_run:
            continue
        path = save_copy(raw, msg, folder)
        say(f"   saved a copy to {path}")
        ar.log_notice(conn, result)
        outcome = "applied" if result["outcome"] == "ok" else "partial"
        counts["applied" if outcome == "applied" else "partial"] += 1
        if outcome == "partial":
            code = EXIT_PARTIAL if code != EXIT_REJECTED else code
        record(conn, mid, received, outcome, result["notice_hash"],
               f"{result['records_in_notice']} people, {result['total_rows_deleted']} rows deleted")
    return code, counts


def _audit(conn, action, target, outcome, detail):
    try:
        import ops_log
        ops_log.audit(conn, "fetch_removal_emails.py", action, target, outcome, detail)
    except ar.DbError as e:
        print(f"WARNING could not write the audit log: {e}", file=sys.stderr)


def run_once(a, say=print):
    address, password = os.getenv("GMAIL_ADDRESS", ""), os.getenv("GMAIL_APP_PASSWORD", "")
    if not address or not password:
        say("ERROR set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env (see the top of this file)")
        return EXIT_ERROR
    folder = Path(os.getenv("REMOVAL_NOTICE_DIR") or ROOT / "data" / "removal_notices").expanduser()
    try:
        box = Gmail(address, password.replace(" ", ""), a.mailbox)
    except (imaplib.IMAP4.error, OSError) as e:
        say(f"ERROR could not log in to Gmail as {address}: {e}")
        say("      Use an app password, not your normal password: Google Account > Security > App passwords.")
        return EXIT_ERROR
    try:
        raws = box.find(a.days)
    finally:
        box.close()
    say(f"found {len(raws)} email(s) from {DPS_FROM} in {box.mailbox} in the last {a.days} days")
    run_id = None
    try:
        if not a.check and not a.dry_run and raws:
            import ops_log
            run_id = ops_log.start(a.connection, "fetch_removal_emails", source=address)
        code, counts = process(a.connection, raws, a.dry_run, a.check, folder, say)
        if run_id:
            import ops_log
            summary = (f"{counts['found']} DPS emails, {counts['new']} new: {counts['applied']} applied, "
                       f"{counts['partial']} partial, {counts['rejected']} rejected, {counts['refused']} refused")
            ops_log.finish(a.connection, run_id, "ok" if code == EXIT_OK else "warning", summary, counts)
        if counts["new"] == 0:
            say("nothing new")
        return code
    except ar.DbError as e:
        say(str(e))
        say("Nothing was recorded as handled, so the next run will try again.")
        if run_id:
            import ops_log
            try:
                ops_log.finish(a.connection, run_id, "error", str(e)[:300])
            except ar.DbError:
                pass
        return EXIT_ERROR


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("connection", nargs="?", default="")
    ap.add_argument("--check", action="store_true", help="log in and list DPS emails; change nothing")
    ap.add_argument("--dry-run", action="store_true", help="preview each new email; change nothing")
    ap.add_argument("--days", type=int, default=30, help="look this many days back (default 30)")
    ap.add_argument("--mailbox", default=None, help='IMAP mailbox (default "[Gmail]/All Mail", then INBOX)')
    ap.add_argument("--loop", type=float, metavar="HOURS", help="keep running, checking every HOURS")
    a = ap.parse_args(argv)
    load_dotenv()
    sys.stdout.reconfigure(line_buffering=True)  # keep our lines in order with child scripts' output
    while True:
        code = run_once(a)
        if not a.loop:
            return code
        print(f"next check in {a.loop:g} h")
        time.sleep(a.loop * 3600)


if __name__ == "__main__":
    sys.exit(main())
