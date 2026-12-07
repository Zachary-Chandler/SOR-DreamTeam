"""Apply a DPS removal notice (Texas CCP Ch. 62.251) to the local registry database.

Usage:
    python3 apply_removals.py NOTICE_FILE [connection] [--dry-run] [--max N]
    python3 apply_removals.py -           [connection] [--dry-run] [--max N]   # notice on stdin
    python3 apply_removals.py --status    [connection]                         # database health check only
    python3 apply_removals.py --reapply   [connection]                         # re-apply the whole ledger

`NOTICE_FILE` is the DPS email: a Gmail "Download message" .eml file, or just the body as
plain text or HTML. `connection` is anything psql accepts as a database argument (see
load_registry_pg.py); leave it out to use the PG* environment variables (the Docker
`pipeline` container sets them).

What one run does, in order
1. Database status. Checks the database is reachable and schemas `sor` and `cleaned` exist.
   Stops (exit 1) if not: there is nothing to remove people from yet.
2. Parse. Reads lines of the form `LAST,FIRST   YYYY-MM-DD   DPS_NUMBER` after `Record(s):`.
   The DPS number (zero-padded to 8 digits) is the only key used; name and date of birth
   are used for a sanity warning and are never stored.
3. Check who is in the database. Reports how many people from the notice are in `sor` and
   `cleaned`, and warns when the surname in the email differs from the database.
4. Remove. In one transaction, records the DPS numbers in a durable ledger
   (`removals.removed_individual`) and deletes every row for those people from `cleaned` and
   `sor` (every table with a dps_nbr, ind_idn or per_idn column). The ledger lives outside
   `sor` and `cleaned` because both are rebuilt on every refresh; without it a removed person
   would come back the next time the loader runs.
5. Confirm. Re-checks both schemas and the ledger. Anyone from the notice still present, or
   missing from the ledger, is listed by DPS number as "missed" and the exit code is 3.

Options
- `--dry-run` runs steps 1-4 and rolls back, printing what would be deleted.
- `--reapply` re-applies the whole ledger without a new notice. transform_to_cleaned.py calls
  the same code on `cleaned_new` before swapping it in; run `--reapply` after
  load_registry_pg.py to cover `sor`.
- `--max N` refuses a notice listing more than N people (default 1000), as a guard against a
  parsing mistake.

Exit codes: 0 done, 1 error (database not ready, psql problem, unreadable file),
2 refused (no records, over --max), 3 applied but some people were missed.
"""
import argparse
import email
import email.policy
import hashlib
import html
import re
import subprocess
import sys

RECORD_RE = re.compile(r"^\s*(?P<name>\S.*?)\s+(?P<dob>\d{4}-\d{2}-\d{2})\s+(?P<dps>\d{5,9})\s*$")
DEFAULT_MAX = 1000
EXIT_OK, EXIT_ERROR, EXIT_REFUSED, EXIT_PARTIAL = 0, 1, 2, 3


class Refusal(Exception):
    """The script chose not to proceed (exit 2)."""

    def __init__(self, message, **result):
        super().__init__(message)
        self.result = result


class DbError(SystemExit):
    """psql failed. A SystemExit so callers that don't catch it (transform_to_cleaned.py) still stop with the message."""

# Column/table names differ in case between the raw `sor` export and `cleaned`.
SCHEMA_CONFIG = {
    "sor": dict(indv='"INDV"', person='"PERSON"', ind='"IND_IDN"', per='"PER_IDN"', dps='"DPS_NBR"'),
    "cleaned": dict(indv="individual", person="person", ind="ind_idn", per="per_idn", dps="dps_nbr"),
}
# Staging schema built by transform_to_cleaned.py has the same layout as `cleaned`.
SCHEMA_CONFIG["cleaned_new"] = SCHEMA_CONFIG["cleaned"]

