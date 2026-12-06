# Running with Docker

The same pipeline as `SETUP.md`, without installing Postgres, `psql` or Python on your machine. You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

| Service | What it is | Started by `up`? |
| --- | --- | --- |
| `db` | PostgreSQL 18, database `sor`. Creates the `cleaned` schema from `docs/database/schema.sql` the first time it starts. Data lives in the `pgdata` volume. | yes |
| `api` | The FastAPI app (`api/`) on http://localhost:8000 | yes |
| `pipeline` | Postgres 18 client + Python (with numpy/opencv), for running the pipeline scripts | no, use `docker compose run` |
| `scheduler` | Runs `refresh.py --watch /data --photo-check --embed` once a day (R2, `docs/REFRESH.md`) | no, `docker compose --profile scheduler up -d` |
| `proxy` | Caddy: HTTPS on https://localhost:8443 and load balancing across API containers (`docs/SECURITY.md`) | no, `docker compose --profile https up -d` |

## First time

1. Download the export from https://sor.dps.texas.gov and put the zip in `data/` (gitignored). Leave it zipped.
2. Start the database and API:
   ```
   docker compose up -d
   ```
3. Load and clean the data (the same three steps as `SETUP.md`):
   ```
   docker compose run --rm pipeline python3 load_registry_pg.py /data/20261007_DATA-CURRENT.zip
   docker compose run --rm pipeline python3 transform_to_cleaned.py
   docker compose run --rm pipeline python3 apply_removals.py --reapply
   docker compose run --rm pipeline python3 check_photo_links.py      # flags broken DPS photo links
   ```
   You don't pass a connection string. The `pipeline` container points the scripts at `db` with the standard `PG*` variables.
4. Open http://localhost:8000 for the dashboard or http://localhost:8000/docs for the API.

Face matching needs the models once: `docker compose run --rm pipeline python3 models/download_models.py`, then `docker compose run --rm pipeline python3 embed_faces.py` to index the DPS photos. Create users with `docker compose run --rm pipeline python3 manage_users.py add NAME --role admin`.

## Every refresh

Put the new zip in `data/` and run `docker compose run --rm pipeline python3 refresh.py --watch /data --photo-check --embed`. That loads, cleans, reapplies removals and records what changed. Or start the `scheduler` service and it does this on its own whenever a new zip appears.

## Removal notices

Download the DPS email from Gmail (⋮ → Download message) and copy the `.eml` into `data/` (gitignored, along with `*.eml`). Then:
```
docker compose run --rm pipeline python3 apply_removals.py --status                        # optional: is the database ready?
docker compose run --rm pipeline python3 apply_removals.py /data/notice.eml --dry-run      # optional: preview, changes nothing
docker compose run --rm pipeline python3 apply_removals.py /data/notice.eml                # remove them
rm data/notice.eml
```
One run checks the database, parses the email, reports who from it is in the database, removes them, and confirms they're gone (exit code `3` and their DPS numbers if anyone is left). Details and exit codes: the removal section of `SETUP.md`.

## Handy commands

```
docker compose exec db psql -U postgres sor                 # SQL shell
psql postgresql://postgres:postgres@localhost:5433/sor      # same, from your own psql (port 5433)
docker compose run --rm pipeline python3 -m unittest discover tests
docker compose run --rm pipeline python3 apply_removals.py --status   # database health check
docker compose logs -f api
docker compose down                                         # stop, keep data
docker compose down -v                                      # stop and DELETE the database volume
```

## Settings

You can override any of these in a `.env` file at the repo root (gitignored). Compose reads the file automatically.

| Variable | Default | |
| --- | --- | --- |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | `postgres` / `postgres` | Only takes effect on a fresh volume (`down -v`) |
| `DB_PORT` | `5433` | Host port for Postgres. Not 5432, so it doesn't clash with a Homebrew install. |
| `API_PORT` | `8000` | |
| `API_KEY` | empty | Optional shared admin key; prefer per-person users (`manage_users.py`) |
| `API_WORKERS` | `4` | API worker processes |
| `FACE_REVIEW_THRESHOLD` | `0.50` | Scores at or above this go to a reviewer |
| `HTTPS_PORT` / `SITE_ADDRESS` | `8443` / `localhost` | For the `https` profile |

Both ports bind to `127.0.0.1` only. The default password is fine for local use and nothing else.

Note: if your `.env` still has `DATABASE_URL=postgresql://localhost/sor` from the non-Docker setup, that's fine. Compose sets `DATABASE_URL` for the `api` container itself.
