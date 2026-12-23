# KYC Sentinel: agent workflow

KYC Sentinel has **six specialised agents**, orchestrated with LangGraph:

| Agent | Runs | Question it answers |
|---|---|---|
| Document agent | every submission | Is this a readable, valid ID, and what does it say? |
| Face-match agent | every submission (skipped without a face image); again as the optional face-match check | Is the face image the person on the ID? |
| Fraud agent | every submission, and after every optional check | Which risk signals does the evidence raise? |
| Decision agent | every submission, and after every optional check | Verified, rejected or manual review, and why? |
| Liveness agent | optional check, on request | Is a real person in front of the camera, and the same person? |
| Screening agent | optional check, on request | Is the holder on a sanctions list? |

Every submission runs through a **`StateGraph` of the first four agents**. The selfie is optional: without one the document is still read and checked, and the face match is skipped. Three **optional checks** can then be run on request by a console user or an API-key client once the main verification has finished: the face match with a face image added later, liveness, and sanctions screening. Liveness and screening are the other two agents; the face-match check reuses the face-match agent. Each agent owns one question, returns a typed result with explicit checks, and writes an entry to the audit trace. The final decision comes from a deterministic policy, so every outcome can be explained and reproduced.

**Main verification** (`build_verification_graph`):

```mermaid
flowchart TD
    S((START)) --> DOC["<b>Document agent</b><br/>Is the ID genuine, readable and valid?"]
    DOC --> FM["<b>Face-match agent</b><br/>Is the selfie the person on the ID?"]
    FM --> FR["<b>Fraud agent</b><br/>Have we seen this ID or face before?"]
    FR --> DEC["<b>Decision agent</b><br/>Verified, rejected or manual review?"]
    DEC --> E((END))
```

**Optional checks** (`build_check_graph`), each its own small graph that re-evaluates the case with the new evidence:

```mermaid
flowchart LR
    S0((START)) --> FM0["<b>Face-match agent</b><br/>Does the added face image match the ID photo?"] --> FR0[fraud_agent] --> DEC0[decision_agent] --> E0((END))
    S1((START)) --> LV["<b>Liveness agent</b><br/>Is a live person, the same one, at the camera?"] --> FR1[fraud_agent] --> DEC1[decision_agent] --> E1((END))
    S2((START)) --> SC["<b>Screening agent</b><br/>Is the holder on a sanctions or PEP list?"] --> FR2[fraud_agent] --> DEC2[decision_agent] --> E2((END))
```

| | |
|---|---|
| Graph definition | [backend/app/agents/graph.py](../backend/app/agents/graph.py) |
| Shared state | [backend/app/agents/state.py](../backend/app/agents/state.py) (`VerificationState` TypedDict) |
| Agent base classes | [backend/app/agents/base.py](../backend/app/agents/base.py) |

## 1. Orchestration design

**Why a graph and not one function?** Each agent is a separate node with its own inputs, outputs, trace entry and error containment. The order follows the data: the face-match agent needs the portrait that the document agent cropped, the fraud agent needs both results, and the decision agent needs everything. New agents can be added as nodes without touching the others, and independent ones can run in parallel; examples are a barcode agent or an NFC agent (see §8).

**Why are these separate checks?** They are not needed for every case, and they need things the main run does not always have: a face image the person may give later (or not at all), a few frames from a live camera, or a configured screening provider. Running them on request keeps the main verification fast, and lets OCR work on its own. A check graph is rebuilt from the stored record (`VerificationService._state_from_record`): the document and face-match results and the stored face and portrait embeddings are read back, **never recomputed**, so an optional check cannot change OCR. Liveness and screening leave the face match as it is; the face-match check replaces it with the comparison of the new face image against the stored ID-portrait embedding. Only the fraud flags and the decision are re-evaluated. Earlier liveness and screening results stay in the state, so running one check keeps the others' flags. Each check can be re-run; its result replaces the previous one, and its trace entries are appended to the case's trace.

**State.** Agents never mutate shared objects. Each returns a partial-state dict that LangGraph merges. The `trace` key is declared `Annotated[list[AgentTrace], operator.add]`, so each agent appends its entry without overwriting the others.

