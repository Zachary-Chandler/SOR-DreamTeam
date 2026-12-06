# Face Match

How the photo, license and CCTV matching works (R7, R8, R9), what the score means (NF1), how
fair it is across groups (NF2), and how fast it is (F7, NF4).

**A score is never an identification.** Every candidate at or above the threshold goes to a
trained reviewer (R8). Only a reviewer's *confirmed* decision counts as a match, and the decision
and the reviewer's name are logged.

## Pieces

| Piece | What it does |
| --- | --- |
| `models/download_models.py` | Downloads the two open-source models (OpenCV Zoo, Apache-2.0 / MIT) into `models/`, checking their SHA-256. About 40 MB. |
| `facematch/engine.py` | Face detection (YuNet), alignment, and a 128-number embedding per face (SFace). The `VectorStore` interface and the local in-memory index. |
| `embed_faces.py` | Builds the index: fetches each registrant's DPS photo, embeds the face, stores it in `facematch.face`. Only new or changed photos are processed. Photos with no face are flagged `no_face`; photos that won't download are flagged `fetch_failed`. Run by `refresh.py --embed`. |
| `POST /api/match` | Takes a photo, a driver's license photo (F8) or a CCTV frame (F10). Returns the closest registrants with scores, and queues those at or above the threshold for review. |
| `GET /api/review/queue`, `POST /api/review/{id}` | The reviewer's queue: confirm or reject each candidate (reviewer role, R8). |
| `cctv_client.py` | Watches a webcam, IP camera, video file or folder of frames, sends frames with a face to the API, and prints an alert for each candidate (R9). `GET /api/alerts` and the dashboard's CCTV tab show the frame, the registrant and the score. |
| `evaluate_matching.py` | Accuracy and fairness report (NF1, NF2). See below. |
| `loadtest_match.py` | Load test (NF4). See below. |

Setup: `pip install -r facematch/requirements.txt && python3 models/download_models.py`, then
`python3 embed_faces.py` (fetches about 108,000 photos from DPS the first time; later runs only
fetch new ones). Without the models, the rest of the API still works and `/api/match` returns 503.

## What the score means (NF1)

The score is the **cosine similarity** between two face embeddings: how close the submitted face
and the registrant's DPS photo are in the model's 128-dimension "face space". It runs from -1 to 1.
In practice:

| Score | Meaning |
| --- | --- |
| 0.80 and up | Almost always the same person: the same photo cropped, re-lit or re-compressed, or a very similar photo. |
| 0.50 to 0.80 | Possibly the same person (a different photo, age, angle or camera). **Needs review.** |
| below 0.50 | Treated as a different person. Not sent for review; shown as "below threshold" for context. |

It is **not** a probability. A 0.70 does not mean "70% likely". How often a given score is
wrong depends on photo quality and who is in the index, which is what `evaluate_matching.py`
measures on the real data.

**The threshold is 0.50** (`FACE_REVIEW_THRESHOLD`). We chose it from these measurements on
AI-generated test faces (`demo/faces`, `tests/test_facematch.py`):

- the same face after cropping, tilting, re-lighting and heavy JPEG compression: 0.83 to 0.94;
- the same face printed on a sample license card and photographed: 0.92;
- the same face in a small, low-resolution CCTV frame: 0.93 to 0.95;
- different people: at most 0.38.

The model's authors recommend 0.363 for "same person" on the LFW benchmark. We set it higher so
reviewers see fewer wrong candidates. The trade-off is that a real match from a poor photo can
score below it and be missed. Raise the threshold to cut reviewer workload; lower it to miss
less. Rerun `evaluate_matching.py` after any change.

**What a reviewer sees:** the submitted image next to the registrant's DPS photo, the score as a
number and a bar, who submitted it and when, and Confirm / Reject buttons with a reason box. A
reviewer cannot review their own submission.

## Fairness across groups (NF2)

```
python3 evaluate_matching.py [connection] --photo-dir DIR   # writes docs/FACE_MATCH_EVALUATION.md
```

For each sex × race group, as DPS records them, the report gives:

- **False match rate (FMR):** how often two *different* registrants in the same group score at
  or above the threshold. Comparing within a group is the hard case: those are the people most
  likely to be confused with each other.
- **False non-match rate (FNMR, proxy):** how often the *same* person scores below the threshold
  when their photo is altered (crop, tilt, lighting, compression). DPS publishes one photo per
  person, so this is a stand-in for a real second photo.

A group is flagged as a **significant disparity** when its rate is more than twice the overall rate,
and the report's "Disclosure" section lists each one. Groups with fewer than 20 people are reported
as too small to measure. Published research shows that face recognition models, including this
kind, often have higher false match rates for some groups. **Run the report on the full index
before relying on matches, and give the disclosure to the people who use the results.**

We have run it only on the fake demo data (5 faces), which is too small to show disparities. It has
**not** yet been run on the real DPS photos; that needs `embed_faces.py` against DPS first.

## Speed (F7, NF4)

```
python3 loadtest_match.py --api http://127.0.0.1:8000 --api-key KEY --images demo/faces --seconds 30
```

Measured on a 10-core Apple Silicon laptop, API with `--workers 4`, 16 concurrent clients, every
request a different image (so the cache doesn't help), and 108,005 faces in the index (real index
size, synthetic vectors):

| Throughput | p50 | p95 | p99 | Errors |
| --- | --- | --- | --- | --- |
| 237 to 360 matches/s | 43 ms | 63 ms | 81 to 95 ms | 0 |

The requirement is 20 per second. How it scales:

- **Worker processes.** `uvicorn --workers N` (Docker: `API_WORKERS`, default 4) runs N copies. Each
  has its own model and index, so matches run in parallel on all cores.
- **Load balancing.** Behind the Caddy proxy (`docker compose --profile https up`), requests are spread
  across API containers with `least_conn`, so `docker compose up --scale api=3` adds capacity.
- **Caching.** Each worker keeps the last 512 embeddings by image SHA-256, so the same frame or photo
  sent again skips detection. Registry searches use the database's indexes.
- **Index size.** The local index is an exact search over every face, which takes a few milliseconds
  at 108,000 faces. For millions, use a vector database (below).

## Swapping the vector store (Pinecone, etc.)

`facematch.engine.VectorStore` has two methods, `search(vector, k)` and `size()`. The API uses
`LocalVectorStore`, which holds `facematch.face` in memory and reloads it when `embed_faces.py`
changes it. To use Pinecone (or pgvector, OpenSearch, SageMaker endpoints):

1. Write a class with the same two methods that queries the index.
2. Have `embed_faces.py` upsert each `ok` embedding into the index, and delete pruned ones.
3. Make `apply_removals.py` delete removed people from that index too. Their rows in
   `facematch.face` are already deleted; this is a legal requirement (see `docs/database/REMOVALS.md`).
4. Construct it in `api/matching.py` instead of `LocalVectorStore`.

Not done yet. The local store was enough for the requirement, keeps the data on our own
machines, and costs nothing.

## Privacy

- Submitted images are stored downscaled (at most 800 px) in `facematch.request` so a reviewer can
  compare them. Only analysts, reviewers and admins can see them, and every view is logged
  (`view_image`).
- Removal notices delete the person's face embedding and match candidates (`apply_removals.py`).
- The demo faces in `demo/faces` are AI-generated (thispersondoesnotexist.com), not real people.
