# KYC Sentinel: test strategy (TDD)

## 1. Principles

1. **Tests before trust.** Every requirement in [SPEC.md](SPEC.md) has at least one test that would fail if the behaviour broke. [TRACE.md](TRACE.md) records the mapping.
2. **Attacks are test cases.** The pipeline tests are named after the fraud scenarios they reproduce, such as an impostor, a stolen ID used by someone else, or an expired document. A new fraud pattern is added the same way: first a failing scenario test, then the detection rule.
3. **Deterministic and offline.** The suite downloads no model, needs no camera, database or network, and runs in about 10 seconds. Real models are exercised separately in smoke tests (§5).
4. **Test behaviour through public seams.** Tests drive the system through `decide()`, the agents, `VerificationService` and HTTP, and assert on outcomes, flags and reasons. They don't assert on private helpers.
5. **Pure core, thin shell.** The decision policy, risk aggregation, MRZ maths, date parsing and field extraction are pure functions, so they are tested exhaustively with plain inputs.

## 2. Test pyramid

| Level | Location | Count | What it proves |
|---|---|---|---|
| Unit | `backend/tests/unit/` | 62 | Algorithms and rules: extraction, MRZ, dates, vision geometry, decision policy, security, fraud rules, statistics |
| Pipeline integration | `backend/tests/integration/test_pipeline.py` | 9 | The whole LangGraph graph decides the scenario correctly |
| API integration | `backend/tests/integration/test_api.py` | 22 | The HTTP contract in [API.md](API.md): status codes, auth rules, error envelope, response shapes |
| Frontend unit | `frontend/src/lib/format.test.ts` | 9 | Formatting, status-to-tone mapping, face-match strength labels, initials, query building |
| Smoke (manual) | §5 | none | Real models on a specimen card, and the browser flow with a fake camera |

**Total automated: 93 backend + 9 frontend = 102 tests.**

## 3. Test doubles: the marker technique

Running real face models in unit tests would be slow, would need ~40 MB of model files, and would require real photos of faces, which are personal data. Instead, [backend/tests/fakes.py](../backend/tests/fakes.py) encodes the ground truth into the image itself:

```
pixel[0,0,1] = identity id          → who is in the picture (0 = no face)
```

| Fake | Replaces | Behaviour |
|---|---|---|
| `FakeCardDetector` | YOLO / contours | Returns the image as a detected card |
| `FakeOcr` | PaddleOCR / RapidOCR | Returns configurable `OcrLine`s (by default the CNIC layout from `id_card_lines()`) |
| `FakeFaceDetector` | YuNet | Reads the marker and returns a frontal face with 5 fixed landmarks, or no face for identity 0 |
| `FakeEmbedder` | ArcFace / SFace | Returns a deterministic 16-d unit vector per identity, so the same person gives similarity 1 and different people give about 0 |

Helpers:

- `make_image(identity, seed, size)` builds a textured image carrying the identity marker; a different `seed` gives a different photo of the same person.
- `png(image)` encodes it for upload tests.

These fakes go through the **real** agents, the real graph, the real decision policy, the real repository and the real HTTP layer. Only the neural networks are replaced.

`conftest.py` assembles the system with `build_container(settings, repository=InMemoryRepository(), components=VisionComponents(fakes...))`, the same composition root that production uses.

## 4. Test catalogue

### 4.1 Unit: extraction (`tests/unit/test_extraction.py`, FR-03, FR-04)

| Test | Verifies |
|---|---|
| `test_find_dates_supports_common_formats` | Numeric, textual and glued date formats are parsed |
| `test_find_dates_ignores_invalid_and_id_numbers` | 31/02 and digit runs inside ID numbers are not taken as dates |
| `test_mrz_dates_use_sliding_century` | YYMMDD → the correct century for birth and expiry dates |
| `test_age_on_handles_birthday_not_yet_reached` | The age calculation at the birthday boundary |
| `test_check_digit_matches_icao_examples` | The 7-3-1 check digit against the ICAO 9303 specimens |
| `test_parse_td3_specimen_is_valid` / `test_parse_td1_specimen_is_valid` | Passport and ID-card MRZ parsing |
| `test_tampered_mrz_breaks_checksum` | Changing one digit makes the MRZ invalid |
| `test_find_mrz_tolerates_spaces_and_missing_fillers` | Real OCR noise in the MRZ |
| `test_known_id_formats` | CNIC, Aadhaar and Emirates ID patterns |
| `test_extracts_cnic_layout_with_labels_above_values` | Label-above-value layouts |
| `test_father_name_is_never_used_as_holder_name` | Relative-name labels are skipped |
| `test_extracts_inline_labels_and_surname_given_names` | "Surname: X / Given names: Y" layouts |
| `test_mrz_fills_missing_fields_and_cross_checks_printed_text` | MRZ data fills gaps; consistency is all true |
| `test_mrz_mismatch_with_printed_text_is_detected` | A forged printed name is detected |
| `test_real_ocr_quirks_dropped_spaces_glued_dates_truncated_mrz` | A regression test built from a real RapidOCR run |
| `test_two_column_dates_are_matched_by_position` | Issue and expiry dates side by side are not swapped |
| `test_value_to_the_right_of_a_label_box` | A label and its value in separate boxes on one row |
| `test_unlabelled_dates_never_create_a_past_expiry` | Fallback date classification |