LEDGER_DDL = """
CREATE SCHEMA IF NOT EXISTS removals;
CREATE TABLE IF NOT EXISTS removals.removed_individual (
  dps_nbr text PRIMARY KEY,
  notice_hash text,
  added_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS removals.notice (
  notice_hash text PRIMARY KEY,
  record_count integer NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now()
);
"""

# Placeholders: @SCH@ schema, @INDV@/@PERSON@ table names, @IND@/@PER@/@DPS@ quoted column names.
DELETE_SQL = """
CREATE TEMP TABLE _rm_ind_@SCH@ ON COMMIT DROP AS
  SELECT @IND@::text AS k FROM @SCH@.@INDV@
  WHERE lpad(btrim(@DPS@::text), 8, '0') IN (SELECT dps_nbr FROM removals.removed_individual);
CREATE TEMP TABLE _rm_per_@SCH@ ON COMMIT DROP AS
  SELECT @PER@::text AS k FROM @SCH@.@PERSON@ WHERE @IND@::text IN (SELECT k FROM _rm_ind_@SCH@);
DO $$
DECLARE
  sch text := '@SCH@';
  t record; c record; conds text[]; n bigint;
BEGIN
  FOR t IN
    SELECT table_name FROM information_schema.tables
    WHERE table_schema = sch AND table_type = 'BASE TABLE' AND table_name NOT LIKE '\\_%'
    ORDER BY CASE WHEN lower(table_name) IN ('individual', 'indv') THEN 2
                  WHEN lower(table_name) = 'person' THEN 1 ELSE 0 END, table_name
  LOOP
    conds := ARRAY[]::text[];
    FOR c IN
      SELECT column_name FROM information_schema.columns
      WHERE table_schema = sch AND table_name = t.table_name
        AND lower(column_name) IN ('dps_nbr', 'ind_idn', 'per_idn')
    LOOP
      conds := conds || CASE lower(c.column_name)
        WHEN 'dps_nbr' THEN format('lpad(btrim(%I::text), 8, ''0'') IN (SELECT dps_nbr FROM removals.removed_individual)', c.column_name)
        WHEN 'ind_idn' THEN format('%I::text IN (SELECT k FROM _rm_ind_@SCH@)', c.column_name)
        ELSE format('%I::text IN (SELECT k FROM _rm_per_@SCH@)', c.column_name)
      END;
    END LOOP;
    CONTINUE WHEN cardinality(conds) = 0;
    EXECUTE format('DELETE FROM %I.%I WHERE %s', sch, t.table_name, array_to_string(conds, ' OR '));
    GET DIAGNOSTICS n = ROW_COUNT;
    INSERT INTO _rm_log VALUES (sch, t.table_name, n);
  END LOOP;
END $$;
"""


def psql_cmd(conn, *args):
    cmd = ["psql", "-X", "-q", "-A", "-t", "-F", "|", "-v", "ON_ERROR_STOP=1"] + list(args)
    if conn:
        cmd.append(conn)
    return cmd


def run_sql(conn, sql, label="psql"):
    try:
        r = subprocess.run(psql_cmd(conn, "-f", "-"), input=sql, capture_output=True, text=True)
    except FileNotFoundError:
        raise DbError(f"{label} failed:\npsql not found on PATH; install PostgreSQL client tools (see SETUP.md)")
    if r.returncode != 0:
        raise DbError(f"{label} failed:\n{r.stderr.strip()}\nSQL was:\n{sql[:800]}")
    return r.stdout


def is_eml(data):
    head = data[:20000]
    return bool(re.match(rb"[A-Za-z-]+:", data) and re.search(rb"^(From|Subject|Content-Type):", head, re.M | re.I))


def read_notice(data):
    """Return the notice text from raw bytes: a Gmail .eml download, or plain text/HTML as-is."""
    if not is_eml(data):
        return data.decode("utf-8", errors="replace")
    msg = email.message_from_bytes(data, policy=email.policy.default)
    parts = [p for p in msg.walk() if p.get_content_type() in ("text/plain", "text/html")
             and p.get_content_disposition() != "attachment"]
    parts.sort(key=lambda p: p.get_content_type() != "text/plain")  # prefer plain text
    for p in parts:
        body = p.get_content()
        if parse_notice(body):
            return body
    return parts[0].get_content() if parts else ""


