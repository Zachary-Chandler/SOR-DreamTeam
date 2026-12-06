# Biweekly refresh (R2)

DPS updates the export twice a week. `refresh.py` does everything after the download: load,
clean, re-apply removal notices, find what changed, keep address and event history, and
(optionally) check photo links and index new faces. Every run is logged in `ops.run`, and the admin
dashboard warns if no refresh has succeeded in 16 days.

## Why someone still drops the zip in

The export is behind a DPS website login, and the terms you accept govern how it is accessed. So we
don't store the DPS password or script the login. Someone with a DPS account downloads the zip and
saves it into `data/`. `refresh.py` picks up the newest `*.zip` there, and does nothing if it was already
loaded (same SHA-256). It's safe to run as often as you like.

## Run it

```
python3 refresh.py                         # newest zip in data/
python3 refresh.py --zip data/20261021_DATA-CURRENT.zip
python3 refresh.py --photo-check --embed   # also check photo links (R12) and embed new faces (F5)
```

Output of a refresh after the first:

```
--> diff against the previous export
    108301 people: 37 added, 412 changed (9 new photos), 16 dropped
Done: 20261021_DATA-CURRENT.zip: 108301 people, 37 added, 412 changed, 16 dropped
```

The people who changed are in `ops.change` (one row per person: `added`, `changed` or `dropped`,
and whether the photo changed):

```sql
SELECT c.change, c.dps_nbr, c.photo_changed FROM ops.change c
WHERE c.run_id = (SELECT max(run_id) FROM ops.change) ORDER BY 1, 2;
```

**"Only what changed":** `sor` and `cleaned` are rebuilt from the export and swapped in atomically
(no duplicates, no half-loaded state, no downtime). The per-person fingerprint diff then decides the
downstream work: only new or changed photos are re-checked and re-embedded, and only new addresses
and events are added to history.

## Schedule it

Pick one.

**Docker:** `docker compose --profile scheduler up -d` starts a container that runs
`refresh.py --watch /data --photo-check --embed` once a day (`--loop 24`).

**macOS (launchd):** save as `~/Library/LaunchAgents/org.griffin365.refresh.plist` (fix the paths),
then `launchctl load ~/Library/LaunchAgents/org.griffin365.refresh.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>org.griffin365.refresh</string>
  <key>WorkingDirectory</key><string>/Users/you/capstone-project</string>
  <key>ProgramArguments</key><array>
    <string>/Users/you/capstone-project/.venv/bin/python</string><string>refresh.py</string>
    <string>--photo-check</string><string>--embed</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/tmp/griffin365-refresh.log</string>
  <key>StandardErrorPath</key><string>/tmp/griffin365-refresh.log</string>
</dict></plist>
```

**Linux (cron):** `crontab -e`, then

```
0 6 * * * cd /srv/capstone-project && .venv/bin/python refresh.py --photo-check --embed >> refresh.log 2>&1
```

Use the `.venv` Python if you use `--embed`, which needs numpy and opencv.

## When it fails

`refresh.py` exits 1, `ops.run` records which step failed, and the admin dashboard shows it in red.
Because the new schemas are built aside and only swapped in at the end, a failed load or transform
leaves the previous data in place. Fix the problem and run it again; a failed zip isn't recorded as loaded.
