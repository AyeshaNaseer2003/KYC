# KYC Sentinel: AI models

Every model runs locally on the CPU through ONNX Runtime, OpenCV or PaddlePaddle. **No image ever leaves the server.** Each slot has a fallback, so the service runs with whatever is installed. `GET /api/v1/health` reports what is loaded.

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

Pin an engine with `CARD_DETECTOR`, `OCR_ENGINE` or `FACE_ENGINE`. Model file names can be overridden (`YOLO_WEIGHTS`, `YUNET_MODEL`, `ARCFACE_MODEL`, `SFACE_MODEL`), and `MODELS_DIR` points to the folder.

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

## 5. Limitations

**There is no liveness detection.** The pipeline checks that the selfie shows the same person as the ID portrait. It does not check that the selfie was taken of a live person in front of the camera.

| Attack | Stopped? |
|---|---|
| An impostor's selfie with a stolen ID | **Yes.** The face match fails, which raises `FACE_MISMATCH`. |
| A printed photo of the card holder, or a photo of a screen showing them | **No.** The face matches the ID, so it can be verified. |
| A static image or deepfake injected through a virtual camera | **No.** |
| A 3D silicone mask | **No.** |

For production onboarding, and for anything regulated, add a liveness step before the face match: a certified passive presentation-attack-detection (PAD) model (ISO/IEC 30107-3) and injection-attack detection, either self-hosted or from a vendor SDK. It fits the graph as a separate agent that reads `selfie_image` (see [AGENTS.md §6](AGENTS.md#6-extending-the-pipeline)).

## 6. Hardware and performance

These figures were measured on a laptop CPU (Windows, Python 3.14) over 10 real submissions, using the agent trace timings. They were taken while the pipeline still had a liveness agent running in parallel; without it, the end-to-end time is roughly the document agent plus the face-match agent. The stack was the default one: contours, RapidOCR, YuNet and SFace.

| Stage | Measured |
|---|---|
| Document agent (detection, OCR, extraction) | 0.9–2.5 s; OCR takes most of it |
| Face-match agent | 0.12–0.54 s |
| Fraud and decision agents | < 10 ms (in-memory repository) |
| **End to end (`processing_ms`)** | **1.0–2.6 s** |

The first request after a start also loads the models, which takes a few seconds; `WARMUP_MODELS=true` moves that to startup. The API process used about 350 MB of memory with the default models loaded. A GPU is optional: install `onnxruntime-gpu` or `paddlepaddle-gpu`.

## Licences

**Check these before any commercial deployment.**

| Component | Licence | Commercial use |
|---|---|---|
| YuNet face detector (OpenCV Zoo) | MIT | ✅ |
| SFace face recognition (OpenCV Zoo) | Apache-2.0 | ✅ |
| RapidOCR / PaddleOCR models and code | Apache-2.0 | ✅ |
| OpenCV | Apache-2.0 | ✅ |
| ONNX Runtime | MIT | ✅ |
| **InsightFace ArcFace weights** (`buffalo_l`) | **Non-commercial research only** | ❌ without a commercial licence from InsightFace |
| **Ultralytics YOLO** (library and pretrained weights) | **AGPL-3.0** | ⚠️ AGPL obligations apply to network services; Ultralytics sells an Enterprise licence |
| LangGraph, FastAPI, Pydantic, React, Vite | MIT | ✅ |
| PyMongo | Apache-2.0 | ✅ |
| MongoDB Community Server | SSPL | ✅ for internal use; offering MongoDB itself as a service has restrictions |
| Training datasets (MIDV-500 and others) | Varies; often research only | Check each dataset |

The default install (`requirements.txt` plus `download_models.py` without `--arcface`) uses only permissively licensed models.