def parse_notice(text):
    """Return [(name, dob, dps_nbr)] with dps_nbr zero-padded to 8 digits, de-duplicated."""
    if re.search(r"<(br|p|div|table|tr)\b", text, re.I):
        text = html.unescape(re.sub(r"<[^>]+>", "\n", re.sub(r"<br\s*/?>", "\n", text, flags=re.I)))
    marker = re.search(r"Record\(s\):", text)
    if marker:
        text = text[marker.end():]
    seen, records = set(), []
    for line in text.splitlines():
        m = RECORD_RE.match(line)
        if not m:
            continue
        dps = m["dps"].zfill(8)
        if dps not in seen:
            seen.add(dps)
            records.append((m["name"].strip(), m["dob"], dps))
    return records


def notice_hash(records):
    return hashlib.sha256(",".join(sorted(r[2] for r in records)).encode()).hexdigest()


def existing_schemas(conn, wanted):
    out = run_sql(conn, "SELECT nspname FROM pg_namespace WHERE nspname IN (%s);"
                  % ",".join(f"'{s}'" for s in wanted))
    return [s for s in wanted if s in out.split()]


def ledger_exists(conn):
    return run_sql(conn, "SELECT to_regclass('removals.removed_individual') IS NOT NULL;").strip() == "t"


# Per-person tables outside the rebuilt schemas, keyed on the 8-digit dps_nbr: photo-link results,
# data users entered, address/event history and the refresh fingerprint. Cleared too. The
# facematch.* tables only exist if the face-detection branch was run on this database; tables
# that don't exist are skipped.
SIDE_TABLES = ["photo_check.result", "facematch.face", "facematch.candidate", "user_data.entry",
               "history.address", "history.event", "ops.person_hash"]
SIDE_SQL = """
DO $$
DECLARE t text; n bigint;
BEGIN
  FOREACH t IN ARRAY ARRAY[@TABLES@] LOOP
    CONTINUE WHEN to_regclass(t) IS NULL;
    EXECUTE format('DELETE FROM %s WHERE dps_nbr IN (SELECT dps_nbr FROM removals.removed_individual)', t);
    GET DIAGNOSTICS n = ROW_COUNT;
    INSERT INTO _rm_log VALUES (split_part(t, '.', 1), split_part(t, '.', 2), n);
  END LOOP;
END $$;
""".replace("@TABLES@", ", ".join(f"'{t}'" for t in SIDE_TABLES))


def build_apply_sql(schemas, dry_run, side_tables=False):
    parts = ["BEGIN;", "CREATE TEMP TABLE _rm_log (schema_name text, table_name text, rows_deleted bigint) ON COMMIT DROP;"]
    if side_tables:
        parts.append(SIDE_SQL)
    for sch in schemas:
        sql = DELETE_SQL
        for token, value in dict(SCHEMA_CONFIG[sch], SCH=sch).items():
            sql = sql.replace(f"@{token.upper()}@", value)
        parts.append(sql)
    parts.append("SELECT schema_name, table_name, rows_deleted FROM _rm_log "
                 "WHERE rows_deleted > 0 ORDER BY schema_name, table_name;")
    parts.append("ROLLBACK;" if dry_run else "COMMIT;")
    return "\n".join(parts)


def apply_ledger(conn, schemas, dry_run=False, extra_sql=""):
    """Delete everyone in the ledger from `schemas`. Returns [(schema, table, rows)]."""
    schemas = existing_schemas(conn, schemas)
    if not schemas:
        return []
    # Not for the transform's cleaned_new staging call: the live side tables are cleared with `cleaned`.
    sql = build_apply_sql(schemas, dry_run, side_tables="cleaned" in schemas)
    if extra_sql:  # runs inside the same transaction, before the deletes
        sql = sql.replace("BEGIN;", "BEGIN;\n" + extra_sql, 1)
    out = run_sql(conn, sql, "applying removals")
    return [(a, b, int(c)) for a, b, c in (line.split("|") for line in out.splitlines() if "|" in line)]


