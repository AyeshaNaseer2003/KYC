# KYC Sentinel: agent workflow

The verification pipeline is a **LangGraph `StateGraph` of four specialised agents**. Each agent owns one question, returns a typed result with explicit checks, and writes an entry to the audit trace. The final decision comes from a deterministic policy, so every outcome can be explained and reproduced.

```mermaid
flowchart TD
    S((START)) --> DOC["<b>Document agent</b><br/>Is the ID genuine, readable and valid?"]
    DOC --> FM["<b>Face-match agent</b><br/>Is the selfie the person on the ID?"]
    FM --> FR["<b>Fraud agent</b><br/>Have we seen this ID or face before?"]
    FR --> DEC["<b>Decision agent</b><br/>Verified, rejected or manual review?"]
    DEC --> E((END))
```

| | |
|---|---|
| Graph definition | [backend/app/agents/graph.py](../backend/app/agents/graph.py) |
| Shared state | [backend/app/agents/state.py](../backend/app/agents/state.py) (`VerificationState` TypedDict) |
| Agent base classes | [backend/app/agents/base.py](../backend/app/agents/base.py) |

## 1. Orchestration design

**Why a graph and not one function?** Each agent is a separate node with its own inputs, outputs, trace entry and error containment. The order follows the data: the face-match agent needs the portrait that the document agent cropped, the fraud agent needs both results, and the decision agent needs everything. New agents can be added as nodes without touching the others, and independent ones can run in parallel; examples are a barcode agent or an NFC agent (see §6).

**State.** Agents never mutate shared objects. Each returns a partial-state dict that LangGraph merges. The `trace` key is declared `Annotated[list[AgentTrace], operator.add]`, so each agent appends its entry without overwriting the others.

| State key | Written by | Read by |
|---|---|---|
| `document_image`, `selfie_image`, `client`, `now` | the service (input) | all agents |
| `document`, `document_crop`, `document_face` | document agent | face match, fraud, decision |
| `face_match`, `document_embedding`, `selfie_embedding`, `document_face_crop`, `selfie_crop` | face-match agent | fraud, decision; the crops are stored as evidence |
| `fraud`, `id_number_hash` | fraud agent | decision; the hash is persisted for later lookups |
| `decision` | decision agent | the service (persisted) |
| `trace` | every agent (appended) | persisted |

**Fault containment.** `Agent.__call__` and `AsyncAgent.__call__` wrap `run()`:

```python
try:
    update = self.run(state)            # the agent's real work
    status = "ok"
except Exception as exc:                # any bug or model failure
    update = self.fallback(state, exc)  # a safe "not available" result
    status = "error"
update["trace"] = [AgentTrace(agent=self.name, started_at=..., duration_ms=..., status=status, summary=...)]
```

A fallback always marks its result *unavailable*, for example `DocumentResult(available=False)` or `FaceMatchResult(available=False)`. The decision policy treats missing evidence as a reason for **manual review, never rejection**: a model crash must not count against the user. The test `test_agent_crash_is_contained_and_routed_to_review` covers this.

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

1. Take the document portrait (box and landmarks) found by the document agent. If there is none, the result is "Cannot compare: no document portrait detected" and the case goes to review.
2. Detect the faces in the selfie and take the **largest** one. If there is none, the result is "Cannot compare: no selfie face detected" and the case goes to review.
3. **Align** both faces to the 112 × 112 ArcFace template with a similarity transform on 5 landmarks (eyes, nose, mouth corners).
4. **Embed** each face with ArcFace R50 or SFace and L2-normalise the result. **Similarity** is the cosine of the two embeddings.
5. Map the similarity to an outcome:

| Model | Mismatch below | Match at or above | In between |
|---|---|---|---|
| ArcFace (w600k_r50) | 0.15 | 0.35 | `matched = False` but no fraud flag: a weak match that needs review |
| SFace (2021dec) | 0.20 | 0.363 | same |

The score maps the similarity piecewise-linearly: 0 at the mismatch threshold, 0.7 at the match threshold, and 1.0 at the match threshold + 0.2. The embeddings are passed on to the fraud agent. `matched = None` is used only when the two faces could not be compared.

