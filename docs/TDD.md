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
| Unit | `backend/tests/unit/` | 112 | Algorithms and rules: extraction, MRZ, dates, vision geometry, liveness preprocessing, scoring and identity, name and birth-date matching, watchlist parsing, decision policy (including document-only cases), security, fraud rules, statistics |
| Pipeline integration | `backend/tests/integration/test_pipeline.py` | 9 | The main four-agent LangGraph graph decides the scenario correctly |
| Optional checks integration | `backend/tests/integration/test_liveness_screening.py` | 11 | The on-demand liveness and screening checks over HTTP: outcomes, access rules, `409` and `422` errors, OCR and face match left untouched, no tipping-off |
| Document-only integration | `backend/tests/integration/test_document_only.py` | 7 | A submission without a selfie, and the face match added later with the face-match check |
| Progress integration | `backend/tests/integration/test_progress.py` | 5 | The non-blocking `202` submission and the progress endpoint |
| API integration | `backend/tests/integration/test_api.py` | 22 | The HTTP contract in [API.md](API.md): status codes, auth rules, error envelope, response shapes |
| Frontend unit | `frontend/src/lib/format.test.ts` | 9 | Formatting, status-to-tone mapping, face-match strength labels, initials, query building |
| Smoke (manual) | §5 | none | Real models on a specimen card, the console flow, and the optional checks with a real camera |

**Total automated: 166 backend (112 unit + 54 integration) + 9 frontend = 175 tests.** Parametrised tests count once per case.

## 3. Test doubles: the marker technique

Running real face models in unit tests would be slow, would need ~40 MB of model files, and would require real photos of faces, which are personal data. Instead, [backend/tests/fakes.py](../backend/tests/fakes.py) encodes the ground truth into the image itself:

```
pixel[0,0,1] = identity id          → who is in the picture (0 = no face)
pixel[0,0,2] = SPOOF_MARKER         → the picture is a recapture (a photo of a photo or a screen)
```

| Fake | Replaces | Behaviour |
|---|---|---|
| `FakeCardDetector` | YOLO / contours | Returns the image as a detected card |
| `FakeOcr` | PaddleOCR / RapidOCR | Returns configurable `OcrLine`s (by default the CNIC layout from `id_card_lines()`) |
| `FakeFaceDetector` | YuNet | Reads the marker and returns a frontal face with 5 fixed landmarks, or no face for identity 0 |
| `FakeEmbedder` | ArcFace / SFace | Returns a deterministic 16-d unit vector per identity, so the same person gives similarity 1 and different people give about 0 |
| `FakeLiveness` | MiniFASNet | Scores a camera frame 0.05 (spoof) when it carries the spoof marker, else 0.97 (live) |

Helpers:

- `make_image(identity, seed, size, spoof=False)` builds a textured image carrying the identity marker; a different `seed` gives a different photo of the same person, and `spoof=True` sets the spoof marker.
- `png(image)` encodes it for upload tests.
- `watchlist_entry(...)` and `write_watchlist(directory, entries)` write a small watchlist file in the format that `scripts/download_watchlists.py` builds, so screening is tested without downloading the real lists.

The default test container has no liveness detector and no watchlist, so the liveness and screening checks are unavailable there (which `test_unavailable_checks_are_refused_clearly` relies on); the face-match check is available, because the fake face toolkit is. The optional-check and document-only tests build their own container with `FakeLiveness` and, for screening, a written watchlist. Liveness frames are ordinary marker images: the identity marker decides whether the person at the camera is the one verified for the case, and the spoof marker whether the frame is a recapture. `test_real_model_returns_a_probability` runs the real liveness model only when it has been downloaded, and is skipped otherwise.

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

### 4.3 Unit: decision policy (`tests/unit/test_decision_policy.py`, FR-09, FR-18)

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
| `test_document_only_case_is_never_verified_automatically` | No face image: manual review with "No face image provided", not "Face matching unavailable" |
| `test_document_only_confidence_leaves_the_face_weight_out` | No face image: confidence = (0.40·document + 0.15·(1 − risk)) / 0.55 |
| `test_document_only_case_is_still_rejected_by_hard_rules` | No face image: an expired document is still rejected |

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
| `test_obsolete_settings_in_env_are_ignored` | An older `.env` that still has the settings of the removed head-turn liveness check loads without error |

### 4.5 Unit: liveness (`tests/unit/test_liveness.py`, FR-15)

