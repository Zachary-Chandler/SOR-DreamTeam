#!/usr/bin/env bash
# One-command demo on FAKE data. Only needs Docker Desktop. See demo/README.md.
#
#   ./demo/run_demo.sh          build everything and load the fake data (dashboard on :8001)
#   ./demo/run_demo.sh remove   apply the fake removal notice (removes 3 fake people)
#   ./demo/run_demo.sh dryrun   full acceptance test: every step checked, PASS/FAIL table
#   ./demo/run_demo.sh status   database health check
#   ./demo/run_demo.sh test     run the unit tests
#   ./demo/run_demo.sh down     stop the demo and delete its database
#
# Runs as its own Compose project ("sor-demo") on its own ports, so it never touches a
# real registry database you've loaded with `docker compose up`.
set -euo pipefail
cd "$(dirname "$0")/.."

export COMPOSE_PROJECT_NAME=sor-demo
export DB_PORT="${DEMO_DB_PORT:-5434}"
export API_PORT="${DEMO_API_PORT:-8001}"
dc() { docker compose "$@"; }
run() { dc run --rm pipeline "$@"; }

case "${1:-up}" in
  up)
    echo "==> Starting Postgres and the API (project sor-demo)"
    dc up -d --build db api
    echo "==> Generating fake registry data into data/demo/"
    run python3 demo/make_demo_data.py /data/demo
    echo "==> 1/3 Raw load (load_registry_pg.py)"
    run python3 load_registry_pg.py /data/demo/DEMO-FAKE_DATA.zip
    echo "==> 2/3 Cleaning transform (transform_to_cleaned.py)"
    run python3 transform_to_cleaned.py
    echo "==> 3/3 Re-apply removal ledger (apply_removals.py --reapply)"
    run python3 apply_removals.py --reapply
    cat <<EOF

Demo is running on fake data.
  Dashboard:  http://localhost:${API_PORT}        (try searching: SAMPLE, EXAMPLE, STUBBS)
  API docs:   http://localhost:${API_PORT}/docs
  SQL shell:  docker compose -p sor-demo exec db psql -U postgres sor

Next: ./demo/run_demo.sh remove   (apply a fake DPS removal notice)
      ./demo/run_demo.sh down     (stop and delete the demo database)
EOF
    ;;
  remove)
    echo "==> Preview (dry run, changes nothing)"
    run python3 apply_removals.py /data/demo/demo_removal_notice.txt --dry-run
    echo
    echo "==> Applying the fake removal notice"
    run python3 apply_removals.py /data/demo/demo_removal_notice.txt
    echo
    echo "Search the dashboard for the names above: they're gone. Re-run '$0' (up) to"
    echo "see they stay gone after a full refresh, because the removal ledger is re-applied."
    ;;
  dryrun)
    echo "==> Starting Postgres (project sor-demo)"
    dc up -d --build db
    echo "==> Face models (about 40 MB from GitHub, once; skipped if already in models/)"
    dc run --rm pipeline python3 models/download_models.py || echo "    no models: the face steps will be skipped"
    echo "==> Starting the API"
    dc up -d --build api
    echo "==> Dry run: every pipeline step, checked (see demo/DRY_RUN.md)"
    dc run --rm -e API_KEY="${API_KEY:-}" pipeline \
      python3 demo/dry_run.py --api http://api:8000 --data-dir /data/demo
    echo
    echo "Dashboard (fake data still loaded): http://localhost:${API_PORT}"
    ;;
  status) run python3 apply_removals.py --status ;;
  test)   run python3 -m unittest discover tests ;;
  down)   dc --profile tools down -v ;;
  *)      sed -n '2,11p' "$0"; exit 1 ;;
esac
