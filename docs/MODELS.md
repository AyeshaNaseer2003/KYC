# KYC Sentinel: AI models

Every model runs locally on the CPU through ONNX Runtime, OpenCV or PaddlePaddle. **No image ever leaves the server.** Watchlist screening also runs locally by default; only the optional OpenSanctions provider sends data to a third party (the name and date of birth, never an image; see §6). Each slot has a fallback, so the service runs with whatever is installed. `GET /api/v1/health` reports what is loaded.

| Task | Engine (`auto` order) | File | Install |
|---|---|---|---|
| ID card detection | 1. YOLO (Ultralytics) | `models/id_card_yolo.pt` | `pip install -r requirements-ml.txt`, then train (see below) |
| | 2. OpenCV contours | none | built in |
| OCR | 1. PaddleOCR | downloaded by paddleocr | `requirements-ml.txt` |
| | 2. RapidOCR (PaddleOCR models in ONNX format) | bundled in the wheel | `requirements.txt` (default) |
| Face detection | 1. YuNet | `models/face_detection_yunet_2023mar.onnx` | `python scripts/download_models.py` |
| | 2. Haar cascade | from OpenCV, if the build includes it | built in (not in OpenCV 5) |
| Face recognition | 1. ArcFace R50 (InsightFace `w600k_r50`) | `models/w600k_r50.onnx` | `python scripts/download_models.py --arcface` |
| | 2. SFace | `models/face_recognition_sface_2021dec.onnx` | `python scripts/download_models.py` |
| Liveness (anti-spoofing) | 1. MiniFASNetV2-SE | `models/face_antispoof_minifasnet_v2se.onnx` | `python scripts/download_models.py` |
| | 2. none: the optional liveness check is unavailable | none | |
| Watchlist screening | 1. Local OFAC SDN + UN list | `data/watchlists/watchlist.json` | `python scripts/download_watchlists.py` |
| | 2. OpenSanctions hosted API (optional, licensed) | none | `SCREENING_PROVIDER=opensanctions` and `OPENSANCTIONS_API_KEY` |

Pin an engine with `CARD_DETECTOR`, `OCR_ENGINE`, `FACE_ENGINE`, `LIVENESS_ENGINE` or `SCREENING_PROVIDER`. Model file names can be overridden (`YOLO_WEIGHTS`, `YUNET_MODEL`, `ARCFACE_MODEL`, `SFACE_MODEL`, `LIVENESS_MODEL`), and `MODELS_DIR` points to the folder.

---

## 1. ID card detection

### OpenCV contour detector (default)
[backend/app/vision/card_detector.py](../backend/app/vision/card_detector.py)

1. Downscale → grayscale → Gaussian blur → Canny edges (several thresholds) → dilate → external contours.
2. For each large contour, approximate a polygon. A quadrilateral covering 12–92 % of the frame with an aspect ratio of 1.25–2.0 is a candidate. If no polygon fits, `minAreaRect` is the fallback.
3. Order the corners and warp the card to **1000 × 631** (ID-1, 85.6 × 54 mm).

Confidence = 0.55 + 0.30 × (how close the aspect ratio is to 1.586) + 0.15 × (how much of the frame the card covers). If nothing qualifies, the full frame is used and `card_detected = false`. The pipeline continues, and the reviewer sees the flag.

**Strengths:** no model, fast, and robust on a plain background. **Weaknesses:** cluttered or same-coloured backgrounds, and cards held in a hand covering the edges.

### YOLO detector (optional upgrade)

`YoloCardDetector` loads any Ultralytics model, with standard boxes or oriented boxes (OBB). The detected region is then refined with the contour method, so the perspective is still corrected.

Training:

```bash
pip install -r requirements-ml.txt
python scripts/train_yolo.py --data datasets/id_cards/data.yaml --epochs 60          # boxes
python scripts/train_yolo.py --data datasets/id_cards/data.yaml --obb                # oriented boxes
# best weights are copied to models/id_card_yolo.pt and picked up automatically
```

Suggested data: MIDV-500 and MIDV-2020 (synthetic identity documents photographed in the wild), plus your own specimen cards. Check each dataset's licence; MIDV is for research.

## 2. OCR and extraction

| Engine | Notes |
|---|---|
| **RapidOCR** (default) | PaddleOCR's detection and recognition models converted to ONNX. Installs everywhere with pip and needs no PaddlePaddle. It sometimes drops the spaces between words and misses isolated single characters. |
| **PaddleOCR** | Better accuracy on dense and multilingual text. Both the 2.x and 3.x APIs are supported. Wheels for paddlepaddle lag behind new Python versions; use Python 3.11 or 3.12. |