| Test | Verifies |
|---|---|
| `test_square_crop_is_one_and_a_half_times_the_larger_side` | The crop around the face is 1.5 × its larger side |
| `test_square_crop_pads_faces_at_the_image_border` | A face cut off by the image border is padded to a full square |
| `test_letterbox_keeps_aspect_and_size` | The 128 × 128 letterbox keeps the aspect ratio |
| `test_preprocess_gives_a_normalised_rgb_chw_blob` | BGR → RGB, scaled to 0–1, CHW layout |
| `test_probability_from_logits_is_a_stable_sigmoid` | P(live) = sigmoid(real − spoof), without overflow at extreme logits |
| `test_live_frames_of_the_same_person_pass` | Live frames of the verified person pass with the median score; `frames_evaluated` and `same_person = true` |
| `test_recaptured_frames_fail` | A recapture fails, with a reason |
| `test_the_median_decides_so_one_bad_frame_does_not` | One spoofed frame out of three does not fail the check |
| `test_a_different_person_in_front_of_the_camera_is_caught` | A live but different person gives `same_person = false` |
| `test_identity_is_unknown_without_a_verified_face` | Without a stored face embedding, `same_person` and `face_similarity` are `null` |
| `test_without_a_model_the_check_is_skipped` | No model: `available = False`, `passed = None`, trace status `ok` |
| `test_no_face_or_a_tiny_face_is_not_evaluated` | No face, or a face under 64 px: not evaluated, `frames_evaluated = 0` |
| `test_a_crash_is_contained` | A model error gives `passed = None` and trace status `error` |
| `test_failed_liveness_is_a_high_flag_that_sends_to_review_not_rejection` | `LIVENESS_FAILED` is high and leads to review, not rejection |
| `test_identity_flags` | `LIVENESS_DIFFERENT_PERSON` is critical; `LIVENESS_IDENTITY_UNCONFIRMED` is high |
| `test_liveness_engine_setting` | `LIVENESS_ENGINE` and the presence of the weights choose the detector |
| `test_real_model_returns_a_probability` | The real ONNX model returns a probability (skipped when it is not downloaded) |

### 4.6 Unit: screening (`tests/unit/test_screening.py`, FR-16)

| Test | Verifies |
|---|---|
| `test_normalize_name_folds_accents_and_punctuation` | Accents folded, punctuation removed, upper case |
| `test_parse_birth_date_formats` | Exact dates, months, years, `circa`, intervals and ranges as written by OFAC, the UN and OpenSanctions (parametrised) |
| `test_parse_birth_date_rejects_garbage` | Empty, unknown, reversed ranges, impossible dates and implausible years give no date (parametrised) |
| `test_compare_birth_date` | `True`, `False`, or `None` when either side is unknown |
| `test_parse_ofac_keeps_individuals_with_aliases_and_birth_dates` | SDN.CSV + ALT.CSV parsing; entities that are not individuals are skipped |
| `test_parse_un_keeps_individuals_and_good_aliases` | UN XML parsing; "Low" quality aliases are skipped |
| `test_exact_name_in_any_word_order_matches` | Word order is ignored; the date of birth confirms the match |
| `test_ocr_merged_and_misread_names_match` | Names merged by OCR, and one misread letter, still match |
| `test_contradicting_birth_date_excludes_the_entry` | A different listed date of birth drops the candidate |
| `test_unknown_birth_date_still_reports_the_name_match` | An entry without a usable date of birth is reported, with `birth_date_match = None` |
| `test_partial_name_needs_a_confirming_birth_date` | A partial name matches only when the date of birth confirms it |
| `test_a_different_first_name_does_not_match` | MARY HUSSAIN does not match OMAR HUSSAIN |
| `test_names_too_short_are_not_screened` | Names under 5 letters are not screened |
| `test_local_provider_reads_the_built_file` | The provider loads the built file; its lists and health |
| `test_provider_selection` | `SCREENING_PROVIDER`: `auto` without a file is off; `local`, `none`, `opensanctions` without a key |
| `test_opensanctions_response_parsing` | Only results marked as a match are kept; a contradicting date of birth is dropped |
| `test_opensanctions_topic_categories` | OpenSanctions topics map to sanctions, PEP or watchlist |
| `test_screening_matches_become_high_severity_flags` | `SANCTIONS_MATCH` and `PEP_MATCH` are high flags |
| `test_screening_error_sends_an_otherwise_clean_case_to_review` | `screening.status = "error"` turns a verified case into review |

### 4.7 Pipeline scenarios (`tests/integration/test_pipeline.py`, FR-01, FR-05 to FR-11)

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

### 4.8 Optional checks (`tests/integration/test_liveness_screening.py`, FR-15, FR-16)

| Test | Expected outcome |
|---|---|
| `test_main_verification_does_not_run_the_optional_checks` | **verified**; `liveness` and `screening` are `null`; the trace has only the four main agents |
| `test_passing_checks_keep_the_case_verified_and_leave_ocr_and_face_match_untouched` | Still **verified**; liveness passed with `same_person = true`; screening `clear` (a namesake is excluded by the date of birth); `document` and `face_match` unchanged; both check agents appended to the trace |
| `test_spoofed_capture_goes_to_review_not_rejection` | **manual review**, `LIVENESS_FAILED` |
| `test_a_different_person_at_the_camera_is_rejected` | **rejected**, `LIVENESS_DIFFERENT_PERSON` |
| `test_watchlist_hit_goes_to_review_with_the_entry` | **verified** after the main run, then **manual review** after screening, `SANCTIONS_MATCH`; the matched entry with `birth_date_match = true` |
| `test_the_applicant_receipt_never_reveals_a_watchlist_hit` | After a watchlist hit, the public receipt shows `manual_review` and no word about sanctions, watchlists, OFAC, screening or liveness (no tipping-off) |
| `test_one_checks_flags_survive_running_the_other` | A failed liveness check still counts after screening is run |
| `test_checks_need_a_trusted_caller_and_a_finished_unreviewed_case` | Anonymous `401`; API key `200`; after a manual review `409` |
| `test_liveness_needs_frames` | No frames: `422` |
| `test_unavailable_checks_are_refused_clearly` | No liveness model and no watchlist: both checks return `409 check_unavailable` |
| `test_health_lists_the_optional_components` | `/health` lists `liveness` and `watchlist_screening` |

