#!/bin/sh
# The daily routine, in order. Used by the Docker scheduler, launchd and cron (docs/REFRESH.md).
#
#   ./run_daily.sh [connection]        e.g. ./run_daily.sh postgresql://localhost/sor
#
# 1. download_registry.py     download a new export from DPS into data/ (nothing if we have it)
# 2. refresh.py              load the newest zip in data/ (nothing if already loaded)
# 3. fetch_removal_emails.py  check Gmail for DPS removal emails and apply any new ones
#
# Each step runs even if an earlier one failed, so a DPS website problem never stops removals.
# The DPS photo-link check is NOT part of this: its first run is ~100,000 requests to DPS. Run
# check_photo_links.py yourself with --limit (docs/database/PHOTOS.md).
# Logins come from .env. Set PYTHON to use another Python (e.g. PYTHON=.venv/bin/python).
cd "$(dirname "$0")" || exit 1
PY="${PYTHON:-python3}"
status=0
step() {
  echo "== $(date '+%Y-%m-%d %H:%M:%S') $*"
  "$PY" "$@" || status=1
}
step download_registry.py
step refresh.py ${1:+"$1"}
step fetch_removal_emails.py ${1:+"$1"}
echo "== $(date '+%Y-%m-%d %H:%M:%S') done (exit $status)"
exit $status
