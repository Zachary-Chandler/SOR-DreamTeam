"""Face Match API (F6, F8, R7), reviewer queue (F9, R8) and CCTV alerts (F10, R9).

    POST /api/match                 image + source (photo | license | cctv) -> candidates with scores
    GET  /api/match/status          is face matching ready, how many faces are indexed, threshold
    GET  /api/match/{id}            a past request and its candidates
    GET  /api/match/{id}/image      the submitted image / CCTV frame (JPEG)
    GET  /api/review/queue          candidates at or above the threshold waiting for a reviewer
    POST /api/review/{candidate_id} confirm or reject one candidate (reviewer role)
    GET  /api/alerts                CCTV detections with a candidate above the threshold

A score is cosine similarity between face embeddings (docs/FACE_MATCH.md). Nothing is an
identification until a reviewer confirms it: every candidate at or above
FACE_REVIEW_THRESHOLD is queued as `pending`, lower ones are stored as `below_threshold`.
Every request, error and decision is in the audit log.
"""
import hashlib
import logging
import threading
import time
from collections import OrderedDict
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import audit
from .auth import User, require
from .db import fetch_all, fetch_one, ro, write

log = logging.getLogger("api")
router = APIRouter(prefix="/api")
MAX_UPLOAD = 10 * 1024 * 1024
SOURCES = ("photo", "license", "cctv")

try:
    import cv2
    from facematch.engine import (MODEL_NAME, REVIEW_THRESHOLD, FaceEngine, ImageError, LocalVectorStore,
                                  decode_image, encode_jpeg)
    _import_error = None
except ImportError as e:  # numpy/opencv not installed: everything else in the API still works
    _import_error = f"face matching needs numpy and opencv: pip install -r facematch/requirements.txt ({e})"
    REVIEW_THRESHOLD, MODEL_NAME = 0.5, None

_state = {"engine": None, "store": None, "error": _import_error}
_lock = threading.Lock()
_cache = OrderedDict()   # sha256(image) -> embeddings of its faces (F7: repeat submissions skip the model)
CACHE_SIZE = 256


def _load_faces():
    rows = fetch_all("SELECT dps_nbr, embedding FROM facematch.face WHERE status = 'ok' AND embedding IS NOT NULL",
                     pool=ro)
    return None, [(r["dps_nbr"], r["embedding"]) for r in rows]


def _faces_version():
    row = fetch_one("SELECT count(*)::text || ':' || coalesce(max(embedded_at)::text, '') AS v FROM facematch.face",
                    pool=ro)
    return row["v"] if row else ""


def engine_and_store():
    if _state["engine"] is None and _state["error"] is None:
        with _lock:
            if _state["engine"] is None and _state["error"] is None:
                try:
                    _state["engine"] = FaceEngine()
                    _state["store"] = LocalVectorStore(_load_faces, _faces_version)
                except FileNotFoundError as e:
                    _state["error"] = str(e)
    if _state["error"]:
        raise HTTPException(status_code=503, detail=f"Face matching is not set up: {_state['error']}")
    return _state["engine"], _state["store"]


def _faces_cached(engine, data, img):
    key = hashlib.sha256(data).hexdigest()
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key], True
    faces = [f.embedding for f in engine.faces(img)]
    with _lock:
        _cache[key] = faces
        while len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
    return faces, False


def _registrants(dps_list):
    """{dps: {ind_idn, name, photo_url}} for candidate display."""
    if not dps_list:
        return {}
    rows = fetch_all("""
        SELECT lpad(btrim(i.dps_nbr), 8, '0') AS dps_nbr, i.ind_idn, b.nam_txt AS name, ph.photo_url, ph.has_photo
        FROM cleaned.individual i
        LEFT JOIN LATERAL (SELECT n.nam_txt FROM cleaned.person pe JOIN cleaned.name n ON n.per_idn = pe.per_idn
                           WHERE pe.ind_idn = i.ind_idn AND n.typ_cod = 'B' LIMIT 1) b ON true
        LEFT JOIN cleaned.individual_photo ph ON ph.ind_idn = i.ind_idn
        WHERE lpad(btrim(i.dps_nbr), 8, '0') = ANY(%s)
    """, (list(dps_list),))
    return {r["dps_nbr"]: r for r in rows}


def _with_registrants(cands):
    info = _registrants({c["dps_nbr"] for c in cands})
    for c in cands:
        r = info.get(c["dps_nbr"], {})
        c["ind_idn"], c["name"] = r.get("ind_idn"), r.get("name")
        c["photo_url"] = r.get("photo_url") if r.get("has_photo") else None
        c["in_registry"] = bool(r)
    return cands


