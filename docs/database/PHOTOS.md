# Registrant photos

Photos are **not stored in the database**. The DPS export has no image files, only a `Photo` table with photo IDs and dates. DPS serves each registrant's current photo from its public site, so the app links to it and the browser loads it straight from DPS.

## How to use it

View `cleaned.individual_photo` has one row per person:

| column | meaning |
|---|---|
| `ind_idn`, `dps_nbr` | who it is |
| `photo_url` | `https://sor.dps.texas.gov/Search/Rapsheet/CurrentPhoto?sid=<8-digit DPS number>` |
| `has_photo` | the export lists at least one photo for this person |
| `latest_photo_date` | date of their newest photo in the export |

```sql
SELECT photo_url FROM cleaned.individual_photo WHERE ind_idn = '...' AND has_photo;
```

In the page, put the URL in an image tag and hide it if DPS has no photo:

```html
<img src="{photo_url}" alt="Registrant photo" loading="lazy" onerror="this.style.display='none'">
```

## Flagging broken photo links (R12)

`check_photo_links.py` requests the DPS photo URL for everyone the export says has a photo, and flags any that don't come back as an image. A broken link is no longer just a missing picture. Run it on every refresh, after the transform:

```
python3 check_photo_links.py postgresql://localhost/sor              # check, then print the flagged list
python3 check_photo_links.py postgresql://localhost/sor --report     # flagged list only, no requests to DPS
```

| status | meaning |
|---|---|
| `ok` | DPS returned an image |
| `not_found` | HTTP 404: the export lists a photo but DPS has none at that URL |
| `not_image` | HTTP 200 but not an image (an error page, an empty body) |
| `http_error` | any other HTTP status (`detail` has the code) |
| `unreachable` | no HTTP answer for this record |

Where flags show up:

- `--report`: flagged records with name, status, reason and check time.
- `apply_removals.py --status`: a `photo links:` line plus a warning when anything is flagged.
- API: `GET /api/individuals/{id}` returns `photo_check` (`status`, `http_status`, `detail`, `checked_at`, `flagged`). `status` is `unchecked` if no check has covered that person yet.
- Dashboard: a flagged person's detail panel shows a warning with the reason. A photo that fails to load in the browser now shows a message instead of disappearing.
- SQL: `SELECT * FROM photo_check.result WHERE status <> 'ok'` and `photo_check.run` (one row per run).

How it behaves:

- Results live in schema `photo_check`, outside the rebuilt `sor`/`cleaned`, so they survive a refresh. Each run prunes results for people no longer in `cleaned` or with no photo, and `apply_removals.py` deletes results for anyone on a removal notice.
- Each run checks never-checked records first, then flagged ones (so a fixed link clears), then `ok` ones older than `--recheck-days` (default 14).
- If the first batch gets no HTTP answer at all, DPS is treated as down: the run stops with exit code 1 and flags nobody. An outage never marks everyone as broken.
- It sends 4 requests at a time (`--workers`) and reads only the first bytes of each image. A first full check is roughly 100,000 requests to DPS, so you can spread it over several runs with `--limit 10000`. Try `--limit 50` first to see the speed. Check with the sponsor that this volume is fine.

## How this was worked out (2026-11-03)

- DPS's `Readme.pdf` in the export (dated 2013) gives `https://records.txdps.state.tx.us/SexOffender/PublicSite/Application/Search/GetPhoto.ashx?PhotoId={0}`. That host no longer responds, and the same path on `sor.dps.texas.gov` returns 404.
- The current public search at `sor.dps.texas.gov/Search` loads result photos from `/Search/Rapsheet/CurrentPhoto?sid={dps_nbr}`.
- Tested that URL directly: it returns a JPEG with no login or cookie, also when the request comes from another site, and 404 for a DPS number with no photo.
- Only the **current** photo is available this way. Older photos listed in `cleaned.photo` have no public URL.

## Things to know

- Every page view fetches from DPS's server. If DPS changes the URL, photos stop showing (the rest of the site still works); update the URL in the view in `schema.sql`.
- DPS decides what it serves. A person DPS has removed won't have a photo there, and anyone removed through `apply_removals.py` isn't in `cleaned` at all, so no link is built for them.
- Check with the sponsor that linking to DPS's photos is fine for how the site will be used. The registry's terms of use apply to the photos like the rest of the data.
