"""Face matching tests (R7, NF1). Skipped when numpy/opencv or the models aren't installed:
    pip install -r facematch/requirements.txt && python3 models/download_models.py
Uses the AI-generated faces in demo/faces (not real people)."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    import cv2
    import numpy as np
    from facematch import engine as fe
    HAVE_CV = True
except ImportError:
    HAVE_CV = False

HAVE_MODELS = HAVE_CV and (fe.MODEL_DIR / fe.DETECTOR_FILE).exists() and (fe.MODEL_DIR / fe.RECOGNIZER_FILE).exists()
FACES = ROOT / "demo" / "faces"


@unittest.skipUnless(HAVE_CV, "numpy/opencv not installed")
class VectorStoreTest(unittest.TestCase):
    def unit(self, seed):
        v = np.random.default_rng(seed).standard_normal(fe.EMBEDDING_DIM).astype(np.float32)
        return v / np.linalg.norm(v)

    def test_search_orders_by_cosine(self):
        vecs = {f"9900000{i}": self.unit(i) for i in range(5)}
        store = fe.LocalVectorStore(lambda: ("v1", [(k, v.tolist()) for k, v in vecs.items()]), lambda: "v1")
        res = store.search(vecs["99000003"], k=3)
        self.assertEqual(res[0][0], "99000003")
        self.assertAlmostEqual(res[0][1], 1.0, places=5)
        self.assertEqual(len(res), 3)
        self.assertTrue(res[0][1] >= res[1][1] >= res[2][1])

    def test_reloads_when_version_changes(self):
        state = {"v": "1", "rows": [("A", self.unit(1).tolist())]}
        store = fe.LocalVectorStore(lambda: (state["v"], state["rows"]), lambda: state["v"], check_every=0)
        self.assertEqual(store.size(), 1)
        state["v"], state["rows"] = "2", state["rows"] + [("B", self.unit(2).tolist())]
        time.sleep(0.01)
        self.assertEqual(store.size(), 2)

    def test_empty_index(self):
        store = fe.LocalVectorStore(lambda: ("0", []), lambda: "0")
        self.assertEqual(store.search(self.unit(0)), [])

    def test_bad_image_rejected(self):
        with self.assertRaises(fe.ImageError):
            fe.decode_image(b"not an image")


@unittest.skipUnless(HAVE_MODELS, "face models not downloaded (python3 models/download_models.py)")
class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = fe.FaceEngine()
        cls.emb = {p.stem: cls.engine.embed(cv2.imread(str(p))) for p in sorted(FACES.glob("face*.jpg"))}

    def test_every_demo_face_found(self):
        self.assertGreaterEqual(len(self.emb), 6)
        for name, face in self.emb.items():
            self.assertIsNotNone(face, name)
            self.assertAlmostEqual(float(np.linalg.norm(face.embedding)), 1.0, places=4)

    def test_same_person_altered_scores_above_threshold(self):
        img = cv2.imread(str(FACES / "face2.jpg"))
        h, w = img.shape[:2]
        alt = cv2.convertScaleAbs(img[h // 12:, : w - w // 12], alpha=0.85, beta=10)
        alt = cv2.imdecode(cv2.imencode(".jpg", alt, [cv2.IMWRITE_JPEG_QUALITY, 50])[1], 1)
        score = float(self.engine.embed(alt).embedding @ self.emb["face2"].embedding)
        self.assertGreaterEqual(score, fe.REVIEW_THRESHOLD)

    def test_different_people_score_below_threshold(self):
        names = sorted(self.emb)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                s = float(self.emb[a].embedding @ self.emb[b].embedding)
                self.assertLess(s, fe.REVIEW_THRESHOLD, f"{a} vs {b} scored {s:.3f}")

    def test_no_face_in_blank_image(self):
        self.assertIsNone(self.engine.embed(np.full((300, 300, 3), 128, np.uint8)))


class RefreshHelpersTest(unittest.TestCase):
    def test_newest_zip_and_hash(self):
        import refresh
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(refresh.newest_zip(d))
            old, new = Path(d, "a.zip"), Path(d, "b.zip")
            old.write_bytes(b"old")
            new.write_bytes(b"new")
            os.utime(old, (1, 1))
            self.assertEqual(refresh.newest_zip(d), new)
            self.assertEqual(refresh.sha256(new), "11507a0e2f5e69d5dfa40a62a1bd7b6ee57e6bcd85c67c9b8431b36fff21c437")


if __name__ == "__main__":
    unittest.main()