@router.get("/match/status")
def status(user: User = Depends(require("analyst"))):
    try:
        _engine, store = engine_and_store()
        return {"ready": True, "faces_indexed": store.size(), "threshold": REVIEW_THRESHOLD, "model": MODEL_NAME}
    except HTTPException as e:
        return {"ready": False, "reason": e.detail, "threshold": REVIEW_THRESHOLD, "model": MODEL_NAME}


def _store_request(user, source, camera, note, image, status, faces_found, latency_ms, error=None):
    return write("""
        INSERT INTO facematch.request (actor, source, camera, note, image, status, faces_found, latency_ms, model, error)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING request_id, at
    """, (user.username, source, camera, note, image, status, faces_found, latency_ms, MODEL_NAME, error))[0]


@router.post("/match")
def match(image: UploadFile = File(...), source: str = Form("photo"), camera: Optional[str] = Form(None),
          note: Optional[str] = Form(None), top_k: int = Form(5), user: User = Depends(require("analyst"))):
    """Submit a photo, a driver's license (the portrait is found on the card, F8) or a CCTV frame.
    Returns the closest registrants with a confidence score; the ones at or above the threshold
    are queued for a reviewer and are NOT identifications until confirmed."""
    t0 = time.perf_counter()
    if source not in SOURCES:
        raise HTTPException(status_code=422, detail=f"source must be one of {', '.join(SOURCES)}")
    top_k = max(1, min(int(top_k), 10))
    camera, note = (camera or None) and camera[:100], (note or None) and note[:1000]
    data = image.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        audit.log(user, "match_error", None, "error", {"reason": "image over 10 MB", "source": source})
        raise HTTPException(status_code=413, detail="Image is larger than 10 MB")
    try:
        engine, store = engine_and_store()
    except HTTPException as e:
        audit.log(user, "match_error", None, "error", {"reason": e.detail, "source": source})
        raise
    try:
        img = decode_image(data)
    except ImageError as e:
        ms = int((time.perf_counter() - t0) * 1000)
        req = _store_request(user, source, camera, note, None, "error", None, ms, str(e))
        audit.log(user, "match_error", req["request_id"], "error", {"reason": str(e), "source": source})
        raise HTTPException(status_code=422, detail=str(e))

    faces, cached = _faces_cached(engine, data, img)
    # One person per photo or license (the largest face); a CCTV frame can show several.
    faces = faces[:5] if source == "cctv" else faces[:1]
    best = {}
    for emb in faces:
        for dps, score in store.search(emb, k=top_k):
            best[dps] = max(score, best.get(dps, -1.0))
    ranked = sorted(best.items(), key=lambda kv: -kv[1])[:top_k]
    status_ = "no_face" if not faces else ("candidates" if any(s >= REVIEW_THRESHOLD for _d, s in ranked)
                                           else "no_candidates")
    scale = 800 / max(img.shape[:2])
    small = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else img
    ms = int((time.perf_counter() - t0) * 1000)
    req = _store_request(user, source, camera, note, encode_jpeg(small), status_, len(faces), ms)
    cands = []
    for rank, (dps, score) in enumerate(ranked, 1):
        review = "pending" if score >= REVIEW_THRESHOLD else "below_threshold"
        row = write("""
            INSERT INTO facematch.candidate (request_id, rank, dps_nbr, score, review_status)
            VALUES (%s, %s, %s, %s, %s) RETURNING candidate_id
        """, (req["request_id"], rank, dps, round(score, 4), review))[0]
        cands.append({"candidate_id": row["candidate_id"], "rank": rank, "dps_nbr": dps, "score": round(score, 4),
                      "needs_review": review == "pending", "review_status": review})
    audit.log(user, "match_request", req["request_id"], detail={
        "source": source, "camera": camera, "status": status_, "faces": len(faces), "latency_ms": ms,
        "cached": cached, "candidates": [(c["dps_nbr"], c["score"], c["review_status"]) for c in cands]})
    return {"request_id": req["request_id"], "status": status_, "source": source, "faces_found": len(faces),
            "threshold": REVIEW_THRESHOLD, "latency_ms": ms, "cached": cached,
            "candidates": _with_registrants(cands)}