Extraction is model-agnostic ([backend/app/extraction/](../backend/app/extraction/)):

- **Layout-aware labels.** OCR boxes are grouped into rows by their vertical overlap. A label takes the nearest value to its right on the same row, or the first value below it in the same column. This copes with two-column layouts such as "Date of Issue | Date of Expiry".
- **MRZ** (ICAO 9303). TD1 (3 × 30) and TD3 (2 × 44) are supported. Stray spaces and OCR variants of the filler character (`«`, `‹`) are normalised, and missing fillers are tolerated. The 7-3-1 check digits are verified for the document number, birth date, expiry date and the composite. A valid MRZ also restores the spacing in names that OCR merged.
- **ID formats:** PK-CNIC (`#####-#######-#`), IN-AADHAAR (12 digits), AE-EMIRATES-ID (`784-####-#######-#`). Add more in `id_formats.py`.

## 3. Face detection: YuNet

- Source: OpenCV Zoo, `face_detection_yunet_2023mar.onnx` (about 0.2 MB). Licence: **MIT**.
- Runs through `cv2.FaceDetectorYN`. Returns boxes plus **5 landmarks** (both eyes, the nose tip and the mouth corners), which are needed for alignment.
- Score threshold 0.6, with the input size set per image.

## 4. Face recognition

Both models produce embeddings that are compared by cosine similarity. Faces are aligned first: a similarity transform maps the 5 landmarks onto the standard ArcFace 112 × 112 template.

| | **ArcFace R50** (`w600k_r50`) | **SFace** (`2021dec`) |
|---|---|---|
| Source | InsightFace `buffalo_l` pack, trained on WebFace600K | OpenCV Zoo |
| Size | about 166 MB | about 39 MB |
| Embedding | 512-d | 128-d |
| Match threshold (cos ≥) | **0.35** | **0.363** (the value OpenCV publishes) |
| Mismatch threshold (cos <) | 0.15 | 0.20 |
| Between the two | "weak match": manual review | "weak match": manual review |
| Licence | **Non-commercial research only** | **Apache-2.0** |

ArcFace is more accurate, especially across ages and image qualities, but its weights **cannot be used commercially** without a licence from InsightFace. SFace is the default, so the project ships with commercially usable models only.

### Calibrating the thresholds for your population

The thresholds above come from the models' published calibrations on public benchmarks. Before going live, measure them on your own data:

1. Collect pairs of a document portrait and a selfie: genuine pairs (same person) and impostor pairs (different people). Aim for thousands, spread across age, gender and skin tone.
2. Compute the cosine similarity for every pair with the production pipeline, which uses the same alignment and the same crops.
3. Plot the false match rate (FMR) and false non-match rate (FNMR) against the threshold. Choose the **match threshold** at your target FMR (for example 0.1 %) and the **mismatch threshold** at an FNMR you accept as automatic rejections. The band between them goes to manual review.
4. Report the error rates **per demographic group**, and adjust if one group is disadvantaged.

The thresholds live on the embedder classes in [backend/app/vision/face.py](../backend/app/vision/face.py).

## 5. Liveness: MiniFASNetV2-SE (passive anti-spoofing)

[backend/app/vision/liveness.py](../backend/app/vision/liveness.py), [backend/app/agents/liveness_agent.py](../backend/app/agents/liveness_agent.py)

Liveness is an **optional check, run on request** after the main verification (`POST /verifications/{id}/checks/liveness`). It is not part of the main pipeline. In the console, the case page's Liveness card captures **3 frames, 250 ms apart, from the live camera** (there is no upload option) and sends them to the server; the API accepts 1 to 5 frames (`MAX_LIVENESS_FRAMES`). No head turn or other gesture is needed. An earlier active check, in which the user turned their head for the camera, was removed because it made verification slow.

The check answers two questions:

1. **Presentation attack.** The model looks at the texture around the face in each frame and tells a live capture from a **recapture**, meaning a printed photo or a phone or monitor screen held up to the camera. The **median** of the per-frame scores is compared with the threshold, so one blurred frame does not decide.
2. **Same person.** The face in the best frame (the largest face) is embedded with the face-recognition model and compared with the embedding stored for the case (the selfie's, or the ID portrait's when the case has no matched selfie, for example a document-only case; the detail then names the "photo on the ID"). This stops someone else from stepping in front of the camera for the check.

