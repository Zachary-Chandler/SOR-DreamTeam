"""CCTV monitoring client, proof of concept (F10, R9).

Usage:
    python3 cctv_client.py --source 0 --camera LOBBY                    # first webcam
    python3 cctv_client.py --source rtsp://cam/stream --camera GATE     # IP camera
    python3 cctv_client.py --source clip.mp4 --camera TEST              # a video file
    python3 cctv_client.py --source DIR --camera TEST                   # a folder of frames (JPEG/PNG)
      [--api https://host:8443] [--api-key KEY] [--every 1.0] [--cooldown 30] [--max-frames N] [--ca cert.pem]

It samples a frame every --every seconds, looks for faces locally (so frames with nobody in
them never leave the camera site), and sends frames with a face to the Face Match API as a
`cctv` request. Candidates at or above the threshold become alerts: they show on the
dashboard's Alerts tab with the frame, the registrant and the score, and go to the reviewer
queue. An alert is only a *confirmed* match once a reviewer confirms it (R8). After an alert,
that camera waits --cooldown seconds before sending again, so one person walking past doesn't
flood the queue.

Needs numpy and opencv (facematch/requirements.txt) and the face models.
"""
import argparse
import json
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import cv2

from facematch.engine import FaceEngine, encode_jpeg


def frames(source, every):
    """Yield (timestamp, frame) from a webcam index, stream/video URL or file, or image folder."""
    path = Path(source)
    if path.is_dir():
        for f in sorted(p for p in path.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")):
            img = cv2.imread(str(f))
            if img is not None:
                yield time.time(), img
        return
    cap = cv2.VideoCapture(int(source) if source.isdigit() else source)
    if not cap.isOpened():
        raise SystemExit(f"cannot open video source {source!r}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 0
    live = source.isdigit() or "://" in source
    step = max(1, int(round(fps * every))) if fps and not live else 1
    last, n = 0.0, 0
    try:
        while True:
            ok, img = cap.read()
            if not ok:
                return
            n += 1
            if live:
                now = time.time()
                if now - last < every:
                    continue
                last = now
            elif (n - 1) % step:
                continue
            yield time.time(), img
    finally:
        cap.release()


def post_frame(api, key, camera, jpeg, context):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in (("source", "cctv"), ("camera", camera)):
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="frame.jpg"\r\n'
                 f"Content-Type: image/jpeg\r\n\r\n".encode() + jpeg + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(api.rstrip("/") + "/api/match", data=b"".join(parts), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                          **({"X-API-Key": key} if key else {})})
    with urllib.request.urlopen(req, timeout=30, context=context) as r:
        return json.loads(r.read())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", required=True, help="webcam index, video file, stream URL, or folder of frames")
    ap.add_argument("--camera", required=True, help="camera name shown on alerts")
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--every", type=float, default=1.0, help="seconds between sampled frames")
    ap.add_argument("--cooldown", type=float, default=30.0, help="seconds to wait after an alert")
    ap.add_argument("--max-frames", type=int, default=0, help="stop after this many sampled frames (0 = run on)")
    ap.add_argument("--ca", help="CA certificate to trust for an https API with a self-signed cert")
    a = ap.parse_args(argv)

    context = ssl.create_default_context(cafile=a.ca) if a.ca else None
    engine = FaceEngine()
    sampled = sent = alerts = 0
    quiet_until = 0.0
    for ts, img in frames(a.source, a.every):
        sampled += 1
        if a.max_frames and sampled > a.max_frames:
            break
        if ts < quiet_until:
            continue
        faces = engine.faces(img)
        if not faces:
            continue
        sent += 1
        try:
            res = post_frame(a.api, a.api_key, a.camera, encode_jpeg(img, 85), context)
        except urllib.error.HTTPError as e:
            print(f"[{a.camera}] API error {e.code}: {e.read()[:200]!r}")
            continue
        except (urllib.error.URLError, OSError) as e:
            print(f"[{a.camera}] cannot reach the API: {e}")
            time.sleep(min(a.every * 5, 10))
            continue
        hits = [c for c in res["candidates"] if c["needs_review"]]
        if not hits:
            print(f"[{a.camera}] {len(faces)} face(s), no registrant above {res['threshold']:.2f} "
                  f"(request {res['request_id']})")
            continue
        alerts += 1
        quiet_until = ts + a.cooldown
        for c in hits:
            print(f"[{a.camera}] ALERT possible match: {c['name'] or '?'} (DPS {c['dps_nbr']}) score {c['score']:.2f}"
                  f" - pending reviewer confirmation (request {res['request_id']}, candidate {c['candidate_id']})")
    print(f"[{a.camera}] done: {sampled} frames sampled, {sent} sent, {alerts} alert(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