### 4.9 Document only, face match later (`tests/integration/test_document_only.py`, FR-18)

| Test | Expected outcome |
|---|---|
| `test_document_only_submission_reads_the_document_and_skips_the_face_match` | The document is read and passes; `selfie_provided = false`, no similarity; **manual review** with "No face image provided"; no `FACE_MISMATCH`; no `selfie` image |
| `test_document_only_progress_marks_the_face_step_skipped` | The face step's outcome is `skipped`; the receipt details say `face_match = not_provided` |
| `test_adding_a_matching_selfie_later_verifies_the_case_without_rereading_the_document` | The face-match check with a matching selfie gives **verified**; `document` unchanged; `document_agent` appears once in the trace |
| `test_a_selfie_of_someone_else_is_rejected` | The face-match check with another person: **rejected**, `FACE_MISMATCH` |
| `test_liveness_without_a_selfie_compares_with_the_id_photo` | The liveness check on a document-only case compares with the ID portrait ("photo on the ID") |
| `test_face_match_check_needs_a_selfie_and_a_trusted_caller` | No selfie: `422`; anonymous: `401` |
| `test_the_blocking_api_still_accepts_both_photos` | A blocking submission with both photos is verified as before |

### 4.10 Live progress (`tests/integration/test_progress.py`, FR-17)

| Test | Verifies |
|---|---|
| `test_submission_returns_at_once_and_reports_each_step` | `wait=false` returns `202`; polling shows every step done, `percent = 100`, and the receipt with `details` |
| `test_progress_needs_the_submitters_token` | No token or a wrong token: `404`; the token never appears in the public receipt |
| `test_blocking_submission_is_unchanged` | The default still returns `201` with the result and no token |
| `test_progress_view_marks_the_next_step_running` | The first unfinished step is `running`; one of four steps done gives `percent = 25` |
| `test_failed_document_names_only_the_public_reason` | A failed document step names the expiry, not the MRZ detail |

### 4.11 API contract (`tests/integration/test_api.py`, FR-01, FR-10, FR-12, FR-13, NFR-03)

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
| `test_upload_validation` | A corrupt or non-image document, a too-small selfie, a missing document; a missing selfie is accepted (`201`) |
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
2. **Console flow with a fake camera:** Chrome with `--use-fake-device-for-media-stream --use-fake-ui-for-media-stream`. Sign in, choose **New verification**, upload the card and choose **Read document**: the document and fraud steps show progress, then the OCR result. Take the face image with the camera and choose **Run face match**; there must be no console errors. The fake camera shows no face, so the expected result is **manual review**. With an uploaded photo of the card holder instead, the expected result is **verified**, and the console opens the case page. **Skip face match** gives **manual review** and a Face match card ("Add face image") on the case page.
3. **Liveness check with a real webcam:** on the case page of a verified case, run the liveness check in front of your own camera (3 frames). Expected result: passed with a score near 1, `same_person = true`, and the case stays **verified**. Check that the face-match similarity of the main run is clearly above the threshold in normal light.
4. **Recapture:** run the liveness check again while holding a printed photo or a phone screen showing the card holder in front of the camera. Expected result: **manual review** with `LIVENESS_FAILED`; OCR and the face match are unchanged. A different person in front of the camera gives `LIVENESS_DIFFERENT_PERSON` and **rejected**.
5. **Watchlist:** run `python scripts/download_watchlists.py`, restart the backend, and check that `/health` reports `watchlist_screening` as available with the entry count. Run the sanctions check on a specimen card in your own name: it should come back `clear`. A card made with `--name "NASSER MUTHANA"` (fixed birth date 14.08.1994) gives a potential OFAC match and moves a verified case to **manual review** with `SANCTIONS_MATCH`.
6. **Progress view:** while the document is read in the console, finished steps show their result, the running step has its own bar, and the overall bar reaches 100 % before the OCR result appears. While an optional check runs, its card shows a progress bar and the rest of the case page stays usable.
7. **Unavailable components:** without the liveness model or the watchlist, the matching card on the case page is disabled with the reason, and the API returns `409 check_unavailable`.
8. **No portrait on the ID:** a card whose photo has no detectable face cannot get a face match; the face-match check returns `409` and the console's Face match card is disabled with the reason.

## 6. Running the tests

```bash
cd backend
pytest                                   # everything
pytest tests/unit -q                     # fast unit tests only
pytest -k "fraud or duplicate" -v        # by keyword
pytest -k "liveness or screening or progress or document_only"   # the optional-check and progress tests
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
