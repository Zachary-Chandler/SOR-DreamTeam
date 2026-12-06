"""Build face-matching demo inputs from demo/faces/ (AI-generated faces of people who don't exist).

Usage:
    python3 demo/make_demo_faces.py [output_dir]          # default data/demo/faces (gitignored)

Writes:
    photos/<dps_nbr>.jpg    "registrant photos" for fake people 99000020-99000024 (face1-5), for
                            embed_faces.py --photo-dir
    probe_photo.jpg         face2 re-photographed: cropped, tilted, darker, low-quality JPEG
    probe_license.jpg       a SAMPLE card (not any real ID design) with face3's photo on it (F8)
    cctv/frame_*.jpg        a "camera" scene with face4 small in the frame, plus empty frames (F10)
    probe_stranger.jpg      face6, who is in nobody's record (must not match)

Needs numpy and opencv (facematch/requirements.txt).
"""
import sys
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
ENROLLED = {f"9900002{i}": f"face{i + 1}.jpg" for i in range(5)}   # 99000020..24 -> face1..face5
PROBE_DPS = {"photo": "99000021", "license": "99000022", "cctv": "99000023"}


def face(name):
    img = cv2.imread(str(HERE / "faces" / name))
    if img is None:
        raise SystemExit(f"missing demo/faces/{name}")
    return img


def rephotograph(img):
    h, w = img.shape[:2]
    c = img[int(h * .06):int(h * .96), int(w * .04):int(w * .92)]
    m = cv2.getRotationMatrix2D((c.shape[1] / 2, c.shape[0] / 2), 7, 1)
    c = cv2.warpAffine(c, m, (c.shape[1], c.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    c = cv2.convertScaleAbs(c, alpha=0.85, beta=-12)
    c = cv2.resize(c, (260, 260))
    return cv2.imdecode(cv2.imencode(".jpg", c, [cv2.IMWRITE_JPEG_QUALITY, 45])[1], cv2.IMREAD_COLOR)


def license_card(portrait):
    card = np.full((540, 860, 3), (236, 226, 214), np.uint8)
    cv2.rectangle(card, (0, 0), (860, 80), (120, 70, 40), -1)
    cv2.putText(card, "SAMPLE CARD - NOT A REAL ID", (30, 55), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (255, 255, 255), 3)
    card[120:440, 40:300] = cv2.resize(portrait, (260, 320))
    for i, line in enumerate(["NAME  DEMO, PERSON", "DOB   01/01/1980", "NO.   00000000", "CLASS SAMPLE"]):
        cv2.putText(card, line, (340, 170 + 60 * i), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (40, 40, 40), 2)
    # Photographed at an angle on a table.
    src = np.float32([[0, 0], [860, 0], [860, 540], [0, 540]])
    dst = np.float32([[60, 40], [930, 90], [900, 640], [30, 580]])
    out = cv2.warpPerspective(card, cv2.getPerspectiveTransform(src, dst), (980, 700),
                              borderValue=(70, 60, 55))
    return cv2.imdecode(cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 80])[1], cv2.IMREAD_COLOR)


def cctv_frames(person):
    rnd = np.random.default_rng(7)
    scene = np.full((720, 1280, 3), (90, 95, 100), np.uint8)
    cv2.rectangle(scene, (0, 520), (1280, 720), (60, 60, 60), -1)          # floor
    cv2.rectangle(scene, (900, 120), (1150, 520), (40, 50, 70), -1)        # doorway
    frames = []
    for k in range(4):
        f = scene.copy()
        f = cv2.add(f, rnd.integers(0, 12, f.shape, dtype=np.uint8))      # sensor noise
        if k in (1, 2):  # the person walks through in frames 1 and 2
            p = cv2.resize(person, (200, 200))
            x = 300 + 250 * k
            f[220:420, x:x + 200] = p
        cv2.putText(f, f"CAM-LOBBY  2026-12-06 10:00:0{k}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
        frames.append(f)
    return frames


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "data" / "demo" / "faces"
    (out / "photos").mkdir(parents=True, exist_ok=True)
    (out / "cctv").mkdir(exist_ok=True)
    for dps, name in ENROLLED.items():
        cv2.imwrite(str(out / "photos" / f"{dps}.jpg"), face(name))
    cv2.imwrite(str(out / "probe_photo.jpg"), rephotograph(face("face2.jpg")))
    cv2.imwrite(str(out / "probe_license.jpg"), license_card(face("face3.jpg")))
    for k, f in enumerate(cctv_frames(face("face4.jpg"))):
        cv2.imwrite(str(out / "cctv" / f"frame_{k}.jpg"), f, [cv2.IMWRITE_JPEG_QUALITY, 80])
    cv2.imwrite(str(out / "probe_stranger.jpg"), face("face6.jpg"))
    print(f"wrote {out}: {len(ENROLLED)} registrant photos, 3 probes, 4 CCTV frames")


if __name__ == "__main__":
    main()
