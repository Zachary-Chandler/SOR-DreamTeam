# Loader: `load_registry_pg.py`

Loads the DPS export zip into PostgreSQL, in a schema called `sor` (the raw data). For the full setup, see `SETUP.md` or `DOCKER.md`.

## Load the export

1. Download the export from https://sor.dps.texas.gov (Download Registry). You get a file like `20261007_DATA-CURRENT.zip`. Don't unzip it. (Or let `download_registry.py` do it. See `docs/REFRESH.md`.)
2. Create the database: `createdb sor`
3. Load it:
   ```
   python3 load_registry_pg.py 20261007_DATA-CURRENT.zip postgresql://localhost/sor
   ```
   It prints one line per table and `Done` at the end.
4. Keep going with `SETUP.md` to build `cleaned` and re-apply removals. **This step matters.** A fresh load can bring back people DPS told us to remove, until `apply_removals.py --reapply` runs.

You can leave out the `postgresql://...` part. The scripts then use the standard `PG*` environment variables (`PGHOST`, `PGDATABASE`, ...), which is what the Docker setup does.

## Check it worked

```
psql sor -c '\dt sor.*'
psql sor -c 'SELECT count(*) FROM sor."PERSON"'
psql sor -c 'SELECT * FROM sor._load_info'
```

Table names in `sor` need double quotes and the exact capital letters, like `sor."PERSON"`. For the 2026-10-07 export we got about 30 tables, 108,280 rows in `PERSON` and 161,562 in `Offense`. The full load took about 10 seconds on our laptop.

## How it works

- It reads the tab-separated `.txt` files straight from the zip.
- It gets column names and types from the `SqlBcpFormatFiles/*.xml` files in the zip.
- It removes NUL bytes from rows, because Postgres can't store them, and tells you how many rows it changed.
- If any value in a column doesn't fit the type DPS says it should be, that column is stored as text and a `WARNING` is printed.
- It skips macOS junk files, the documentation folder and the duplicate social-network data.
- It adds an index on every column whose name ends in `id`, and writes a `sor._load_info` table with the zip name and load time.
- It builds the new data in a separate schema (`sor_new`) and swaps it in at the end in one step. Anyone using the database sees either the old data or the new data, never half of each. If a run fails, the next run cleans up the half-built `sor_new` by itself.

## Known open questions

- Some tables have NUL bytes in a lot of rows (for example 112,717 of 161,562 `Offense` rows). If DPS uses NUL as a real value, removing it changes the meaning. We haven't checked this yet.
- 18 rows in `OFF_CODE_SOR` have a date in `VER_NBR`, which DPS says is a number, so that column is stored as text. Check those rows aren't shifted.
- `OFF_CODE_SOR.txt` has 8,219 lines but 8,213 rows load. We haven't looked at the 6 that don't.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `command not found: createdb` or `psql` | Postgres isn't on your PATH. See "What you need" in `SETUP.md`. |
| `could not connect to server` | Postgres isn't running. Start it (`brew services start postgresql@18`, or open Postgres.app). |
| `relation "sor.PERSON" does not exist` | Add the double quotes (`sor."PERSON"`), and check the loader printed `Done`. |
| `extra data after last expected column` | You have an old copy of the loader. Pull the latest code. |