def reapply(conn, schemas):
    """Re-apply the stored ledger to `schemas` (used by transform_to_cleaned.py on cleaned_new)."""
    if not ledger_exists(conn):
        return []
    return apply_ledger(conn, schemas)


def cleaned_matches(conn, records):
    """Return ({dps: [surnames in cleaned]}, [(dps, notice_surname, db_surnames)]) for notice entries present in `cleaned`."""
    if run_sql(conn, "SELECT to_regclass('cleaned.individual') IS NOT NULL;").strip() != "t":
        return None, []
    in_list = ",".join(f"'{r[2]}'" for r in records)
    out = run_sql(conn, f"""
        SELECT lpad(btrim(i.dps_nbr), 8, '0'), coalesce(string_agg(DISTINCT upper(n.lna_txt), ';'), '')
        FROM cleaned.individual i
        LEFT JOIN cleaned.person p ON p.ind_idn = i.ind_idn
        LEFT JOIN cleaned.name n ON n.per_idn = p.per_idn
        WHERE lpad(btrim(i.dps_nbr), 8, '0') IN ({in_list})
        GROUP BY 1;""")
    found = {}
    for line in out.splitlines():
        dps, _, surnames = line.partition("|")
        found[dps] = surnames.split(";")
    mismatches = []
    for name, _dob, dps in records:
        if dps in found:
            surname = name.split(",")[0].strip().upper()
            if not any(surname.startswith(s) or s.startswith(surname) for s in found[dps] if s):
                mismatches.append((dps, surname, found[dps]))
    return found, mismatches


def present_dps(conn, dps_list):
    """{schema: set of notice DPS numbers still in that schema's individual table}, for sor and cleaned."""
    assert all(d.isdigit() for d in dps_list)  # interpolated below
    in_list = ",".join(f"'{d}'" for d in dps_list)
    out = {}
    for sch in existing_schemas(conn, ["sor", "cleaned"]):
        cfg = SCHEMA_CONFIG[sch]
        col = f"lpad(btrim({cfg['dps']}::text), 8, '0')"
        out[sch] = set(run_sql(conn, f"SELECT DISTINCT {col} FROM {sch}.{cfg['indv']} WHERE {col} IN ({in_list});").split())
    return out


def ledger_missing(conn, dps_list):
    """DPS numbers from the notice that are not in the ledger (empty set if all are recorded)."""
    assert all(d.isdigit() for d in dps_list)
    in_list = ",".join(f"'{d}'" for d in dps_list)
    have = set(run_sql(conn, f"SELECT dps_nbr FROM removals.removed_individual WHERE dps_nbr IN ({in_list});").split())
    return set(dps_list) - have


def individual_counts(conn):
    """{'sor_individuals': n, 'cleaned_individuals': n} for whichever of the two schemas exist."""
    out = {}
    for sch in existing_schemas(conn, ["sor", "cleaned"]):
        out[f"{sch}_individuals"] = int(run_sql(conn, f"SELECT count(*) FROM {sch}.{SCHEMA_CONFIG[sch]['indv']};").strip())
    return out


def notice_already_applied(conn, h):
    return ledger_exists(conn) and run_sql(
        conn, f"SELECT EXISTS (SELECT 1 FROM removals.notice WHERE notice_hash = '{h}');").strip() == "t"


