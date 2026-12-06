"""Load test for the Face Match API (F7, NF4: at least 20 queries per second).

Usage:
    python3 loadtest_match.py --api http://127.0.0.1:8000 --api-key KEY --images DIR
        [--concurrency 16] [--seconds 30] [--variants 200] [--same]

Sends POST /api/match requests from --concurrency threads for --seconds and reports
throughput, latency percentiles and errors. Each request is a full match: decode, face
detection, embedding, vector search, and the database writes for the request, candidates and
audit entry.

By default every request uses a different image (--variants slightly altered copies of the
images in DIR: crop, brightness, JPEG quality), so the API's image cache can't help: this is the
honest number. --same sends the same few images again and again to show the cached path.

Needs numpy and opencv to make the variants. Exit code 0 if throughput >= --target (default 20).
"""
import argparse
import json
import random
import ssl
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import cv2


def variants(folder, n, same):
    srcs = [cv2.imread(str(p)) for p in sorted(Path(folder).glob("*.jpg"))]
    srcs = [s for s in srcs if s is not None]
    if not srcs:
        raise SystemExit(f"no .jpg images in {folder}")
    if same:
        return [cv2.imencode(".jpg", s)[1].tobytes() for s in srcs]
    rnd = random.Random(1)
    out = []
    for i in range(n):
        img = srcs[i % len(srcs)]
        h, w = img.shape[:2]
        dx, dy = rnd.randint(0, w // 12), rnd.randint(0, h // 12)
        crop = img[dy:h - rnd.randint(0, h // 12), dx:w - rnd.randint(0, w // 12)]
        crop = cv2.convertScaleAbs(crop, alpha=rnd.uniform(0.85, 1.15), beta=rnd.randint(-15, 15))
        out.append(cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, rnd.randint(60, 92)])[1].tobytes())
    return out


def body(jpeg):
    b = uuid.uuid4().hex
    data = (f'--{b}\r\nContent-Disposition: form-data; name="source"\r\n\r\nphoto\r\n'
            f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="x.jpg"\r\n'
            f"Content-Type: image/jpeg\r\n\r\n").encode() + jpeg + f"\r\n--{b}--\r\n".encode()
    return data, f"multipart/form-data; boundary={b}"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--api-key", default="")
    ap.add_argument("--images", required=True, help="folder of .jpg face images")
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--seconds", type=float, default=30)
    ap.add_argument("--variants", type=int, default=200)
    ap.add_argument("--same", action="store_true", help="reuse the same images (shows the cache)")
    ap.add_argument("--target", type=float, default=20.0)
    ap.add_argument("--ca", help="CA certificate for an https API with a self-signed cert")
    ap.add_argument("--json", help="also write the results to this file")
    a = ap.parse_args(argv)

    imgs = variants(a.images, a.variants, a.same)
    ctx = ssl.create_default_context(cafile=a.ca) if a.ca else None
    url = a.api.rstrip("/") + "/api/match"
    lat, errors, lock = [], {}, threading.Lock()
    counter = iter(range(10 ** 9))
    stop_at = time.perf_counter() + a.seconds

    def worker():
        while time.perf_counter() < stop_at:
            i = next(counter)
            data, ctype = body(imgs[i % len(imgs)])
            req = urllib.request.Request(url, data=data, method="POST",
                                         headers={"Content-Type": ctype, **({"X-API-Key": a.api_key} if a.api_key else {})})
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
                    json.loads(r.read())
                with lock:
                    lat.append(time.perf_counter() - t0)
            except urllib.error.HTTPError as e:
                with lock:
                    errors[f"HTTP {e.code}"] = errors.get(f"HTTP {e.code}", 0) + 1
            except (urllib.error.URLError, OSError) as e:
                with lock:
                    errors[type(e).__name__] = errors.get(type(e).__name__, 0) + 1

    print(f"{a.concurrency} clients for {a.seconds:g}s against {url}, "
          f"{'same images (cached path)' if a.same else f'{len(imgs)} distinct images (no cache help)'}")
    t0 = time.perf_counter()
    threads = [threading.Thread(target=worker) for _ in range(a.concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    took = time.perf_counter() - t0
    ok = len(lat)
    qps = ok / took
    q = statistics.quantiles(lat, n=100) if ok >= 2 else [0] * 99
    res = {"requests_ok": ok, "errors": errors, "seconds": round(took, 1), "qps": round(qps, 1),
           "p50_ms": round(q[49] * 1000), "p95_ms": round(q[94] * 1000), "p99_ms": round(q[98] * 1000),
           "concurrency": a.concurrency, "distinct_images": not a.same, "target_qps": a.target}
    print(f"{ok} ok, {sum(errors.values())} errors {errors or ''}")
    print(f"throughput {qps:.1f} queries/s (target {a.target:g}): {'PASS' if qps >= a.target else 'FAIL'}")
    print(f"latency p50 {res['p50_ms']} ms, p95 {res['p95_ms']} ms, p99 {res['p99_ms']} ms")
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=2))
    return 0 if qps >= a.target and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