> There is **no liveness check**. The face-match agent confirms that the selfie shows the person on the card, not that the selfie was taken of a live person: a printed photo or a screen showing the card holder can pass. See [MODELS.md](MODELS.md#5-limitations).

## 4. Fraud agent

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

## 5. Decision agent

[backend/app/agents/decision_agent.py](../backend/app/agents/decision_agent.py), [backend/app/agents/decision_policy.py](../backend/app/agents/decision_policy.py)

### 5.1 Policy (deterministic)

`decide(document, face, fraud, policy) -> PolicyOutcome` is a pure function. It has no I/O and no randomness, and 12 unit tests cover it.

```
confidence = 0.40·document + 0.45·face_match + 0.15·(1 − fraud_risk)
```

| Rule | Outcome |
|---|---|
| Document expired | **reject** |
| Holder under the minimum age | **reject** |
| Any **critical** fraud flag | **reject** |
| Confidence < `REJECT_THRESHOLD` (0.45) **and all evidence was collected** | **reject** |
| Confidence < `REJECT_THRESHOLD` but some evidence is missing | review ("Insufficient evidence for an automatic decision") |
| Document analysis failed, or document checks failed or incomplete | review (failed checks listed) |
| Face matching unavailable, faces could not be compared (no portrait or no selfie face), or a weak match | review |
| Any **high** fraud flag | review |
| `REJECT_THRESHOLD` ≤ confidence < `VERIFY_THRESHOLD` (0.80) | review |
| None of the above | **verify** |

Precedence is **rejected > manual review > verified**. A rejection still lists the review reasons, so the reviewer sees the whole picture. The weights and thresholds are configurable (`DecisionPolicy`, `VERIFY_THRESHOLD`, `REJECT_THRESHOLD`).

**Why the policy is rules and not an LLM.** Identity decisions are regulated and must be reproducible and explainable to customers and auditors. An LLM can give different answers for the same input and is open to prompt injection: OCR text from a forged card is attacker-controlled input. The policy is therefore code. The LLM only writes prose, from data the policy has already produced.

### 5.2 Reviewer summary (optional LLM)

With `LLM_ENABLED=true`, the decision agent asks Claude (`claude-opus-5-5`, effort `low`) for a 3–5 sentence summary for the human reviewer. [backend/app/agents/llm.py](../backend/app/agents/llm.py) implements it:

- **Input:** `redacted_payload()`, which contains the decision, the confidence, the component scores, the reasons, check codes with pass or fail and details, the face similarity and threshold, and flag codes with severities. Dates and long digit runs in free text are masked (`mask_pii`). **No name, ID number, date of birth, OCR text or image is ever sent.**
- **Server-side refusal fallback** is enabled (`fallbacks: "default"`). A `refusal` stop reason, a timeout, a connection error or an API error all fall back to the template summary. The decision is unaffected in every case.
- `decision.summary_source` records whether the summary came from the `llm` or the `template`.

Without the LLM, `template_summary()` produces: *"Sent to manual review with 54% confidence. Cannot compare: no selfie face detected. Overall confidence 54% is below the auto-approval threshold."*

## 6. Extending the pipeline

To add an agent, for example a barcode reader for the back of the card:

1. Create `agents/barcode_agent.py`, subclassing `Agent` (sync) or `AsyncAgent`, and implement `run(state)` and `fallback(state, exc)`.
2. Add its result model to `schemas/verification.py` and its keys to `VerificationState`.
3. Register it in `AgentSet` and `build_verification_graph()`. For example, add `START → barcode_agent → fraud_agent` to run it in parallel with the document and face-match agents. A node with two incoming edges waits for both. A liveness agent would be added the same way, as a parallel branch that reads `selfie_image`.
4. Map its failed checks to fraud flags in `CHECK_FLAGS`, and add any decision rules to `decide()`, with tests.
5. Mirror the result type in `frontend/src/api/types.ts` and render its checks on the detail page with `<CheckList>`.