def check_db_ready(conn, say=print):
    """Step 1: stop early unless the database is reachable and has `sor` and `cleaned`."""
    st = db_status(conn)
    if st["outcome"] != "ok":
        raise DbError(f"database not ready: {st['message']}")
    counts = ", ".join(f"{k.split('_')[0]} {v}" for k, v in st["counts"].items())
    say(f"[1/5] database ok ({counts} individuals"
        + (f"; ledger has {st['ledger']['people']} people" if st["ledger"] else "; no ledger yet") + ")")
    for w in st["warnings"]:
        if "no removals ledger" not in w:
            say(f"      WARNING {w}")
    return st


def process_notice(raw, conn, dry_run=False, max_n=DEFAULT_MAX, say=print):
    """Run the five steps for one notice. Returns a result dict; raises Refusal or DbError if it stops."""
    check_db_ready(conn, say)

    records = parse_notice(read_notice(raw))
    if not records:
        raise Refusal("no records found in the notice; nothing done. Is this the DPS removal email?")
    h = notice_hash(records)
    if len(records) > max_n:
        raise Refusal(f"notice lists {len(records)} people, above --max {max_n}; refusing. "
                      f"Check the parse, then re-run with a higher --max.")
    dps_list = [r[2] for r in records]
    say(f"[2/5] parsed {len(records)} people from the notice")

    found, mismatches = cleaned_matches(conn, records)
    already_applied = notice_already_applied(conn, h)
    before = present_dps(conn, dps_list)
    present_before = set().union(*before.values()) if before else set()
    say(f"[3/5] {len(present_before)} of {len(records)} are in the database "
        f"(sor {len(before.get('sor', ()))}, cleaned {len(before.get('cleaned', ()))})"
        + ("; the rest are already gone from the export" if len(present_before) < len(records) else ""))
    if already_applied:
        say("      this notice was applied before; re-running is safe")
    for dps, surname, db_names in mismatches:
        say(f"      WARNING dps {dps}: notice says {surname!r}, database has {db_names} "
            f"(still removed; DPS number is the key)")

    values = ",".join(f"('{d}','{h}')" for d in dps_list)  # dps is digits only (regex)
    ledger_sql = (LEDGER_DDL + f"INSERT INTO removals.removed_individual (dps_nbr, notice_hash) VALUES {values} "
                  f"ON CONFLICT DO NOTHING;\n"
                  f"INSERT INTO removals.notice (notice_hash, record_count) VALUES ('{h}', {len(records)}) "
                  f"ON CONFLICT DO NOTHING;\n")
    # Ledger DDL must exist before the temp tables reference it, so it goes inside the same transaction.
    rows = apply_ledger(conn, ["sor", "cleaned"], dry_run, extra_sql=ledger_sql)
    total = sum(n for _s, _t, n in rows)
    verb = "would delete" if dry_run else "deleted"
    say(f"[4/5] {verb} {total} rows" + (":" if rows else ""))
    for sch, tbl, n in rows:
        say(f"      {n:>6}  {sch}.{tbl}")

    result = {"dry_run": dry_run, "notice_hash": h, "records_in_notice": len(records),
              "already_applied": already_applied, "present_before": len(present_before),
              "total_rows_deleted": total, "missed": [], "ledger_missing": []}
    if dry_run:
        result["outcome"] = "ok"
        say(f"[5/5] dry run: rolled back, nothing changed. Run again without --dry-run to remove them.")
        return result

    after = present_dps(conn, dps_list)
    missed = sorted(set().union(*after.values())) if after else []
    lm = sorted(ledger_missing(conn, dps_list))
    result["missed"], result["ledger_missing"] = missed, lm
    if missed or lm:
        result["outcome"] = "partial"
        say(f"[5/5] PARTIAL: {len(missed)} still in the database, {len(lm)} missing from the ledger.")
        if missed:
            say(f"      still present: {', '.join(missed)}")
        if lm:
            say(f"      not in ledger: {', '.join(lm)}")
        say("      Re-run the same command, or `--reapply`, and check the error above.")
    else:
        result["outcome"] = "ok"
        say(f"[5/5] confirmed: none of the {len(records)} people are left in sor or cleaned, "
            f"and all {len(records)} are in the ledger. Done.")
    return result


