# Regular refresh (R2)

DPS updates the export twice a week. Keeping our copy current is three scripts:

| Script | What it does |
| --- | --- |
| `download_registry.py` | Logs in to the DPS website with your account and downloads the newest export into `data/`, if we don't have it yet |
| `refresh.py` | Loads the newest zip in `data/` and records what changed (details below) |
| `fetch_removal_emails.py` | Checks Gmail for DPS removal emails and applies new ones (`docs/database/REMOVALS.md`) |

`run_daily.sh` runs all three in that order. Schedule it once a day (see below) and the data stays current on its own.

## Downloading the export

The export is behind a login on the DPS website. `download_registry.py` logs in with your DPS account, the same way you do in the browser, and downloads the "Current Data" zip (about 40 MB).

Put your login in `.env` in the repo root. It's gitignored, so it's never committed. Copy the lines from `api/.env.example`:

```
SOR_USERNAME=you@example.org
SOR_PASSWORD='your-dps-password'
```

Use single quotes around the password if it has `$` or spaces in it. DPS sometimes asks for your contact details (name, organization, phone, address) before a download. If it does, the script fills them in from the `SOR_CONTACT_*` lines in `.env`. If any are missing, it stops and tells you which ones.

```
python3 download_registry.py --check     # log in and show the newest export; download nothing
python3 download_registry.py             # download it into data/ if it's new
python3 download_registry.py --refresh postgresql://localhost/sor    # download, then load it right away
```

If `data/` already has that export, it doesn't download it again. The file is saved under a temporary name first and only renamed once it's complete and checked to be a real zip, so `refresh.py` never picks up half a file.

Downloading by hand still works too: save the zip from https://sor.dps.texas.gov into `data/`.

DPS records who downloads the export, and the terms you accepted when you made the account apply. Keep the account details to the people who need them.

## What refresh.py does

1. loads the newest zip in `data/` into `sor`
2. builds `cleaned`
3. re-applies removal emails, so removed people stay removed
4. compares every person with the previous export and records who was added, changed or dropped
5. saves the addresses and registration events in this export, so older ones are kept after DPS replaces them
6. optionally (`--photo-check`), checks DPS photo links

If that zip was already loaded (same file contents), it does nothing, so it's safe to run as often as you like. Every run is logged in `ops.run`, and the admin page warns if no refresh has worked in 16 days.

Without Docker, give it your database address:

```
python3 refresh.py postgresql://localhost/sor                    # newest zip in data/
python3 refresh.py postgresql://localhost/sor --zip data/20261202_DATA-CURRENT.zip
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

## Run it every day

`run_daily.sh` runs download → refresh → removal emails. Each step runs even if an earlier one failed, so a problem on the DPS website never stops removals. It doesn't run the photo-link check: the first full check is about 100,000 requests to DPS, so run `check_photo_links.py` yourself with `--limit` (`docs/database/PHOTOS.md`).

Pick one way to schedule it:

**Docker:** `docker compose --profile scheduler up -d` starts a container that runs `run_daily.sh` once a day. See its output with `docker compose logs -f scheduler`.

**macOS (launchd):** save this as `~/Library/LaunchAgents/org.griffin365.daily.plist` (change `/Users/you/SOR-DreamTeam` to where your copy is), then run `launchctl load ~/Library/LaunchAgents/org.griffin365.daily.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>org.griffin365.daily</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/opt/postgresql@18/bin:/usr/bin:/bin</string>
  </dict>
  <key>ProgramArguments</key><array>
    <string>/Users/you/SOR-DreamTeam/run_daily.sh</string><string>postgresql://localhost/sor</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>6</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/tmp/griffin365-daily.log</string>
  <key>StandardErrorPath</key><string>/tmp/griffin365-daily.log</string>
</dict></plist>
```

The `PATH` line is there because the scripts call `psql`, and launchd doesn't read your `~/.zshrc`. Your Mac has to be awake at 6:00. If it's asleep, launchd runs the job when it wakes up.

**Linux (cron):** run `crontab -e` and add:

```
0 6 * * * /srv/SOR-DreamTeam/run_daily.sh postgresql://localhost/sor >> /srv/SOR-DreamTeam/daily.log 2>&1
```

## When it fails

- `download_registry.py` exits with code 1 (login, network or a bad file) or 2 (DPS wants contact details that aren't in `.env`). Nothing is saved to `data/` unless the whole file downloaded.
- `refresh.py` exits with code 1, `ops.run` records which step failed, and the admin page shows it. The new data is built on the side and only swapped in at the end, so a failed run leaves the previous data in place. A zip that failed isn't marked as loaded, so it will be tried again.
- `fetch_removal_emails.py`: see `docs/database/REMOVALS.md`.
