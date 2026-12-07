# DPS removal notices

What `apply_removals.py` does, why it's built the way it is, and how it was verified. For the commands to run, see the root `SETUP.md`.

## Why this exists

Texas Code of Criminal Procedure Ch. 62.251 requires anyone who downloaded the public registry to remove a person from any publicly accessible copy once DPS sends notice that the person is off the registry. DPS sends these notices by email from `TxSOR@dps.texas.gov`, subject "Removal from Texas Sex Offender Registry". Each email lists records like this:

```
Record(s):
	LAST,FIRST MIDDLE   YYYY-MM-DD   DPS_NUMBER
```

## Where this fits

```
load_registry_pg.py       -->  schema `sor`
        |                          ^
        v                          | apply_removals.py --reapply (after each raw load)
transform_to_cleaned.py   -->  schema `cleaned`
        ^                          ^
        | ledger re-applied        | apply_removals.py NOTICE (when an email arrives)
        | to cleaned_new           |
        +---- schema `removals` (ledger of removed DPS numbers, never rebuilt)
```

`sor` and `cleaned` are both rebuilt from scratch on every refresh. The new DPS export usually no longer contains removed people, but it is not guaranteed to, and the export can lag the email. The ledger in `removals` is what keeps a removed person from coming back.

## How it works

`apply_removals.py NOTICE [connection]` applies one email you've saved. `fetch_removal_emails.py` (below) can find the emails in Gmail and run it for you. One run of `apply_removals.py` does five steps:

1. **Database status.** Checks the database is reachable and that `sor` and `cleaned` exist. Stops with exit 1 if not, before reading the notice. `--status` runs only this step and prints row counts, the last raw load, ledger size, and any leftover staging schemas.
2. **Parse.** Accepts a Gmail "Download message" `.eml`, a plain text body, or an HTML body, or stdin (`-`). For `.eml` files it decodes quoted-printable or base64 and prefers the `text/plain` part. Only lines after `Record(s):` that match `NAME  YYYY-MM-DD  DIGITS` are used. The DPS number is zero-padded to 8 digits and duplicates are dropped. Refuses (exit 2) a notice with no records or more than `--max` people (default 1000), as a guard against a bad parse.
3. **Check who is in the database.** Reports how many people from the notice are in `sor` and in `cleaned`, says if this notice was applied before, and warns when the surname in the email doesn't match the database. A mismatch is only a warning: the DPS number is the key, and DPS sometimes uses placeholder names such as `XX`.
4. **Remove.** In one transaction: writes the DPS numbers to the ledger `removals.removed_individual` and a SHA-256 of the sorted list to `removals.notice` (names and dates of birth are never stored); then for each of `sor` and `cleaned` finds every table with a `dps_nbr`, `ind_idn` or `per_idn` column (any capitalization) and deletes the matching rows. Child tables go first, then `PERSON`, then `INDV`/`individual`. Lookup tables (`AGENCY`, `Counties`, `VAL`, ...) have no person keys and are left alone. In the same transaction it also deletes that person's rows from the app's own tables, which live outside `sor`/`cleaned`: the photo-link result (`photo_check.result`), team entries (`user_data.entry`), saved address and event history (`history.*`) and the refresh fingerprint (`ops.person_hash`). `--dry-run` does all of this, then rolls back.
5. **Confirm.** Re-checks `sor` and `cleaned` for every DPS number in the notice and checks they are all in the ledger. Anyone still present is "missed": their DPS numbers are printed and the exit code is 3. People who were never in the database are "already gone", not misses, but they are still written to the ledger so a later refresh can't bring them back.

Exit codes: 0 done, 1 error, 2 refused, 3 applied but someone missed.

`transform_to_cleaned.py` calls the same code on `cleaned_new` before the swap. The `sor` schema has to be cleared by hand with `--reapply` after each raw load (see `SETUP.md`). Until then, removed people can sit in `sor` for a short window, which is one more reason nothing public should read from `sor`.

## Fetching the emails automatically

`fetch_removal_emails.py` checks Gmail for removal emails and runs the five steps above on each new one. `run_daily.sh` runs it once a day (`docs/REFRESH.md`).

**Setup, once:**