| | |
|---|---|
| Model | MiniFASNetV2-SE, INT8-quantised ONNX, about 0.6 MB |
| Source | [facenox/face-antispoof-onnx](https://github.com/facenox/face-antispoof-onnx) (`models/best_model_quantized.onnx`). `download_models.py` pins commit `2f8dd93` and verifies the file's SHA-256 before saving it. |
| Training data | CelebA-Spoof. The authors report 98.2 % accuracy on it. |
| Licence | **Apache-2.0** |
| Input | A square crop of 1.5 × the larger side of the YuNet face box, centred on the face, with edges padded by reflection; letterboxed to 128 × 128 (aspect ratio kept, reflect padding); RGB scaled to 0–1, CHW |
| Output | Two logits `[real, spoof]`. P(live) = sigmoid(real − spoof). |
| Threshold | `LIVENESS_THRESHOLD`, default **0.5**, applied to the median over the frames |
| Identity thresholds | The face model's own: for SFace, same person at cosine ≥ 0.363, different person below 0.20 (ArcFace: 0.35 and 0.15) |
| Speed | About 555 ms server-side for a 3-frame check, including face detection, embedding and the re-evaluation of the case |

| Result | When | Effect |
|---|---|---|
| `passed: true` | Median P(live) ≥ threshold | none |
| `passed: false` | Median P(live) < threshold | `LIVENESS_FAILED` (high): manual review |
| `passed: null` | No usable face in any frame (none found, or smaller than 64 px), or the model raised an error | none: never counted against the person |
| `same_person: true` | Similarity ≥ match threshold | none |
| `same_person: false` | Similarity < mismatch threshold | `LIVENESS_DIFFERENT_PERSON` (**critical**): rejection |
| `same_person: null`, with `face_similarity` | Similarity between the two thresholds | `LIVENESS_IDENTITY_UNCONFIRMED` (high): manual review |
| `same_person: null`, no `face_similarity` | No stored face to compare with | none |

The result also records `score` (the median), `frames_evaluated`, `face_similarity`, `model` and `checked_at`. When no model is installed the check cannot be started: the endpoint returns `409 check_unavailable` and the console disables the card.

**Measured results.** On the 18 real selfies stored during development, 17 scored as live. One dim, low-quality webcam selfie scored as a spoof, which is why a failed check only sends the case to a reviewer. A live 3-frame check on the real models scored 0.99, with a face similarity of 0.79 to the stored selfie. The detection rate on attacks has not been measured on our own captures; the 98.2 % figure is the authors' result on CelebA-Spoof.

**What it detects, and what it does not:**

- It detects recaptures: a printed photo, or a photo or video shown on a phone or monitor screen and held up to the camera.
- It catches a different person taking the check, through the face comparison.
- It does **not** detect a 3D mask, or a deepfake or static image injected through a virtual camera. Frames sent directly to the API are whatever the caller sends: the server cannot tell that they came from a camera.
- It only protects a case when it is run. The main verification accepts an uploaded selfie and does not check liveness.
- Very dark or blurred frames score lower, so they are more likely to go to review.
- It is **not certified** to ISO/IEC 30107-3.

To tune the threshold, collect live captures and recaptures from your own devices and lighting, plot the share of each that fails against the threshold, and choose the point where the review rate for genuine people is acceptable. Raising the threshold catches more recaptures and sends more genuine people to review.

## 6. Watchlist screening

[backend/app/screening/](../backend/app/screening/), [backend/app/agents/screening_agent.py](../backend/app/agents/screening_agent.py)

Sanctions screening is an **optional check, run on request** after the main verification (`POST /verifications/{id}/checks/screening`, or the **Run sanctions check** button on the case page). The screening agent checks the full name and date of birth that the document agent read against sanctions lists; OCR is not re-run. It is not a neural model: it is a name matcher over official lists, or a call to a hosted matching API.

### 6.1 Sources

| Source | Content | Terms | How it is enabled |
|---|---|---|---|
| **OFAC SDN list** (US Treasury) | `SDN.CSV` plus the `ALT.CSV` aliases; individuals only, about 7,600 | Official public data, free to use | `python scripts/download_watchlists.py` |
| **UN Security Council Consolidated List** | XML; individuals only, about 730. Aliases of "Low" quality (vague nicknames) are skipped. | Official public data, free to use | the same script |
| **OpenSanctions** (optional) | Hosted match API: PEPs plus many more sanctions lists and watchlists | Data licensed **CC BY-NC 4.0**: business use needs their commercial licence or a paid API plan ([licensing](https://www.opensanctions.org/licensing/)) | `SCREENING_PROVIDER=opensanctions` and `OPENSANCTIONS_API_KEY` |

`download_watchlists.py` writes `backend/data/watchlists/watchlist.json`, which is not committed to the repository. The lists change several times a week, so re-run the script daily in production and restart the backend afterwards: the file is loaded once per process.

**PEP screening is only available through OpenSanctions.** The free local lists contain sanctioned individuals only. The OpenSanctions provider also sends the customer's name and date of birth to a third party on every check; record this in your privacy notice and data-processing agreement. It keeps only the results the API marks as a match, drops those whose listed date of birth contradicts the document, and times out after `SCREENING_TIMEOUT_SECONDS` (8 s). `OPENSANCTIONS_DATASET` selects the dataset (`default`).

`SCREENING_PROVIDER` selects the provider:

| Value | Behaviour |
|---|---|
| `auto` (default) | The local list when `watchlist.json` exists; otherwise screening is off |
| `local` | The local list. If the file is missing, the check is unavailable. |
| `opensanctions` | The hosted API. Without an API key the check is unavailable. |
| `none` | Off |

When screening is off or unavailable, the check cannot be started: the endpoint returns `409 check_unavailable`, `/health` reports `watchlist_screening` as unavailable with the reason, and the console disables the Sanctions card.

### 6.2 Matching (local list)

[backend/app/screening/watchlist.py](../backend/app/screening/watchlist.py) uses RapidFuzz. Matching is deliberately conservative, because every hit sends a genuine customer to manual review:

1. **Normalisation.** Accents are folded, punctuation becomes a space and the text is upper-cased, so `AL-ZAWAHIRI, Ayman` becomes `AL ZAWAHIRI AYMAN`. Non-Latin scripts are dropped.
2. **Word pairing.** The words of the two names are paired in any order, because documents and lists order names differently. Every word must resemble its partner: one misread letter, or at least 0.80 similarity for longer words. So MARY HUSSAIN never matches OMAR HUSSAIN.
3. **Full name.** A match needs a paired similarity of at least `SCREENING_MATCH_THRESHOLD` (0.90).
4. **OCR-merged or split names** are compared whole. Compared with the spaces removed they must be at least 0.95 similar, with no allowance for a confirmed date of birth.
5. **Weaker evidence** (a name up to 0.05 below the threshold, or a partial name such as one with a missing middle name) counts only when the date of birth confirms it.
6. **Date of birth.** A candidate whose listed date of birth contradicts the document's is dropped. Exact dates, months, years, `circa` years (± 1 year) and ranges are understood.
7. Names shorter than 5 letters are not screened; they match far too many entries.

At most 10 matches are returned, those confirmed by the date of birth first.

**Measured on the real OFAC and UN data:**

| Measure | Result |
|---|---|
| Recall, names as listed or with the words reordered (300 listed people) | 100 % |
| Recall, OCR-merged names with the spaces removed (300 listed people) | 99 % |
| Recall, one misread letter (300 listed people) | 98 % |
| False-positive rate, 2,000 synthetic common names with a date of birth | 0.15 % |
| False-positive rate, the same names without a date of birth | 1.65 % |
| Time per search | about 20–100 ms; a whole screening check, including the re-evaluation of the case, took about 160 ms |

### 6.3 Outcomes

| `screening.status` | When | Effect |
|---|---|---|
| `clear` | Screened, no match | none |
| `potential_match` | One or more matches | `SANCTIONS_MATCH`, `PEP_MATCH` or `WATCHLIST_MATCH` (high): **manual review, never an automatic rejection**. A similar name is a lead for a compliance officer, not a finding. |
| `not_screened` | No name was read from the document | none |
| `error` | The provider failed during the check (API down or timed out, unreadable watchlist file) | manual review: "Watchlist screening could not be completed" |

Screening results are never part of the receipt or the progress view (no tipping-off); they are returned only to signed-in console users and API-key clients. Reviewers see the matched entries on the case page. On the real OFAC and UN data, a specimen card in the name NASSER MUTHANA (date of birth 14.08.1994) gives a potential match with the OFAC SDN entry "MUTHANA, Nasser" (listed born 1993 to 1995).

## 7. Limitations

The face match checks that the selfie shows the same person as the ID portrait. The optional liveness check catches the common recapture attacks when it is run, but it is not a complete defence against presentation attacks.

| Attack | Stopped? |
|---|---|
| An impostor's selfie with a stolen ID | **Yes.** The face match fails, which raises `FACE_MISMATCH`. |
| A printed photo of the card holder, or a phone or monitor screen showing them, held up to the camera during the liveness check | **Usually.** The check fails, which raises `LIVENESS_FAILED` and sends the case to manual review. It is not certified, so some recaptures can pass. |
| Someone other than the card holder taking the liveness check | **Yes**, when the face is clearly different: `LIVENESS_DIFFERENT_PERSON` rejects the case. A weak match raises `LIVENESS_IDENTITY_UNCONFIRMED` (review). |
| Any presentation attack when the liveness check is not run | **No.** The main verification does not check liveness, and the selfie can be uploaded. |
| A static image or deepfake injected through a virtual camera, or frames sent directly to the API | **No.** |
| A 3D silicone mask | **No.** |

For regulated onboarding, run the liveness check on every case and add a certified presentation-attack-detection (PAD) model (ISO/IEC 30107-3) and injection-attack detection, either self-hosted or from a vendor SDK. A certified model can replace MiniFASNet behind the `LivenessDetector` interface, or run as another optional check (see [AGENTS.md §8](AGENTS.md#8-extending-the-pipeline)).

## 8. Hardware and performance

These figures were measured on a laptop CPU (Windows, Python 3.14), using the agent trace timings, with the default stack: contours, RapidOCR, YuNet, SFace, MiniFASNet and the local watchlist.

**Main verification** (four agents), over 10 real submissions:

| Stage | Measured |
|---|---|
| Document agent (detection, OCR, extraction) | 0.9–2.5 s; OCR takes most of it |
| Face-match agent | 0.12–0.54 s |
| Fraud and decision agents | < 10 ms (in-memory repository) |
| **End to end (`processing_ms`)** | **1.0–2.6 s** |

In a later run, the first submissions after the backend was restarted took 3.7–5.9 s, because the models load on first use. `WARMUP_MODELS=true` moves most of that loading to startup.

**Optional checks** (server-side, including the fraud and decision re-evaluation):

| Check | Measured |
|---|---|
| Liveness, 3 frames | about 555 ms |
| Sanctions screening, local OFAC + UN list | about 160 ms |

The console sends the document alone with `wait=false` and shows the document and fraud steps while it is read; the face match then runs as a separate request (the face-match check). Each optional check shows a progress bar while it runs (see [API.md](API.md)). The measurements above were taken on submissions that included a selfie. The API process used about 350 MB of memory with the default models loaded. A GPU is optional: install `onnxruntime-gpu` or `paddlepaddle-gpu`.

## Licences

**Check these before any commercial deployment.**

| Component | Licence | Commercial use |
|---|---|---|
| YuNet face detector (OpenCV Zoo) | MIT | ✅ |
| SFace face recognition (OpenCV Zoo) | Apache-2.0 | ✅ |
| MiniFASNetV2-SE liveness model (facenox/face-antispoof-onnx) | Apache-2.0 | ✅ |
| RapidOCR / PaddleOCR models and code | Apache-2.0 | ✅ |
| OFAC SDN list and UN Security Council Consolidated List | Official public data, free to use | ✅ |
| **OpenSanctions data and API** | **CC BY-NC 4.0** | ❌ without a commercial licence or a paid API plan from OpenSanctions |
| RapidFuzz (name matching) | MIT | ✅ |
| OpenCV | Apache-2.0 | ✅ |
| ONNX Runtime | MIT | ✅ |
| **InsightFace ArcFace weights** (`buffalo_l`) | **Non-commercial research only** | ❌ without a commercial licence from InsightFace |
| **Ultralytics YOLO** (library and pretrained weights) | **AGPL-3.0** | ⚠️ AGPL obligations apply to network services; Ultralytics sells an Enterprise licence |
| LangGraph, FastAPI, Pydantic, React, Vite | MIT | ✅ |
| PyMongo | Apache-2.0 | ✅ |
| MongoDB Community Server | SSPL | ✅ for internal use; offering MongoDB itself as a service has restrictions |
| Training datasets (MIDV-500 and others) | Varies; often research only | Check each dataset |

The default install (`requirements.txt` plus `download_models.py` without `--arcface`, and `download_watchlists.py`) uses only permissively licensed models and free official lists.
