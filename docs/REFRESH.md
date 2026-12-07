# Regular refresh (R2)

DPS updates the export twice a week. `refresh.py` does everything after you download it:

1. loads the zip into `sor`
2. builds `cleaned`
3. re-applies removal emails, so removed people stay removed
4. compares every person with the previous export and records who was added, changed or dropped
5. saves the addresses and registration events in this export, so older ones are kept after DPS replaces them
6. optionally (`--photo-check`), checks DPS photo links

Every run is logged in `ops.run`, and the admin page warns if no refresh has worked in 16 days.

## Why you still download the zip yourself

The export is behind a login on the DPS website, and you agree to DPS's terms when you use it. So we don't store the DPS password or automate the login. Someone with a DPS account downloads the zip and saves it in `data/`. `refresh.py` picks up the newest `*.zip` there. If that zip was already loaded (same file contents), it does nothing, so it's safe to run as often as you like.

## Run it

Without Docker, give it your database address:

```
python3 refresh.py postgresql://localhost/sor                    # newest zip in data/
python3 refresh.py postgresql://localhost/sor --zip data/20261021_DATA-CURRENT.zip
python3 refresh.py postgresql://localhost/sor --photo-check      # also check photo links (R12)
python3 refresh.py postgresql://localhost/sor --force            # load again even if this zip was loaded before
```

With Docker, leave the address out: `docker compose run --rm pipeline python3 refresh.py --watch /data`.

The first run only saves a starting point. From the second run on, it prints what changed:

```
--> diff against the previous export
    108301 people: 37 added, 412 changed (9 new photos), 16 dropped
Done: 20261021_DATA-CURRENT.zip: 108301 people, 37 added, 412 changed, 16 dropped
```

(The numbers above are an example of the format, not real results.)

The people who changed are in `ops.change`, one row per person (`added`, `changed` or `dropped`, and whether their photo changed):

```sql
SELECT c.change, c.dps_nbr, c.photo_changed FROM ops.change c
WHERE c.run_id = (SELECT max(run_id) FROM ops.change) ORDER BY 1, 2;
```

**How "only what changed" works:** `sor` and `cleaned` are fully rebuilt from each export and swapped in at the end, so there are no duplicates and nobody sees half-loaded data. The comparison in step 4 is what tells you who actually changed. Address and event history only adds rows it hasn't seen before.

## Run it on a schedule

Pick one.

**Docker:** `docker compose --profile scheduler up -d` starts a container that runs
`refresh.py --watch /data --photo-check` once a day (`--loop 24`).

**macOS (launchd):** save this as `~/Library/LaunchAgents/org.griffin365.refresh.plist` (change the paths to yours),
then run `launchctl load ~/Library/LaunchAgents/org.griffin365.refresh.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>org.griffin365.refresh</string>
  <key>WorkingDirectory</key><string>/Users/you/SOR-DreamTeam</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/opt/postgresql@18/bin:/usr/bin:/bin</string>
  </dict>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string><string>refresh.py</string>
    <string>postgresql://localhost/sor</string><string>--photo-check</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/tmp/griffin365-refresh.log</string>
  <key>StandardErrorPath</key><string>/tmp/griffin365-refresh.log</string>
</dict></plist>
```

The `PATH` line is there because the scripts call `psql`, and launchd doesn't read your `~/.zshrc`.

**Linux (cron):** run `crontab -e` and add:

```
0 6 * * * cd /srv/SOR-DreamTeam && python3 refresh.py postgresql://localhost/sor --photo-check >> refresh.log 2>&1
```

## When it fails

`refresh.py` exits with code 1, `ops.run` records which step failed, and the admin page shows it. The new data is built on the side and only swapped in at the end, so a failed run leaves the previous data in place. Fix the problem and run it again. A zip that failed isn't marked as loaded, so it will be tried again.
