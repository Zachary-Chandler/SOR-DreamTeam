"""Download the two face models used by facematch/engine.py into this folder (about 39 MB).

    python3 models/download_models.py

Both come from the OpenCV Zoo (https://github.com/opencv/opencv_zoo) and are checked
against the SHA-256 below. The .onnx files are gitignored; every machine downloads its own.
Standard library only.
"""
import hashlib
import sys
import urllib.request
from pathlib import Path

BASE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        "face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "face_recognition_sface_2021dec.onnx": (
        "face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    here = Path(__file__).resolve().parent
    ok = True
    for name, (path, digest) in MODELS.items():
        dest = here / name
        if dest.exists() and sha256(dest) == digest:
            print(f"ok      {name} (already downloaded)")
            continue
        print(f"fetch   {name} ...", flush=True)
        tmp = dest.with_suffix(".part")
        urllib.request.urlretrieve(BASE + path, tmp)
        if sha256(tmp) != digest:
            tmp.unlink()
            print(f"ERROR   {name}: checksum mismatch, not saved")
            ok = False
            continue
        tmp.replace(dest)
        print(f"ok      {name}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