def reapply_all(conn, dry_run=False, say=print):
    if not ledger_exists(conn):
        say("no ledger found (removals.removed_individual); nothing to reapply. "
            "Normal until the first notice is applied.")
        return {"outcome": "ok", "dry_run": dry_run, "deleted": [], "total_rows_deleted": 0}
    rows = apply_ledger(conn, ["sor", "cleaned"], dry_run)
    for sch, tbl, n in rows:
        say(f"deleted {n:>5} from {sch}.{tbl}")
    say("Done." if rows else "Done. Nothing to remove; everyone in the ledger is already gone.")
    return {"outcome": "ok", "dry_run": dry_run,
            "deleted": [{"schema": s, "table": t, "rows": n} for s, t, n in rows],
            "total_rows_deleted": sum(n for _s, _t, n in rows)}


def db_status(conn):
    """Read-only health check. outcome: ok | blocked (nothing to remove from) | error (cannot reach the database)."""
    try:
        run_sql(conn, "SELECT 1;")
    except DbError as e:
        return {"outcome": "error", "db_reachable": False, "message": str(e)[:500]}
    staging = ["sor_new", "cleaned_new", "cleaned_old"]
    present = set(existing_schemas(conn, ["sor", "cleaned", "removals"] + staging))
    st = {"db_reachable": True, "schemas": {s: (s in present) for s in ("sor", "cleaned", "removals")},
          "staging_schemas": [s for s in staging if s in present], "warnings": [],
          "counts": individual_counts(conn)}
    st["sor_loaded"] = None
    if "sor" in present and run_sql(conn, "SELECT to_regclass('sor._load_info') IS NOT NULL;").strip() == "t":
        row = run_sql(conn, "SELECT source_zip, loaded_at FROM sor._load_info ORDER BY loaded_at DESC LIMIT 1;").strip()
        if row:
            zipname, _, loaded = row.partition("|")
            st["sor_loaded"] = {"source_zip": zipname, "loaded_at": loaded}
    st["ledger"] = None
    if ledger_exists(conn):
        people, notices, last = (run_sql(conn, "SELECT (SELECT count(*) FROM removals.removed_individual), "
                                               "(SELECT count(*) FROM removals.notice), "
                                               "coalesce((SELECT max(applied_at)::text FROM removals.notice), '');")
                                 .strip().split("|"))
        st["ledger"] = {"people": int(people), "notices": int(notices), "last_notice_applied_at": last or None}
    st["photo_check"] = None
    if run_sql(conn, "SELECT to_regclass('photo_check.run') IS NOT NULL;").strip() == "t":
        row = run_sql(conn, "SELECT coalesce((SELECT started_at::timestamp(0)::text || ' (' || outcome || ')' "
                            "FROM photo_check.run ORDER BY run_id DESC LIMIT 1), ''), "
                            "(SELECT count(*) FROM photo_check.result WHERE status <> 'ok');").strip()
        last, _, flagged = row.partition("|")
        st["photo_check"] = {"last_run": last or None, "flagged": int(flagged or 0)}
        if st["photo_check"]["flagged"]:
            st["warnings"].append(f"{flagged} record(s) have a photo link that does not resolve; "
                                  f"see python3 check_photo_links.py --report")
    if st["staging_schemas"]:
        st["warnings"].append(f"staging schema(s) {', '.join(st['staging_schemas'])} exist: a refresh is running, or a "
                              f"failed one left them behind. Removals still apply to sor/cleaned; after any refresh, "
                              f"run --reapply.")
    if "removals" not in present:
        st["warnings"].append("no removals ledger yet (normal until the first notice is applied)")
    missing = [s for s in ("sor", "cleaned") if s not in present]
    if missing:
        st["outcome"] = "blocked"
        st["message"] = f"schema(s) {', '.join(missing)} not found; load the registry first (see SETUP.md)"
    else:
        st["outcome"] = "ok"
        st["message"] = "database reachable; sor and cleaned present"
    return st