| State key | Written by | Read by |
|---|---|---|
| `document_image`, `selfie_image` (optional), `client`, `now` | the service (input; `selfie_image` also for the face-match check) | main-graph agents |
| `document`, `document_crop`, `document_face` | document agent | face match, fraud, decision; `document` is read back for the optional checks (screening uses its name and date of birth) |
| `face_match`, `selfie_face`, `document_embedding`, `selfie_embedding`, `document_face_crop`, `selfie_crop` | face-match agent | fraud, decision; the crops are stored as evidence; the selfie embedding (or the portrait's) is stored as `face_embedding` and the portrait's as `portrait_embedding`, for later checks |
| `liveness_frames` | the service (input to the liveness check) | liveness agent |
| `liveness` | liveness agent (optional check) | fraud; persisted for reviewers |
| `screening` | screening agent (optional check) | fraud, decision; persisted for reviewers |
| `fraud`, `id_number_hash` | fraud agent | decision; the hash is persisted for later lookups |
| `decision` | decision agent | the service (persisted) |
| `trace` | every agent (appended) | persisted |

**Fault containment.** `Agent.__call__` and `AsyncAgent.__call__` wrap `run()`:

```python
try:
    update = self.run(state)            # the agent's real work
    status = "ok"
except Exception as exc:                # any bug or model failure
    update = self.fallback(exc)         # a safe "not available" result
    status = "error"
update["trace"] = [AgentTrace(agent=self.name, started_at=..., duration_ms=..., status=status, summary=...)]
```

A fallback always marks its result *unavailable*, for example `DocumentResult(available=False)`, `FaceMatchResult(available=False)`, `LivenessResult(available=False)` or `ScreeningResult(status="error")`. The decision policy treats missing evidence as a reason for **manual review, never rejection**: a model crash must not count against the user. The test `test_agent_crash_is_contained_and_routed_to_review` covers this.

**Scoring convention.** Every agent reports `CheckResult(code, label, passed, detail, score, weight)`. `passed=None` means *not evaluated*, for example when a model isn't installed or there was no MRZ to verify. The agent score is:

```
score = (Σ wᵢ·sᵢ over evaluated checks / Σ wᵢ over evaluated checks) × (0.5 + 0.5 × coverage)
coverage = Σ w(evaluated) / Σ w(all)
```

Unevaluated checks are not failures, but a score built on little evidence is discounted.

---

## 2. Document agent

[backend/app/agents/document_agent.py](../backend/app/agents/document_agent.py)

Pipeline:

1. **Detect and rectify the card.** YOLO or contours find the card, and a perspective warp produces a 1000 × 631 image (ID-1 aspect ratio).
2. **Quality.** Sharpness (variance of the Laplacian), brightness, overexposure and colour saturation are measured.
3. **OCR.** OCR runs on the card. If very little text is found, it runs again with the card rotated 180°, to handle cards photographed upside down.
4. **Extraction** ([backend/app/extraction/fields.py](../backend/app/extraction/fields.py)):
   - OCR boxes are grouped into rows. A label such as "Date of Expiry" is matched with the value to its right, or with the value below it in the same column.
   - Relative-name labels ("Father Name", "Husband Name") are skipped.
   - Dates are parsed in numeric, glued and textual formats.
   - Unlabelled dates are classified: the earliest date more than 10 years in the past becomes the date of birth, and only a future date can be the expiry.
   - The MRZ (TD1 or TD3) is located, parsed and checksum-verified. It fills missing fields and is cross-checked against the printed text. Name comparison ignores spacing, because OCR drops spaces.
   - The ID number is matched against known formats: PK-CNIC `#####-#######-#`, IN-AADHAAR, AE-EMIRATES-ID.
5. **Portrait.** The largest face covering 1–45 % of the card area is taken as the holder's portrait. Its box and landmarks are passed to the face-match agent.

| Check code | Weight | Passes when | Critical |
|---|---|---|---|
| `card_detected` | 1.0 | A card outline was found | |
| `image_quality` | 1.0 | The image is not blurry, dark or overexposed | |
| `text_readable` | 1.5 | OCR found text with adequate confidence | |
| `required_fields` | 2.0 | Name, ID number, date of birth and expiry were extracted | |
| `document_not_expired` | 3.0 | Expiry ≥ today | ✔ |
| `age_eligible` | 1.5 | Age ≥ `MIN_AGE_YEARS` | ✔ |
| `id_number_format` | 1.0 | Matches a known format, or a plausible generic one | |
| `mrz_checksum` | 2.0 (0.5 if there is no MRZ) | Every ICAO check digit is valid | ✔ |
| `mrz_consistency` | 2.0 (0.5 if there is nothing to compare) | The printed name, number and dates equal the MRZ's | ✔ |
| `date_logic` | 1.0 | Birth < issue < expiry | |
| `portrait_present` | 2.0 | A holder portrait was found | ✔ |
| `color_document` | 0.5 | Colour saturation above the photocopy threshold | |

`passed = no critical check failed AND score ≥ 0.7`.

## 3. Face-match agent

[backend/app/agents/face_match_agent.py](../backend/app/agents/face_match_agent.py)

1. Take the document portrait (box and landmarks) found by the document agent and embed it, even when no selfie was given (the embedding is used by the duplicate checks and by a later face-match or liveness check). If there is none, the result is "Cannot compare: no document portrait detected" and the case goes to review.
   - **No selfie:** the comparison is skipped, not failed: `selfie_provided = False`, detail "No face image provided: the face match was skipped". The decision policy leaves the face weight out and sends the case to review (§7.1).
   - **Face-match check on a stored case:** there is no card image in the state, so the stored portrait embedding is used instead.
2. Detect the faces in the selfie and take the **largest** one. If there is none, the result is "Cannot compare: no selfie face detected" and the case goes to review.
3. **Align** both faces to the 112 × 112 ArcFace template with a similarity transform on 5 landmarks (eyes, nose, mouth corners).
4. **Embed** each face with ArcFace R50 or SFace and L2-normalise the result. **Similarity** is the cosine of the two embeddings.
5. Map the similarity to an outcome:

| Model | Mismatch below | Match at or above | In between |
|---|---|---|---|
| ArcFace (w600k_r50) | 0.15 | 0.35 | `matched = False` but no fraud flag: a weak match that needs review |
| SFace (2021dec) | 0.20 | 0.363 | same |

The score maps the similarity piecewise-linearly: 0 at the mismatch threshold, 0.7 at the match threshold, and 1.0 at the match threshold + 0.2. The embeddings are passed on to the fraud agent. `matched = None` is used only when the two faces could not be compared.

The selfie embedding (or the portrait's, when there is no selfie face) is stored with the case as `face_embedding`, so the optional liveness check can later compare the person at the camera with it. The portrait's embedding is also stored on its own (`portrait_embedding`), so a face image added later with `POST /verifications/{id}/checks/face_match` can be compared with the ID photo without re-reading the document. That check stores the new selfie image and makes its embedding the case's `face_embedding`; a different person gives `FACE_MISMATCH` (critical, rejection). It is refused with `409` when the ID photo has no face.

> The face-match agent confirms that the selfie shows the person on the card. Whether a live person is in front of the camera is the optional liveness check's question (§4), and it only answers it in part. See [MODELS.md](MODELS.md#7-limitations).

## 4. Liveness agent (optional check)

[backend/app/agents/liveness_agent.py](../backend/app/agents/liveness_agent.py), [backend/app/vision/liveness.py](../backend/app/vision/liveness.py)

Runs on request: `POST /verifications/{id}/checks/liveness` with 1 to 5 frames captured live from the camera. The console's Liveness card captures 3 frames, 250 ms apart, from the camera only. It answers two questions: is the face a live capture and not a recapture (a printed photo, or a phone or monitor screen held up to the camera), and is it the same person as the one already verified for this case?

**Inputs:** `liveness_frames` (decoded by the service), and the reference face read back from the stored case: `selfie_embedding` when a selfie face was matched, otherwise the ID portrait's `document_embedding` (the detail then names the "photo on the ID" instead of the "verified selfie"). **Output:** `liveness` (`LivenessResult`: `available`, `model`, `passed`, `score`, `threshold`, `frames_evaluated`, `same_person`, `face_similarity`, `detail`, `checked_at`).

1. If no liveness model is installed, the check cannot be started: the endpoint returns `409 check_unavailable`. (Called directly, the agent records `available = False`, "No liveness model installed".)
2. For each frame, the largest face is found. Frames without a face, or whose face box is smaller than 64 px on its shorter side, are skipped. If no frame is usable, the check is *not evaluated* (`passed = None`, `frames_evaluated = 0`), with the reason in `detail`.
3. MiniFASNetV2-SE scores a 1.5× square crop around each face, letterboxed to 128 × 128. `score` is the **median** of the per-frame live probabilities, so one blurred frame does not decide, and `passed = score ≥ LIVENESS_THRESHOLD` (0.5).
4. The best frame (largest face) is embedded with the face-recognition model and compared with the stored embedding. `face_similarity` is the cosine; `same_person` is `True` at or above the model's match threshold, `False` below its mismatch threshold, and `None` in between or when there is no stored face.

| Result | Meaning | Effect |
|---|---|---|
| `passed = True` | Live capture | none |
| `passed = False` | "Possible photo of a printed picture or a screen" | `LIVENESS_FAILED` (high): **manual review** |
| `passed = None` | Not evaluated: no usable face, or a crash | none; never counts against the person |
| `same_person = True` | The live face matches the verified face | none |
| `same_person = False` | "a DIFFERENT person from the verified selfie" (or "from the photo on the ID") | `LIVENESS_DIFFERENT_PERSON` (**critical**): **rejection** |
| `same_person = None` with a similarity | Weak face match: identity not confirmed | `LIVENESS_IDENTITY_UNCONFIRMED` (high): manual review |

**Failure behaviour.** A model error is contained by `Agent.__call__`. The fallback returns `LivenessResult(available=False)` with the error in `detail`, the trace entry has status `error`, and the case is re-decided on the other evidence.

A failed anti-spoofing score only sends the case to review because the model can be wrong: in development, one dim, low-quality webcam selfie out of 18 genuine ones scored as a spoof. Only a confidently different face is critical. The check catches recaptures, not a 3D mask or an injected deepfake. Model details and measured results are in [MODELS.md §5](MODELS.md#5-liveness-minifasnetv2-se-passive-anti-spoofing).

## 5. Screening agent (optional check)

[backend/app/agents/screening_agent.py](../backend/app/agents/screening_agent.py), [backend/app/screening/](../backend/app/screening/)

Runs on request: `POST /verifications/{id}/checks/screening` (no body), or **Run sanctions check** on the case page. It checks the document holder against sanctions lists and, with a licensed provider, PEP lists.

**Inputs:** `document.fields.full_name` and `document.fields.date_of_birth`, read back from the stored case. **Output:** `screening` (`ScreeningResult`: `status`, `provider`, `lists`, `screened_name`, `matches`, `detail`, `checked_at`). Each match (`WatchlistMatch`) carries the list, the category (`sanctions`, `pep` or `watchlist`), the entry id, the listed and matched names, the name similarity, the listed birth dates, whether the date of birth matches (`birth_date_match`: `true`, `false` or `null` when it could not be compared), the programmes and a link to the entry.

The provider comes from `SCREENING_PROVIDER`:

- **Local watchlist** (the default once `scripts/download_watchlists.py` has built it): the OFAC SDN list and the UN Security Council Consolidated List, individuals only.
- **OpenSanctions** (optional): the hosted match API, which adds PEPs and many more lists. It sends the name and date of birth to a third party, and business use needs an OpenSanctions commercial licence.

When screening is off, or the provider is unavailable (no watchlist file, no API key), the check cannot be started: the endpoint returns `409 check_unavailable`.

| `status` | When | Effect |
|---|---|---|
| `clear` | Screened, no match | none |
| `potential_match` | At least one match | the fraud agent raises `SANCTIONS_MATCH`, `PEP_MATCH` or `WATCHLIST_MATCH` (high): **manual review, never rejection** |
| `not_screened` | No name was read from the document | none |
| `error` | The provider failed during the check (API down or timed out, unreadable file) | manual review: "Watchlist screening could not be completed" |

**Matching (local list).** Names are normalised (accents folded, punctuation removed). The words of the two names are paired in any order, and each word must resemble its partner, so MARY HUSSAIN never matches OMAR HUSSAIN. A full-name match needs a paired similarity of at least `SCREENING_MATCH_THRESHOLD` (0.90); OCR-merged names compared without spaces must reach 0.95. Weaker evidence (up to 0.05 below the threshold, or a partial name such as a missing middle name) counts only when the date of birth confirms it. A candidate whose listed date of birth contradicts the document's is dropped, and names under 5 letters are not screened. The full rules and the measured accuracy are in [MODELS.md §6](MODELS.md#6-watchlist-screening).

**Failure behaviour.** A provider error is contained by `AsyncAgent.__call__`. The fallback returns `ScreeningResult(status="error")`, and the decision policy sends the case to review: a compliance check that was started must not be skipped silently. A similar name is a lead for a compliance officer, never grounds for an automatic rejection.

**No tipping-off.** Liveness and screening results are never in the receipt, the submitter's `details` or the progress view. They are returned only to console users and API-key clients, in `VerificationDetail`, and shown on the case page.

## 6. Fraud agent

[backend/app/agents/fraud_agent.py](../backend/app/agents/fraud_agent.py)

The fraud agent turns the evidence into **typed flags** and a **risk score**. It also hashes the normalised ID number with HMAC-SHA256 and `ID_HASH_SALT`. The hash is stored and used for lookups, so duplicate detection never needs to search on the readable number.

**Flags derived from upstream checks:**

| Flag | Severity | Source |
|---|---|---|
| `EXPIRED_DOCUMENT` | medium | `document_not_expired` failed |
| `UNDERAGE_OR_INVALID_DOB` | medium | `age_eligible` failed |
| `MRZ_CHECKSUM_FAILED` | high | `mrz_checksum` failed (possible tampering) |
| `MRZ_TEXT_MISMATCH` | high | `mrz_consistency` failed |
| `PHOTOCOPY_SUSPECTED` | low | `color_document` failed |
| `FACE_MISMATCH` | **critical** | The face similarity is below the model's mismatch threshold |
| `LIVENESS_FAILED` | high | The liveness check returned `passed = False` |
| `LIVENESS_DIFFERENT_PERSON` | **critical** | The liveness check found a different person at the camera (`same_person = False`) |
| `LIVENESS_IDENTITY_UNCONFIRMED` | high | The live face only weakly matches the verified face (`same_person = None` with a similarity) |
| `SANCTIONS_MATCH` | high | The screening check found a match on a sanctions list |
| `PEP_MATCH` | high | The screening check found a match on a PEP list (OpenSanctions only) |
| `WATCHLIST_MATCH` | high | The screening check found a match on another risk list (OpenSanctions only) |

One screening flag is raised per category, naming up to three of the matched entries.

**Cross-submission intelligence.** These checks query the repository:

| Flag | Severity | Rule |
|---|---|---|
| `DUPLICATE_ID_DIFFERENT_FACE` | **critical** | The same ID-number hash was submitted before, and that earlier selfie's similarity to this one is below the match threshold. This catches identity theft. |
| `FACE_REUSED_WITH_DIFFERENT_ID` | high | One of the 5,000 most recent submissions has a face that matches this one (similarity ≥ match threshold + 0.10, a stricter bar) but carries a different ID number. This catches synthetic identities and multi-accounting. The search is brute force; for large volumes, switch to a vector index such as MongoDB Atlas Vector Search. |
| `RESUBMISSION_AFTER_REJECTION` | medium | This ID was rejected before |
| `HIGH_VELOCITY` | medium | At least `VELOCITY_MAX_PER_HOUR` (5) *other* submissions from this IP address in the last hour |

A returning customer, meaning the same ID with the same face, is **not** flagged (`test_returning_customer_is_not_flagged`). Each flag lists `related_verification_ids`, which the dashboard links to.

**Risk aggregation:**

```
risk = 1 − ∏ (1 − w(severity))      with w = low 0.10, medium 0.30, high 0.60, critical 0.90
risk_level = high if risk ≥ 0.7, medium if risk ≥ 0.3, else low
```

This is a noisy-OR: each flag is independent evidence. The risk is monotonic, so it never decreases when a flag is added, and it saturates below 1.

## 7. Decision agent

[backend/app/agents/decision_agent.py](../backend/app/agents/decision_agent.py), [backend/app/agents/decision_policy.py](../backend/app/agents/decision_policy.py)

### 7.1 Policy (deterministic)

`decide(document, face, fraud, policy, screening=None) -> PolicyOutcome` is a pure function. It has no I/O and no randomness. The unit tests in `test_decision_policy.py`, plus the liveness and screening policy tests in `test_liveness.py` and `test_screening.py`, cover it.

Liveness and screening reach the decision through their fraud flags: `LIVENESS_DIFFERENT_PERSON` is critical (rejection), the others are high (review). The only direct screening rule is the `error` status below. When an optional check runs, the fraud agent's cross-submission checks also run again against the repository as it is then.

```
confidence = 0.40·document + 0.45·face_match + 0.15·(1 − fraud_risk)

without a face image (selfie_provided = False):
confidence = (0.40·document + 0.15·(1 − fraud_risk)) / 0.55
```

| Rule | Outcome |
|---|---|
| Document expired | **reject** |
| Holder under the minimum age | **reject** |
| Any **critical** fraud flag, including `LIVENESS_DIFFERENT_PERSON` | **reject** |
| Confidence < `REJECT_THRESHOLD` (0.45) **and all evidence was collected** | **reject** |
| Confidence < `REJECT_THRESHOLD` but some evidence is missing | review ("Insufficient evidence for an automatic decision") |
| Document analysis failed, or document checks failed or incomplete | review (failed checks listed) |
| No face image provided ("the holder's identity was not confirmed by a face match") | review |
| Face matching unavailable, faces could not be compared (no portrait or no selfie face), or a weak match | review |
| Any **high** fraud flag, including `LIVENESS_FAILED`, `LIVENESS_IDENTITY_UNCONFIRMED` and the screening matches | review |
| A screening check failed while running (`screening.status = "error"`) | review ("Watchlist screening could not be completed") |
| `REJECT_THRESHOLD` ≤ confidence < `VERIFY_THRESHOLD` (0.80) | review |
| None of the above | **verify** |

Precedence is **rejected > manual review > verified**. A rejection still lists the review reasons, so the reviewer sees the whole picture. The weights and thresholds are configurable (`DecisionPolicy`, `VERIFY_THRESHOLD`, `REJECT_THRESHOLD`).

**Why the policy is plain rules.** Identity decisions are regulated and must be reproducible and explainable to customers and auditors: the same evidence must always give the same outcome, and every outcome must be traceable to a rule. Text read from a card is untrusted input (a forged card controls it), so it can only influence the decision through validated fields and checks, never directly.

### 7.2 Reviewer summary

The decision agent also writes a one-paragraph summary for the human reviewer with `template_summary()`: the outcome, the confidence and the first reasons. For example: *"Sent to manual review with 54% confidence. Cannot compare: no selfie face detected. Overall confidence 54% is below the auto-approval threshold."*

## 8. Extending the pipeline

An agent can join the main verification, or be offered as another optional check like face match, liveness and screening.

To add an agent to the **main verification**, for example a barcode reader for the back of the card:

1. Create `agents/barcode_agent.py`, subclassing `Agent` (sync) or `AsyncAgent`, and implement `run(state)` and `fallback(exc)`. The liveness agent (sync) and the screening agent (async) are small examples to copy.
2. Add its result model to `schemas/verification.py` and its keys to `VerificationState`. To persist the result and return it to reviewers, add it to `VerificationService._result_fields` and to `VerificationDetail`.
3. Register it in `AgentSet`, `build_container()` and `build_verification_graph()`. For example, add `START → barcode_agent → fraud_agent` to run it in parallel with the document and face-match agents. A node with two incoming edges waits for both.
4. Map its failed checks to fraud flags (`CHECK_FLAGS`, or a function such as `liveness_flags`), and add any decision rules to `decide()`, with tests.
5. Add it to `PROGRESS_STEPS` in `services/verification_service.py`, with the wording shown in the progress view. The console's New verification page shows only the document and fraud steps while the document is read; to show the new step there too, add it to `SHOWN_STEPS` and `PLACEHOLDER_STEPS` in [NewVerificationPage.tsx](../frontend/src/pages/admin/NewVerificationPage.tsx). `progress_entry()` reports only `completed` for it unless you add a submitter-safe outcome.
6. Mirror the result type in `frontend/src/api/types.ts` and render it on the case page ([VerificationDetailPage.tsx](../frontend/src/pages/admin/VerificationDetailPage.tsx)).

To add an **optional check** instead, follow steps 1, 2, 4 and 6, then:

- build its graph with `build_check_graph("<name>_agent", agent, agents)` and register it as an `OptionalCheck` (graph, availability test, unavailable reason) in the `checks` dict of `build_container()`;
- add a `POST /verifications/{id}/checks/<name>` route that calls `VerificationService.run_check()`, and, if it needs input, decode it into the state in `run_check()` the way `liveness_frames` and the face-match `selfie_image` are;
- read any earlier result back in `_state_from_record()`, so re-running another check keeps its flags;
- add a card to [OptionalChecks.tsx](../frontend/src/pages/admin/OptionalChecks.tsx), disabled when its `/health` component is unavailable.