1. Your Google account needs 2-Step Verification turned on.
2. Make an app password: Google Account → Security → 2-Step Verification → **App passwords**. Name it something like "SOR removals". Google shows a 16-letter password once.
3. Put it in `.env` in the repo root (gitignored):
   ```
   GMAIL_ADDRESS=you@gmail.com
   GMAIL_APP_PASSWORD=abcdabcdabcdabcd
   ```
   This password can only read mail over IMAP. It isn't your Google password, and you can delete it at any time in the same place.
4. Test it. This logs in and lists the DPS emails it can see, and changes nothing:
   ```
   python3 fetch_removal_emails.py postgresql://localhost/sor --check
   ```

**Commands:**

```
python3 fetch_removal_emails.py postgresql://localhost/sor --dry-run   # preview each new email, change nothing
python3 fetch_removal_emails.py postgresql://localhost/sor             # apply new ones
```

With Docker: `docker compose run --rm pipeline python3 fetch_removal_emails.py`.

**What it does:**

1. Logs in to Gmail (IMAP over SSL, read-only) and looks in All Mail for emails from `TxSOR@dps.texas.gov` from the last 30 days (`--days`). It doesn't mark them as read.
2. Skips emails it has already handled. It remembers them by Message-ID in `removals.fetched_email`.
3. **Checks the email really came from DPS** before using it. The subject must be "Removal from Texas Sex Offender Registry" and the From address must end in `@dps.texas.gov`. Gmail's own check, the `Authentication-Results` header that Gmail adds at the top, must also say `dmarc=pass` for `dps.texas.gov`. Headers lower down could have been written by the sender, so they're ignored. An email that fails is **not applied**. It's recorded as `rejected_sender`, written to the audit log, and the run exits with code 2. Check that email by hand.
4. Saves a copy of the email in `data/removal_notices/` (gitignored, readable only by you; change it with `REMOVAL_NOTICE_DIR`). Then it runs the five steps.
5. Logs the run in `ops.run` (shown on the admin page) and each removal in the audit log.

If the database can't be reached, nothing is marked as handled, so the next run tries again. Exit codes: 0 done or nothing new, 1 error (Gmail login or database), 2 an email was rejected or refused, 3 applied but someone was missed.

Tested with the real 2026-10-03 DPS email: it passes the sender check, and all 158 records parse. A forged email (From another domain, a failed DMARC check, or a fake `Authentication-Results` header below Gmail's) is rejected. See `tests/test_fetch_removal_emails.py`.

## Verification (2026-10-22)

Run against a copy of the local database (2026-10-07 export), using the real DPS notice dated 2026-10-03 (158 records). The notice itself is not in the repo.

| check | result |
|---|---|
| Unit tests (`python3 -m unittest discover tests`) | 9 pass (15 after the 2026-12-01 script-only rework) |
| Records parsed from the real `.eml` | 158 of 158 |
| People from the notice present in `cleaned` | 93 (the rest were already gone from the export) |
| Surname-mismatch warnings | 2 (placeholder / truncated surnames in the email; DPS number matched) |
| `--dry-run` | showed the deletes below, left the database unchanged, no `removals` schema created |
| Apply | deleted from 5 `cleaned` tables and 11 `sor` tables, for example 93 `individual`, 154 `offense`, 361 `name` |
| Same notice applied again | 0 rows deleted, ledger still 158 rows / 1 notice |
| Fresh `sor` + ledger, then `transform_to_cleaned.py` | 0 removed people in `cleaned`, 93 still in `sor` (expected) |
| `--reapply` | 0 removed people in `sor` |

### Script-only rework (2026-12-01)

Status check, five-step output and post-removal confirmation added; the n8n workflow was dropped. Re-checked in Docker against a throwaway database with fake data: `--status`, `--dry-run` (database unchanged), apply (only the notice's people removed from `sor` and `cleaned`, a non-listed person kept, all 3 in the ledger), same notice again (0 rows, exit 0), `--reapply`, and a run against a database with no `sor` (stops at step 1, exit 1). The real 2026-10-03 notice still parses to 158 of 158 records.

## Known gaps

- `apply_removals.py` on its own doesn't check who sent the email, so when you run it by hand, make sure the email really came from DPS. `fetch_removal_emails.py` does check (see above). The `--max` cap only limits the damage from a bad file.
- The ledger never expires. If someone removed earlier has to register again under the same DPS number, the ledger keeps deleting them from every refresh. The only fix today is by hand: `DELETE FROM removals.removed_individual WHERE dps_nbr = '...'`, then re-run the transform.
- Anything that copies registry data elsewhere (exports, caches, a deployed API database) is outside this script and needs its own removal step.
