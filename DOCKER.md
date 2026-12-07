# Running with Docker

This is the same pipeline as `SETUP.md`, but you don't install Postgres, `psql` or Python yourself. You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/), and it has to be running.

Just want to try it on fake data? Run `./demo/run_demo.sh` instead (see `demo/README.md`).

## What runs

| Service | What it is | How to start it |
| --- | --- | --- |
| `db` | PostgreSQL 18 with a database called `sor`. Your data is kept in a Docker volume called `pgdata`, so it survives restarts. | `docker compose up -d` |
| `api` | The API and dashboard (`api/`) on http://localhost:8000 | `docker compose up -d` |
| `pipeline` | A container with `psql` and Python, for running the scripts | `docker compose run --rm pipeline ...` (one command at a time) |
| `scheduler` | Optional. Runs `run_daily.sh` once a day: downloads a new export from DPS, loads it, and applies new DPS removal emails from Gmail (`docs/REFRESH.md`). Needs the logins in `.env`. | `docker compose --profile scheduler up -d` |
| `proxy` | Optional. Caddy, for HTTPS on https://localhost:8443 (`docs/SECURITY.md`) | `docker compose --profile https up -d` |

The repo's `data/` folder is shared with the containers as `/data`. It's gitignored, so files you put there are never committed.

## First time

1. Download the export from https://sor.dps.texas.gov and put the zip in `data/`. Don't unzip it.
   Or put your DPS login in `.env` (see `docs/REFRESH.md`) and run `docker compose run --rm pipeline python3 download_registry.py` to download it.
2. Start the database and the API:
   ```
   docker compose up -d
   ```
3. Load, clean and re-apply removals in one go:
   ```
   docker compose run --rm pipeline python3 refresh.py --watch /data
   ```
   Or run the steps one at a time:
   ```
   docker compose run --rm pipeline python3 load_registry_pg.py /data/20261007_DATA-CURRENT.zip
   docker compose run --rm pipeline python3 transform_to_cleaned.py
   docker compose run --rm pipeline python3 apply_removals.py --reapply
   docker compose run --rm pipeline python3 check_photo_links.py      # optional: flags broken DPS photo links
   ```
   You don't need to give a database address. The `pipeline` container already points the scripts at `db`.
4. Create a user for yourself. It prints your API key once, so save it:
   ```
   docker compose run --rm pipeline python3 manage_users.py add yourname --role admin
   ```
5. Open http://localhost:8000 for the dashboard and paste your key in the box at the top. The API docs are at http://localhost:8000/docs.

## Every refresh

Put the new zip in `data/` and run the same command again:

```
docker compose run --rm pipeline python3 refresh.py --watch /data
```

It loads the newest zip, cleans it, re-applies removals and records what changed. If that zip was already loaded, it does nothing. Add `--photo-check` to also check DPS photo links. The first check visits about 100,000 links on the DPS site, so read `docs/database/PHOTOS.md` first.

To have this happen by itself, put your DPS login and Gmail app password in `.env` (copy the lines from `api/.env.example`; how-to in `docs/REFRESH.md` and `docs/database/REMOVALS.md`), then start the scheduler: `docker compose --profile scheduler up -d`. Once a day it downloads a new export if there is one, loads it, and applies any new DPS removal emails. See what it did with `docker compose logs scheduler`.

## When a DPS removal email arrives

If the scheduler is running with your Gmail app password set, it does this for you once a day. To check right away: `docker compose run --rm pipeline python3 fetch_removal_emails.py`. By hand:

In Gmail, open the email and click ⋮ → **Download message**. Copy the `.eml` file into `data/` (gitignored, and `.eml` files are also blocked by `.gitignore`). Then:

```
docker compose run --rm pipeline python3 apply_removals.py /data/notice.eml --dry-run      # optional: preview, changes nothing
docker compose run --rm pipeline python3 apply_removals.py /data/notice.eml                # remove them
rm data/notice.eml
```

The script checks the database, reads the email, reports who from it is in the database, removes them, and confirms they're gone. If anyone is left, it lists their DPS numbers and exits with code `3`. More detail and all exit codes: the removal section of `SETUP.md`.

## Handy commands

```
docker compose exec db psql -U postgres sor                 # SQL shell
psql postgresql://postgres:postgres@localhost:5433/sor      # same thing, from your own psql (port 5433)
docker compose run --rm pipeline python3 apply_removals.py --status   # database health check
docker compose run --rm pipeline python3 -m unittest discover tests  # unit tests
docker compose logs -f api                                  # API logs
docker compose down                                         # stop, keep your data
docker compose down -v                                      # stop and DELETE the database
```

## Settings

You can change these in a `.env` file in the repo root (it's gitignored). Docker Compose reads it automatically.

| Variable | Default | Notes |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | `postgres` / `postgres` | Only used when the database is first created. To change them later you have to delete the database (`down -v`). |
| `DB_PORT` | `5433` | Port for Postgres on your machine. It's not 5432, so it won't clash with a Homebrew Postgres. |
| `API_PORT` | `8000` | Port for the API and dashboard |
| `API_KEY` | empty | Optional shared admin key. It's better to give each person their own user (`manage_users.py`). |
| `API_WORKERS` | `4` | Number of API worker processes |
| `CORS_ORIGINS` | `http://localhost:3000,http://localhost:5173` | Other websites allowed to call the API from a browser |
| `HTTPS_PORT` / `SITE_ADDRESS` | `8443` / `localhost` | For the `https` profile |
| `SOR_USERNAME`, `SOR_PASSWORD`, `SOR_CONTACT_*` | empty | DPS website login for `download_registry.py` (`docs/REFRESH.md`) |
| `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD` | empty | Gmail for `fetch_removal_emails.py` (`docs/database/REMOVALS.md`) |

The ports only listen on your own machine (`127.0.0.1`). The default password is fine for local use only.

If your `.env` also has `DATABASE_URL=postgresql://localhost/sor` from the non-Docker setup, that's fine. Docker Compose sets the API container's database address itself.