@router.get("/match/{request_id}")
def get_request(request_id: int, user: User = Depends(require("analyst"))):
    req = fetch_one("""
        SELECT request_id, at, actor, source, camera, note, status, faces_found, latency_ms, model, error
        FROM facematch.request WHERE request_id = %s""", (request_id,), pool=ro)
    if not req:
        raise HTTPException(status_code=404, detail="No such request")
    cands = fetch_all("""
        SELECT candidate_id, rank, dps_nbr, score, review_status, review_status = 'pending' AS needs_review,
               reviewed_by, reviewed_at, review_note
        FROM facematch.candidate WHERE request_id = %s ORDER BY rank""", (request_id,), pool=ro)
    return dict(req, threshold=REVIEW_THRESHOLD, candidates=_with_registrants(cands))


@router.get("/match/{request_id}/image")
def request_image(request_id: int, user: User = Depends(require("analyst"))):
    row = fetch_one("SELECT image FROM facematch.request WHERE request_id = %s", (request_id,), pool=ro)
    if not row or not row["image"]:
        raise HTTPException(status_code=404, detail="No image for this request")
    audit.log(user, "view_image", request_id)
    return Response(content=bytes(row["image"]), media_type="image/jpeg",
                    headers={"Cache-Control": "private, no-store"})


@router.get("/review/queue")
def review_queue(limit: int = Query(50, ge=1, le=200), user: User = Depends(require("reviewer"))):
    """R8: every automated candidate at or above the threshold, oldest first, until someone decides."""
    rows = fetch_all("""
        SELECT c.candidate_id, c.request_id, c.rank, c.dps_nbr, c.score, r.at, r.actor AS submitted_by,
               r.source, r.camera, r.note
        FROM facematch.candidate c JOIN facematch.request r USING (request_id)
        WHERE c.review_status = 'pending' ORDER BY r.at, c.rank LIMIT %s""", (limit,), pool=ro)
    return {"items": _with_registrants(rows), "threshold": REVIEW_THRESHOLD}


class Decision(BaseModel):
    decision: str = Field(pattern="^(confirm|reject)$")
    note: Optional[str] = Field(default=None, max_length=1000)


@router.post("/review/{candidate_id}")
def review(candidate_id: int, d: Decision, user: User = Depends(require("reviewer"))):
    """R8: confirm or reject one candidate. Only a confirmed candidate counts as an identification.
    The person who submitted the image can't review it (unless in local development mode)."""
    cand = fetch_one("""
        SELECT c.review_status, r.actor FROM facematch.candidate c JOIN facematch.request r USING (request_id)
        WHERE c.candidate_id = %s""", (candidate_id,), pool=ro)
    if not cand:
        raise HTTPException(status_code=404, detail="No such candidate")
    if cand["review_status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Already {cand['review_status']}")
    if cand["actor"] == user.username and not user.dev:
        audit.log(user, "review", candidate_id, "denied", {"reason": "own submission"})
        raise HTTPException(status_code=403, detail="Another reviewer must decide on your own submission")
    status_ = "confirmed" if d.decision == "confirm" else "rejected"
    rows = write("""
        UPDATE facematch.candidate SET review_status = %s, reviewed_by = %s, reviewed_at = now(), review_note = %s
        WHERE candidate_id = %s AND review_status = 'pending'
        RETURNING candidate_id, request_id, dps_nbr, score, review_status, reviewed_by, reviewed_at, review_note
    """, (status_, user.username, d.note, candidate_id))
    if not rows:
        raise HTTPException(status_code=409, detail="Someone else decided first")
    audit.log(user, "review", candidate_id, detail={"decision": status_, "dps_nbr": rows[0]["dps_nbr"],
                                                     "score": rows[0]["score"], "request_id": rows[0]["request_id"],
                                                     "note": d.note})
    return rows[0]


@router.get("/alerts")
def alerts(after: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
           user: User = Depends(require("analyst"))):
    """R9: CCTV detections with a candidate at or above the threshold, newest first, with the
    frame, the registrant and the score. `confirmed` alerts are reviewer-confirmed matches.
    Poll with ?after=<last request_id seen> for new ones."""
    rows = fetch_all("""
        SELECT r.request_id, r.at, r.camera, c.candidate_id, c.dps_nbr, c.score, c.review_status,
               c.reviewed_by, c.reviewed_at
        FROM facematch.request r JOIN facematch.candidate c USING (request_id)
        WHERE r.source = 'cctv' AND c.review_status <> 'below_threshold' AND r.request_id > %s
        ORDER BY r.request_id DESC, c.rank LIMIT %s""", (after, limit), pool=ro)
    for r in rows:
        r["frame_url"] = f"/api/match/{r['request_id']}/image"
    return {"items": _with_registrants(rows), "threshold": REVIEW_THRESHOLD}
