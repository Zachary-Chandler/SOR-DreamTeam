"""Face detection and embedding (F5, F6, F8) and the vector store behind the Face Match API.

Models (OpenCV Zoo, run locally on CPU; download with `python3 models/download_models.py`):
  - YuNet (face_detection_yunet_2023mar.onnx): finds faces and five landmarks.
  - SFace (face_recognition_sface_2021dec.onnx): turns an aligned face into a 128-number
    embedding. Two embeddings are compared by cosine similarity, -1..1; higher means more
    alike. See docs/FACE_MATCH.md for what the score means and how the threshold was set.

The vector store is an interface so the sponsor's Pinecone index can replace the local one:
LocalVectorStore keeps every embedding from facematch.face in memory and does an exact
cosine search with numpy (100k faces x 128 floats is ~50 MB; one search is a few ms).

Needs: numpy, opencv-python-headless (facematch/requirements.txt).
"""
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = Path(os.getenv("FACE_MODEL_DIR", ROOT / "models"))
DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"
MODEL_NAME = "yunet-2023mar+sface-2021dec"
EMBEDDING_DIM = 128

# Candidates at or above this score go to a human reviewer (R8). See docs/FACE_MATCH.md.
REVIEW_THRESHOLD = float(os.getenv("FACE_REVIEW_THRESHOLD", "0.50"))
MAX_SIDE = 640          # YuNet misses faces that fill a large frame; work at most this big
MIN_FACE_SCORE = 0.8    # detector confidence


class ImageError(ValueError):
    """The upload isn't a readable image."""


def decode_image(data):
    if not data:
        raise ImageError("empty image")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ImageError("not a readable image (JPEG, PNG, BMP or WebP expected)")
    return img


def encode_jpeg(img, quality=85):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return buf.tobytes() if ok else b""


class Face:
    """One detected face: box (x, y, w, h) in the working image, detector score, embedding."""
    __slots__ = ("box", "score", "embedding", "crop")

    def __init__(self, box, score, embedding, crop):
        self.box, self.score, self.embedding, self.crop = box, score, embedding, crop


class FaceEngine:
    """Thread-safe: each thread gets its own OpenCV detector and recognizer."""

    def __init__(self, model_dir=None):
        self.model_dir = Path(model_dir or MODEL_DIR)
        for f in (DETECTOR_FILE, RECOGNIZER_FILE):
            if not (self.model_dir / f).exists():
                raise FileNotFoundError(f"face model {self.model_dir / f} missing; run: python3 models/download_models.py")
        self._local = threading.local()

    def _nets(self):
        if not hasattr(self._local, "det"):
            self._local.det = cv2.FaceDetectorYN.create(str(self.model_dir / DETECTOR_FILE), "", (320, 320),
                                                        MIN_FACE_SCORE, 0.3, 5000)
            self._local.rec = cv2.FaceRecognizerSF.create(str(self.model_dir / RECOGNIZER_FILE), "")
        return self._local.det, self._local.rec

    def _detect(self, img):
        """(working image, Nx15 detections or None). Downscales big images; retries with a border
        because YuNet misses a face that fills the whole frame (common in ID photos)."""
        det, _rec = self._nets()
        scale = MAX_SIDE / max(img.shape[:2])
        if scale < 1:
            img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        for pad in (0.0, 0.3):
            p = int(max(img.shape[:2]) * pad)
            work = cv2.copyMakeBorder(img, p, p, p, p, cv2.BORDER_CONSTANT, value=0) if p else img
            h, w = work.shape[:2]
            det.setInputSize((w, h))
            _n, found = det.detect(work)
            if found is not None and len(found):
                return work, found
        return img, None

    def faces(self, img):
        """Every face in the image, largest first, each with its embedding."""
        work, found = self._detect(img)
        if found is None:
            return []
        _det, rec = self._nets()
        out = []
        for row in sorted(found, key=lambda r: r[2] * r[3], reverse=True):
            aligned = rec.alignCrop(work, row)
            vec = rec.feature(aligned).flatten().astype(np.float32)
            vec /= (np.linalg.norm(vec) or 1.0)
            out.append(Face(tuple(int(v) for v in row[:4]), float(row[14]), vec, aligned))
        return out

    def embed(self, img):
        """Embedding of the largest face, or None if there is no face. Used for registrant photos
        and for driver's licenses (F8), where the portrait is the largest face on the card."""
        found = self.faces(img)
        return found[0] if found else None


class VectorStore:
    """What the Face Match API needs from a vector database. A Pinecone version implements the
    same two methods (query the index with top_k; upsert from embed_faces.py)."""

    def search(self, vector, k=5):
        """[(dps_nbr, cosine score)], best first."""
        raise NotImplementedError

    def size(self):
        raise NotImplementedError


class LocalVectorStore(VectorStore):
    """Exact cosine search over facematch.face, held in memory.

    `loader()` returns (version, [(dps_nbr, embedding list)]); `version_fn()` returns a cheap
    version string. The index reloads when the version changes, checked at most every
    `check_every` seconds, so new embeddings appear without restarting the API.
    """

    def __init__(self, loader, version_fn, check_every=30):
        self.loader, self.version_fn, self.check_every = loader, version_fn, check_every
        self._lock = threading.Lock()
        self._version, self._checked = None, 0.0
        self._ids, self._matrix = [], np.zeros((0, EMBEDDING_DIM), np.float32)

    def _maybe_reload(self):
        now = time.monotonic()
        if now - self._checked < self.check_every and self._version is not None:
            return
        with self._lock:
            if now - self._checked < self.check_every and self._version is not None:
                return
            version = self.version_fn()
            if version != self._version:
                _v, rows = self.loader()
                ids = [r[0] for r in rows]
                matrix = np.array([r[1] for r in rows], np.float32).reshape(len(rows), EMBEDDING_DIM)
                self._ids, self._matrix, self._version = ids, matrix, version
            self._checked = now

    def reload(self):
        self._checked = 0.0
        self._version = None
        self._maybe_reload()

    def search(self, vector, k=5):
        self._maybe_reload()
        ids, matrix = self._ids, self._matrix
        if not ids:
            return []
        scores = matrix @ np.asarray(vector, np.float32)
        k = min(k, len(ids))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top])]
        return [(ids[i], float(scores[i])) for i in top]

    def size(self):
        self._maybe_reload()
        return len(self._ids)