def format_status(st):
    if not st["db_reachable"]:
        return f"database: NOT reachable\n{st['message']}"
    lines = [f"database: reachable ({st['outcome']})"]
    lines += [f"schema {k}: {'yes' if v else 'no'}" for k, v in st["schemas"].items()]
    lines += [f"{k.replace('_', ' ')}: {v}" for k, v in st["counts"].items()]
    if st["sor_loaded"]:
        lines.append(f"last raw load: {st['sor_loaded']['source_zip']} at {st['sor_loaded']['loaded_at']}")
    if st["ledger"]:
        lg = st["ledger"]
        lines.append(f"ledger: {lg['people']} people from {lg['notices']} notices, last applied {lg['last_notice_applied_at']}")
    if st.get("photo_check"):
        pc = st["photo_check"]
        lines.append(f"photo links: last check {pc['last_run']}, {pc['flagged']} flagged")
    lines += [f"WARNING {w}" for w in st["warnings"]]
    lines.append(st["message"])
    return "\n".join(lines)


def log_notice(conn, result):
    """Record the notice in the run log (R10) and audit log (R11). Never fails the removal itself."""
    try:
        import ops_log  # imports this module; imported here to avoid a cycle
        run_id = ops_log.start(conn, "removal_notice", source=result["notice_hash"][:12])
        outcome = "ok" if result["outcome"] == "ok" else "warning"
        ops_log.finish(conn, run_id, outcome,
                       f"{result['records_in_notice']} people in notice, {result['present_before']} were present, "
                       f"{result['total_rows_deleted']} rows deleted", result)
        ops_log.audit(conn, "apply_removals.py", "removal_notice", target=result["notice_hash"][:12],
                      outcome=outcome, detail={k: result[k] for k in ("records_in_notice", "total_rows_deleted", "missed")})
    except DbError as e:
        print(f"WARNING removal done, but logging it to ops.run failed: {e}", file=sys.stderr)


def parse_args(argv):
    p = argparse.ArgumentParser(prog="apply_removals.py",
                                description="Apply a DPS removal notice to the local registry database.")
    p.add_argument("args", nargs="*", help="NOTICE_FILE (or -) [connection]; with --reapply/--status just [connection]")
    p.add_argument("--dry-run", action="store_true", help="show what would be removed, change nothing")
    p.add_argument("--reapply", action="store_true", help="re-apply the whole ledger (after a raw load)")
    p.add_argument("--status", action="store_true", help="database health check only")
    p.add_argument("--max", type=int, default=DEFAULT_MAX, dest="max_n",
                   help=f"refuse a notice with more than this many people (default {DEFAULT_MAX})")
    # intermixed: flags may go anywhere (notice.eml --dry-run CONN)
    return p.parse_intermixed_args(argv)


def main(argv=None):
    ns = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if ns.status:
            st = db_status(ns.args[0] if ns.args else None)
            print(format_status(st))
            return EXIT_OK if st["outcome"] == "ok" else EXIT_ERROR
        if ns.reapply:
            reapply_all(ns.args[0] if ns.args else None, ns.dry_run)
            return EXIT_OK
        if not ns.args:
            print(__doc__)
            return EXIT_ERROR
        notice = ns.args[0]
        conn = ns.args[1] if len(ns.args) > 1 else None
        with (sys.stdin.buffer if notice == "-" else open(notice, "rb")) as f:
            raw = f.read()
        result = process_notice(raw, conn, ns.dry_run, ns.max_n)
        if not ns.dry_run:
            log_notice(conn, result)
        return EXIT_PARTIAL if result["outcome"] == "partial" else EXIT_OK
    except Refusal as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED
    except FileNotFoundError as e:
        print(f"cannot read notice file: {e.filename}", file=sys.stderr)
        return EXIT_ERROR
    except DbError as e:
        print(e, file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
