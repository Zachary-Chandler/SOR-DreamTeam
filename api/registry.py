"""Registry search, detail and user entries: F3, F4, R1, R4, R5, R6, R12.

Everything shown is resolved to readable text by the views in docs/database/schema.sql
(offense descriptions, statuses, places, physical description, address status).
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from . import audit
from .auth import User, require
from .db import exists, fetch_all, fetch_one, rw, write

router = APIRouter(prefix="/api")
ENTRY_TYPES = ("note", "sighting", "address", "report")

# Each search mode returns (ind_idn, matched) rows; `matched` says what matched, for the UI.
SEARCH_HITS = {
    "name": """
        SELECT ind_idn, array_agg(DISTINCT nam_txt ORDER BY nam_txt) AS matched
        FROM cleaned.search_results
        WHERE nam_txt ILIKE %(p)s OR (coalesce(fna_txt, '') || ' ' || coalesce(lna_txt, '')) ILIKE %(p)s
        GROUP BY ind_idn""",
    "id": """
        SELECT ind_idn, ARRAY['DPS ' || lpad(btrim(dps_nbr), 8, '0')] AS matched
        FROM cleaned.individual
        WHERE ind_idn = %(t)s OR lpad(btrim(dps_nbr), 8, '0') = lpad(%(t)s, 8, '0')""",
    "address": """
        SELECT ind_idn, array_agg(DISTINCT concat_ws(', ', nullif(btrim(concat_ws(' ', snu_nbr, sna_txt)), ''),
                                                      nullif(btrim(cty_txt), ''), nullif(btrim(zip_txt), ''))) AS matched
        FROM cleaned.address
        WHERE concat_ws(' ', snu_nbr, sna_txt, sud_cod, sud_nbr, cty_txt, zip_txt) ILIKE %(p)s
        GROUP BY ind_idn""",
    "offense": """
        SELECT o.ind_idn, array_agg(DISTINCT c.len_txt) AS matched
        FROM cleaned.offense o
        JOIN cleaned.off_code_sor c ON c.coo_cod = o.coo_cod AND c.coj_cod = o.coj_cod AND c.joo_cod = o.joo_cod
                                   AND c.off_cod = o.off_cod AND c.ver_nbr = o.ver_nbr
        WHERE c.len_txt ILIKE %(p)s OR c.cit_txt ILIKE %(p)s OR o.off_cod ILIKE %(p)s
        GROUP BY o.ind_idn""",
}


@router.get("/individuals")
def search(
    q: Optional[str] = Query(default=None, max_length=100, description="search text"),
    by: str = Query(default="name", pattern="^(name|id|address|offense)$"),
    name: Optional[str] = Query(default=None, max_length=100, description="same as q with by=name (older clients)"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0, le=10000),
    user: User = Depends(require("analyst")),
):
    """Search by name or alias, registrant ID (DPS number or individual ID), address (street, city
    or ZIP) or offense (description, citation or code). One row per person, under their base name."""
    text = q if q is not None else name
    if text is None:
        raise HTTPException(status_code=422, detail="Enter something to search for")
    term = text.replace("%", "").replace("_", "").strip()
    # Checked after stripping wildcards: "%%" would otherwise match everyone (bulk listing).
    if len(term) < 2:
        raise HTTPException(status_code=422, detail="Enter at least two letters or digits")
    rows = fetch_all(f"""
        WITH hits AS ({SEARCH_HITS[by]})
        SELECT h.ind_idn, lpad(btrim(i.dps_nbr), 8, '0') AS dps_nbr,
               coalesce(b.nam_txt, h.matched[1]) AS nam_txt, b.fna_txt, b.lna_txt,
               p.sex_cod, sex.label AS sex, rac.label AS race,
               s.total_offense_records, s.unique_offenses, h.matched AS matched_names
        FROM hits h
        JOIN cleaned.individual i ON i.ind_idn = h.ind_idn
        LEFT JOIN LATERAL (SELECT n.nam_txt, n.fna_txt, n.lna_txt FROM cleaned.person pe
                           JOIN cleaned.name n ON n.per_idn = pe.per_idn
                           WHERE pe.ind_idn = h.ind_idn AND n.typ_cod = 'B' LIMIT 1) b ON true
        LEFT JOIN LATERAL (SELECT pe.sex_cod, pe.rac_cod FROM cleaned.person pe
                           WHERE pe.ind_idn = h.ind_idn ORDER BY pe.per_idn LIMIT 1) p ON true
        LEFT JOIN cleaned.code_label sex ON sex.tbl = 'PERSON' AND sex.col = 'SEX_COD' AND sex.val_cod = p.sex_cod
        LEFT JOIN cleaned.code_label rac ON rac.tbl = 'PERSON' AND rac.col = 'RAC_COD' AND rac.val_cod = p.rac_cod
        LEFT JOIN LATERAL (SELECT total_offense_records, unique_offenses FROM cleaned.offense_summary os
                           WHERE os.ind_idn = h.ind_idn) s ON true
        ORDER BY b.lna_txt NULLS LAST, b.fna_txt NULLS LAST, h.ind_idn
        LIMIT %(limit)s OFFSET %(offset)s
    """, {"p": f"%{term}%", "t": term, "limit": limit, "offset": offset})
    audit.log(user, "search", None, detail={"by": by, "q": term, "offset": offset, "results": len(rows)})
    return {"items": rows, "by": by, "limit": limit, "offset": offset, "has_more": len(rows) == limit}


def dps_for(ind_idn):
    if len(ind_idn) > 80:
        raise HTTPException(status_code=400, detail="Invalid ID")
    row = fetch_one("SELECT lpad(btrim(dps_nbr), 8, '0') AS dps FROM cleaned.individual WHERE ind_idn = %s", (ind_idn,))
    if not row:
        raise HTTPException(status_code=404, detail="Record not found")
    return row["dps"]


def photo_check(dps_nbr):
    """R12: latest check_photo_links.py result, so a broken DPS photo link is flagged, not hidden."""
    if not exists("photo_check.result"):
        return {"status": "unchecked", "flagged": False}
    r = fetch_one("SELECT status, http_status, detail, checked_at FROM photo_check.result WHERE dps_nbr = %s",
                  (dps_nbr,))
    if not r:
        return {"status": "unchecked", "flagged": False}
    return dict(r, flagged=r["status"] != "ok")


@router.get("/individuals/{ind_idn}")
def individual(ind_idn: str, user: User = Depends(require("analyst"))):
    """One person in one view (F4, R6): photo, names and aliases, physical description, address
    history, registration/verification timeline, offense summary, and entries users added (R1)."""
    dps = dps_for(ind_idn)
    names = fetch_all("""
        SELECT ind_idn, nam_txt, fna_txt, lna_txt, sex_cod, rac_cod,
               total_offense_records, unique_offenses, earliest_offense_date, latest_offense_date,
               EXISTS (SELECT 1 FROM cleaned.name n WHERE n.nam_idn = s.nam_idn AND n.typ_cod = 'B') AS is_base
        FROM cleaned.search_results s WHERE ind_idn = %s
        -- Base name (typ_cod 'B') first so the title isn't an alias like "JOE,XX".
        ORDER BY 11 DESC, nam_txt NULLS LAST LIMIT 100
    """, (ind_idn,))
    person = fetch_one("""
        SELECT p.sex_cod, sex.label AS sex, p.rac_cod, rac.label AS race, p.eth_cod, eth.label AS ethnicity,
               hai.label AS hair, eye.label AS eyes,
               CASE WHEN p.hgt_qty ~ '^[0-9]{3}$' THEN substr(p.hgt_qty, 1, 1) || chr(39) || substr(p.hgt_qty, 2) || chr(34)
                    ELSE p.hgt_qty END AS height,
               p.wgt_qty AS weight_lbs,
               (SELECT min(b.dob_dte)::date FROM cleaned.birth_date b WHERE b.per_idn = p.per_idn AND b.typ_cod = 'B') AS birth_date,
               rsk.label AS risk_level
        FROM cleaned.person p
        LEFT JOIN cleaned.individual_sor s ON s.ind_idn = p.ind_idn
        LEFT JOIN cleaned.code_label sex ON sex.tbl = 'PERSON' AND sex.col = 'SEX_COD' AND sex.val_cod = p.sex_cod
        LEFT JOIN cleaned.code_label rac ON rac.tbl = 'PERSON' AND rac.col = 'RAC_COD' AND rac.val_cod = p.rac_cod
        LEFT JOIN cleaned.code_label eth ON eth.tbl = 'PERSON' AND eth.col = 'ETH_COD' AND eth.val_cod = p.eth_cod
        LEFT JOIN cleaned.code_label hai ON hai.tbl = 'PERSON' AND hai.col = 'HAI_COD' AND hai.val_cod = p.hai_cod
        LEFT JOIN cleaned.code_label eye ON eye.tbl = 'PERSON' AND eye.col = 'EYE_COD' AND eye.val_cod = p.eye_cod
        LEFT JOIN cleaned.code_label rsk ON rsk.tbl = 'INDV' AND rsk.col = 'RSK_COD' AND rsk.val_cod = s.rsk_cod
        WHERE p.ind_idn = %s ORDER BY p.per_idn LIMIT 1
    """, (ind_idn,))
    # Photos aren't stored; this is a link to DPS's current photo (docs/database/PHOTOS.md).
    photo = fetch_one("SELECT photo_url FROM cleaned.individual_photo WHERE ind_idn = %s AND has_photo", (ind_idn,))
    current_addr = fetch_all("""
        SELECT street, city, state, zip, county, last_event_date FROM cleaned.address_detail WHERE ind_idn = %s
    """, (ind_idn,))
    events = fetch_all("""
        SELECT eventid, event_date, event_type, agency_ori, address_status, true AS current
        FROM cleaned.event_timeline WHERE ind_idn = %s
    """, (ind_idn,))
    past_addr, entries, face = [], [], None
    if exists("history.address"):
        past_addr = fetch_all("""
            SELECT street, city, state, zip, county, first_seen, last_seen FROM history.address
            WHERE dps_nbr = %s ORDER BY last_seen DESC
        """, (dps,), pool=rw)
        seen = {e["eventid"] for e in events}
        events += [e for e in fetch_all("""
            SELECT eventid, event_date, event_type, agency_ori, address_status, false AS current
            FROM history.event WHERE dps_nbr = %s
        """, (dps,), pool=rw) if e["eventid"] not in seen]
        current_keys = {(a["street"], a["city"], a["zip"]) for a in current_addr}
        past_addr = [a for a in past_addr if (a["street"], a["city"], a["zip"]) not in current_keys]
    # Newest first; undated events last.
    events.sort(key=lambda e: (e["event_date"] is not None, e["event_date"] or datetime.min), reverse=True)
    if exists("user_data.entry"):
        entries = fetch_all("""
            SELECT entry_id, entry_type, body, created_by, created_at FROM user_data.entry
            WHERE dps_nbr = %s ORDER BY created_at DESC LIMIT 100
        """, (dps,), pool=rw)
    if exists("facematch.face"):
        face = fetch_one("SELECT status, detail, embedded_at FROM facematch.face WHERE dps_nbr = %s", (dps,), pool=rw)
    audit.log(user, "view", ind_idn)
    return {"individual_id": ind_idn, "dps_nbr": dps, "names": names, "person": person,
            "photo_url": photo["photo_url"] if photo else None,
            "photo_check": photo_check(dps) if photo else None,
            "addresses": {"current": current_addr, "previous": past_addr},
            "events": events, "entries": entries, "face": face}


@router.get("/individuals/{ind_idn}/offenses")
def offenses(ind_idn: str, limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0, le=10000),
             user: User = Depends(require("analyst"))):
    """Offense history with readable descriptions, citations, statuses and places (R5)."""
    if len(ind_idn) > 80:
        raise HTTPException(status_code=400, detail="Invalid ID")
    rows = fetch_all("""
        SELECT offense_record_id, offense_date AS cdd_dte, offense_description, citation, status,
               offense_category, offense_location, jurisdiction, victim_age,
               off_cod, ost_cod
        FROM cleaned.offense_detail WHERE ind_idn = %s
        ORDER BY offense_date DESC NULLS LAST, offense_record_id
        LIMIT %s OFFSET %s
    """, (ind_idn, limit, offset))
    return {"items": rows, "limit": limit, "offset": offset, "has_more": len(rows) == limit}


class EntryIn(BaseModel):
    entry_type: str = Field(pattern="^(note|sighting|address|report)$")
    body: str = Field(min_length=1, max_length=4000)
    subject_name: Optional[str] = Field(default=None, max_length=200)


@router.post("/individuals/{ind_idn}/entries", status_code=201)
def add_entry(ind_idn: str, entry: EntryIn, user: User = Depends(require("analyst"))):
    """R1: add your own note, sighting, address or report to a registrant's record. Stored apart
    from the DPS data (user_data.entry), so a refresh never overwrites it."""
    dps = dps_for(ind_idn)
    row = write("""
        INSERT INTO user_data.entry (dps_nbr, entry_type, body, created_by) VALUES (%s, %s, %s, %s)
        RETURNING entry_id, entry_type, body, created_by, created_at
    """, (dps, entry.entry_type, entry.body.strip(), user.username))[0]
    audit.log(user, "entry_add", ind_idn, detail={"entry_id": row["entry_id"], "type": entry.entry_type})
    return row


@router.post("/entries", status_code=201)
def add_standalone_entry(entry: EntryIn, user: User = Depends(require("analyst"))):
    """R1: a report about someone who is not in the registry (subject_name required)."""
    if not (entry.subject_name or "").strip():
        raise HTTPException(status_code=422, detail="subject_name is required for an entry not tied to a registrant")
    row = write("""
        INSERT INTO user_data.entry (subject_name, entry_type, body, created_by) VALUES (%s, %s, %s, %s)
        RETURNING entry_id, subject_name, entry_type, body, created_by, created_at
    """, (entry.subject_name.strip(), entry.entry_type, entry.body.strip(), user.username))[0]
    audit.log(user, "entry_add", None, detail={"entry_id": row["entry_id"], "type": entry.entry_type})
    return row


@router.get("/entries")
def list_entries(limit: int = Query(50, ge=1, le=200), user: User = Depends(require("analyst"))):
    """Recent user entries, newest first, with the registrant they're about (if any)."""
    rows = fetch_all("""
        SELECT entry_id, dps_nbr, subject_name, entry_type, body, created_by, created_at
        FROM user_data.entry ORDER BY created_at DESC LIMIT %s
    """, (limit,), pool=rw)
    return {"items": rows}