### 4.2 Unit: vision (`tests/unit/test_vision.py`, FR-02, FR-04, FR-05, FR-06)

| Test | Verifies |
|---|---|
| `test_contour_detector_finds_and_rectifies_a_rotated_card` | A rotated card is found and warped to 1000 × 631 |
| `test_contour_detector_falls_back_to_full_frame_without_a_card` | Noise does not produce a false card |
| `test_quality_flags_blur_darkness_and_grayscale` | The image-quality report |
| `test_align_face_produces_arcface_input_size` | 112 × 112 crops, with and without landmarks |
| `test_cosine_similarity_and_score_mapping` | The similarity-to-score mapping |

### 4.3 Unit: decision policy (`tests/unit/test_decision_policy.py`, FR-09)

| Test | Verifies |
|---|---|
| `test_all_green_is_verified` | The happy path |
| `test_expired_document_is_rejected` | A hard rejection rule |
| `test_critical_fraud_flag_is_rejected` | A critical flag means rejection |
| `test_high_fraud_flag_goes_to_manual_review` | A high flag means review |
| `test_missing_face_model_goes_to_manual_review` | A missing model is never a rejection |
| `test_weak_face_match_goes_to_manual_review` | The uncertain band |
| `test_failed_document_checks_go_to_manual_review` | A failed non-critical document check means review, with the check named in the reason |
| `test_very_low_confidence_is_rejected` | Low confidence with complete evidence means rejection |
| `test_low_confidence_with_missing_evidence_goes_to_review_not_rejection` | Low confidence with missing evidence means review |
| `test_rejection_takes_precedence_and_keeps_review_reasons` | Precedence; every reason is kept |
| `test_thresholds_are_configurable` | `DecisionPolicy` overrides |
| `test_summary_states_the_outcome_confidence_and_reasons` | FR-09 AC6: the reviewer summary states the outcome, the confidence and the reasons |

### 4.4 Unit: services (`tests/unit/test_services.py`, FR-08, FR-10, FR-12, NFR-03)

| Test | Verifies |
|---|---|
| `test_jwt_round_trip` | A token is issued and decoded |
| `test_expired_or_forged_tokens_are_rejected` | Expiry, a wrong key, and the `none` algorithm |
| `test_api_keys_resolve_to_labels` | API key → partner label |
| `test_id_hash_is_normalised_and_keyed` | Formatting doesn't change the hash; the salt does |
| `test_same_id_with_different_face_is_critical` | `DUPLICATE_ID_DIFFERENT_FACE` |
| `test_same_face_with_different_id_is_flagged` | `FACE_REUSED_WITH_DIFFERENT_ID` |
| `test_returning_customer_is_not_flagged` | No false positive for the same person and the same ID |
| `test_resubmission_after_rejection_and_velocity` | `RESUBMISSION_AFTER_REJECTION`, `HIGH_VELOCITY` |
| `test_risk_aggregation_is_monotonic` | The noisy-OR properties |
| `test_compute_stats` | The dashboard aggregates |
| `test_env_example_is_a_valid_configuration` | Copying `.env.example` to `.env` gives a configuration that loads (values arrive as text) |
| `test_face_match_strength_is_a_coarse_label` | Similarity becomes strong / good / weak / no match / not compared (parametrised) |
| `test_submission_details_hide_tamper_check_details` | A failed MRZ check's detail is hidden from the user; other details are kept |
| `test_obsolete_settings_in_env_are_ignored` | An older `.env` that still has the removed liveness settings loads without error |

### 4.5 Pipeline scenarios (`tests/integration/test_pipeline.py`, FR-01, FR-05 to FR-11)

| Scenario | Expected outcome |
|---|---|
| `test_genuine_user_is_verified_by_all_four_agents` | **verified**; the 4 agents appear in the trace in order |
| `test_impostor_selfie_is_rejected` | **rejected**, `FACE_MISMATCH` |
| `test_selfie_without_a_face_goes_to_manual_review` | **manual review**, faces could not be compared |
| `test_same_id_used_by_another_person_is_rejected` | **rejected**, `DUPLICATE_ID_DIFFERENT_FACE` |
| `test_returning_customer_is_verified_again` | **verified** a second time; no fraud flag for the same person and the same ID |
| `test_expired_document_is_rejected` | **rejected**, document expired |
| `test_unreadable_document_goes_to_manual_review` | **manual review** (OCR returns nothing) |
| `test_document_without_portrait_cannot_be_auto_verified` | not verified |
| `test_agent_crash_is_contained_and_routed_to_review` | **manual review**; trace status `error` |

### 4.6 API contract (`tests/integration/test_api.py`, FR-01, FR-10, FR-12, FR-13, NFR-03)

| Test | Verifies |
|---|---|
| `test_health_reports_components` | `/health` lists every component slot |
| `test_login_success_and_failure` | `200` with a token; `401 invalid_credentials` |
| `test_me_endpoint` | `/auth/me` |
| `test_admin_endpoints_require_authentication` | `401 unauthorized` without a token |
| `test_api_key_cannot_use_admin_endpoints` | `403` |
| `test_invalid_api_key_is_rejected` | `401` |
| `test_production_refuses_default_secrets` | NFR-03 startup guard |
| `test_anonymous_submission_returns_receipt_only` | No score, threshold, confidence or flag anywhere in the response; `no-store`; the public receipt has no `details` |
| `test_submitter_sees_their_own_extracted_data` | Fields, OCR text, checks, face-match strength and the three preview images |
| `test_submitter_sees_a_coarse_face_result` | An impostor gets `no_match`; a selfie without a face gets `not_compared` |
| `test_api_key_client_gets_full_detail` | Full result; channel `api:<label>`; no embedding or hash |
| `test_anonymous_cannot_read_full_detail` | `401` |
| `test_upload_validation` | A corrupt or non-image document, a too-small selfie, a missing selfie |
| `test_selfie_without_a_face_needs_review` | A selfie with no face leads to review |
| `test_manual_review_flow` | Review updates the status; `decided_by=reviewer`; audit fields |
| `test_list_filter_search_and_pagination` | The `status`, `q`, `page` and `page_size` filters |
| `test_images_are_served_to_admins_only` | Evidence access control; JPEG response |
| `test_delete_erases_record_and_images` | Right to erasure |
| `test_unknown_or_malformed_ids` | `404` vs `422` |
| `test_stats` | The `/stats` shape |
| `test_rate_limit` | `429 rate_limited` with `retry_after_seconds` |
| `test_require_api_key_mode` | `401 api_key_required` |

## 5. Smoke tests with real models (manual, before a release)

These were run during development; repeat them after changing models or thresholds.

1. **Real vision stack on a specimen card:**
   ```bash
   cd backend
   python scripts/make_specimen_card.py --photo face.jpg --mrz --scene --out /tmp/card.jpg
   uvicorn app.main:app --port 8000
   # submit card + selfie (see API.md section 6) and inspect the detail
   ```
   Expected results: the card is detected with confidence ≥ 0.9; name, number and dates are extracted; the MRZ is valid and consistent; the face matches (SFace similarity ≈ 0.77 for the same photo). A selfie of a different person **must** be rejected with `FACE_MISMATCH`.
2. **Browser flow with a fake camera:** Chrome with `--use-fake-device-for-media-stream --use-fake-ui-for-media-stream`. Complete the wizard with the camera for the selfie; there must be no console errors. The fake camera shows no face, so the expected result is **manual review**. With an uploaded selfie of the card holder instead, the expected result is **verified**.
3. **Real webcam:** take the selfie with your own camera against a specimen card printed with your photo. Check that the similarity is clearly above the threshold in normal light.

## 6. Running the tests

```bash
cd backend
pytest                                   # everything
pytest tests/unit -q                     # fast unit tests only
pytest -k "fraud or duplicate" -v        # by keyword
pytest --cov=app --cov-report=term       # coverage (pip install pytest-cov)
ruff check . && ruff format --check .    # lint and format

cd frontend
npm test                                 # vitest
npm run typecheck                        # tsc strict
npm run build                            # production build
```

CI (`.github/workflows/ci.yml`) runs all of these on every push and pull request.

## 7. Adding a test for a new fraud pattern (the workflow)

1. **Red:** write a pipeline scenario in `test_pipeline.py` that reproduces the attack with the fakes, and assert the outcome and flag you expect. Watch it fail.
2. **Green:** add the check to the responsible agent, map it to a flag in `CHECK_FLAGS` or the fraud agent, and add a decision rule if needed.
3. **Refactor:** move any new algorithm into `vision/` or `extraction/` as a pure function, and add unit tests for its edge cases.
4. **Trace:** add the requirement to [SPEC.md](SPEC.md) and the row to [TRACE.md](TRACE.md).
