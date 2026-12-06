# Error paths: MASTER_SPEC §11 coverage (M3-INT-03)

Every row of the MASTER_SPEC §11 table is listed here with the test that covers it, or the manual check where no automated test can (app-only or hosted behaviour). Tests run offline with mocks: no GPU, no Modal, no database.

- **Error-path tests:** `tests/api/test_error_paths.py` (one section per §11 row).
- **Related tests** go deeper on the same row and live with their feature.
- **Intake and worker rows:** these tests need frame intake (#79) and the worker (#102), both now on main, so all 31 tests run and none skip. `needs()` still skips a test if its module is absent, and only then: a module that is present but fails to import fails the suite.

| §11 situation | Required behaviour | Error-path tests | Related tests | Manual check |
|---|---|---|---|---|
| Frame duplicate / blurry / queue full | 202 with a status; phone deletes its cache; not an error | `test_duplicate_frame_is_202_already_received_with_no_new_work`, `test_blurry_frame_is_202_skipped_blurry_never_an_anchor`, `test_queue_full_is_202_dropped_queue_full` | `tests/api/test_intake.py` (duplicate, blurry, queue-full eviction); app `uploadPolicy.test.ts` "deletes the cached file after a 202" | — |
| Bad image / closed session / too large | 4xx envelope; phone deletes its cache; does not retry | `test_bad_image_is_415_invalid_media`, `test_undecodable_jpeg_is_415_and_the_frame_is_failed`, `test_closed_session_is_409_session_closed`, `test_too_large_frame_is_413_payload_too_large`; `test_too_large_reference_photo_is_413`, `test_bad_token_is_401_envelope_on_every_protected_route`; `test_bad_token_is_401_on_capture_routes`. Each checks the §7.1 envelope and the echoed `X-Request-ID`. | `tests/api/test_intake.py` (413 before parsing, 415, 409); `tests/api/test_rooms_routes.py`; app `uploadPolicy.test.ts` "deletes after a 4xx and does not retry" | — |
| Network error or 5xx on upload | Phone retries the same `frame_id` at most 2 times, then deletes its cache | `test_retry_after_a_5xx_is_processed_and_a_retry_after_202_does_no_new_work` (backend side: a retry is always safe) | app `uploadPolicy.test.ts`: "retries the same upload on 5xx/network, then succeeds and deletes once", "deletes after the final failed retry (1 try + 2 retries)" | Phone: turn on airplane mode during capture for about 5 s. The upload log shows at most 2 retries per frame, and the cache folder is empty afterwards. |
| Worker crash | Retry once if the bytes are still in memory, else `failed`; never "empty" | `test_worker_crash_is_retried_once_while_bytes_are_in_memory`, `test_worker_crashing_twice_is_failed_never_empty`, `test_worker_with_no_bytes_left_is_failed_without_a_call`, `test_expired_frame_is_marked_expired` | `tests/api/test_write_path.py` (worker loop: retry, deadline, write failures, stale sweep) | — |
| Invalid VLM JSON | `failed` with a logged reason (no bytes) | `test_invalid_vlm_json_is_failed_with_a_reason_and_no_bytes_logged`, `test_worker_reported_invalid_output_is_failed_with_its_reason` | `tests/api/test_write_path.py::test_worker_reported_failure_is_failed`; Vision's guided-JSON validation in #103 | — |
| Parser LLM down or invalid | Rules parser; `parser: "rules"` | `test_parser_llm_down_slow_or_invalid_falls_back_to_rules` (down, slower than `PARSER_TIMEOUT_S`, not JSON), `test_query_route_falls_back_to_rules_when_the_parser_worker_fails` | `tests/text/test_llm_parser.py`; `tests/api/test_providers.py::test_modal_text_client_falls_back_to_rules` | — |
| Keyboard dictation off or unavailable | The person types the question; the same field and Search button work either way | — (app UI) | app `conversation.test.ts` (question state) | Phone: turn keyboard dictation off in iOS settings. Open Ask, type "Where are my keys?" and tap Search. The answer appears and is spoken. Turn dictation back on and repeat by voice: same field, same button. |
| DB unreachable on question | `outcome: storage_unavailable`, "I couldn't check the last sighting right now."; phone keeps the question for retry | `test_database_refusing_connections_is_storage_unavailable`, `test_database_failing_mid_search_is_storage_unavailable` | `tests/api/test_assistant_query.py` (no database configured, busy, hung query, retry after a failure keeps the pending item) | Phone keeps the question: `AskScreen.tsx` clears the field only when the outcome is not `storage_unavailable`. Check it on the phone with the backend's `DATABASE_URL` pointing at a closed port: the question stays in the field. |
| No match | "I haven't seen {item} yet." | `test_no_match_says_not_seen_yet` (keys, wallet, phone) | `tests/api/test_assistant_query.py::test_never_seen_item_is_no_match`; `tests/text/test_compose_edge_cases.py` | — |
| Recent frames pending | Answer from completed sightings; append "I'm still processing some recent views." | `test_pending_frames_append_still_processing`, `test_no_pending_frames_no_suffix` | `tests/api/test_assistant_query.py::test_still_processing_comes_from_the_queue` | — |
| Demo token over `RATE_LIMIT_PER_MIN` on `POST /assistant/query` or `/rooms*` | 429 `RATE_LIMITED` with `Retry-After`; the Ask screen keeps the question | — (added to §11 after this suite, #218) | `tests/api/test_rate_limit.py` (sliding window, independent budgets, unlimited routes, 401 spends nothing, `0` disables); app `errorText.test.ts`, `client.test.ts` | — |
| GPU cold during demo | Avoided by `min_containers=1` during judging | — (hosted) | — | Before judging, set `min_containers=1` on both GPU workers and check each one directly: see [Checking that the GPU workers are warm](#checking-that-the-gpu-workers-are-warm). The smoke script alone can't show this, because its answer may come from the rules fallback and it never calls the vision worker. |

## Checking that the GPU workers are warm

`smoke_deployed.py` doesn't prove either GPU worker is warm. Its typed question can be answered by the rules parser when the parser worker is down or slow (it falls back within `PARSER_TIMEOUT_S`), and it never calls the vision worker. Check each worker directly, then measure the question request alone.

1. **Keep a container up.** Set `min_containers=1` on `VisionWorker` (`infra/modal_vision.py`) and `TextWorker` (`infra/modal_text.py`), then `python -m modal deploy infra/modal_vision.py` and `python -m modal deploy infra/modal_text.py`. Wait for the start-up load to finish, then confirm that `python -m modal container list` shows a running container for both `second-look-vision` and `second-look-text`.
2. **Call each worker directly, twice.** Run this from the repo root with the `[vision]` extra installed (it draws a noise image at run time; no media is committed):

   ```bash
   python - <<'PY'
   import time, cv2, numpy as np, modal
   jpeg = cv2.imencode(".jpg", np.random.default_rng(0).integers(0, 256, (480, 640, 3), dtype=np.uint8))[1].tobytes()
   vision = modal.Cls.from_name("second-look-vision", "VisionWorker")()
   text = modal.Cls.from_name("second-look-text", "TextWorker")()
   schema = {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]}
   for name, call in [("vision embed", lambda: vision.embed_images.remote([jpeg])),
                      ("parser", lambda: text.complete_json.remote('Item in "Where are my keys?" as JSON.', schema))]:
       for attempt in (1, 2):
           t = time.perf_counter(); call(); print(name, attempt, f"{time.perf_counter() - t:.2f}s")
   PY
   ```

   A warm worker answers both attempts in about the warm latency `infra/gpu_smoke.py` reports for that model, with no gap between the two. A first attempt that takes tens of seconds or more means a cold start: step 1 did not take effect.
3. **Ask the question once and keep its request ID.** Send one typed question and note the `X-Request-ID` response header and the client time:

   ```bash
   curl -sS -o /dev/null -D - -w 'time_total=%{time_total}\n' \
     -H "Authorization: Bearer $DEMO_TOKEN" -H 'Content-Type: application/json' \
     -d '{"text": "Where are my keys?", "input_mode": "typed"}' \
     <api>/api/v1/assistant/query | grep -iE '^x-request-id|^time_total'
   ```

   Then, in the Supabase SQL editor, look up that request only (the latest row could be someone else's during a rehearsal): `select parser, total_ms from messages where request_id = '<X-Request-ID>'`. `parser` must be `llm`. `rules` means the parser worker was not used (down, cold or over `PARSER_TIMEOUT_S`), so the timing below says nothing about a warm GPU.
4. **Time the question request alone** for the 2 s target (NFR-1). Use the request from step 3, not the whole smoke script, which also times health and setup: `total_ms` from its `messages` row is the server time, and `time_total` is the client time. With `parser = llm`, it must be at most 2 s. `scripts/latency_under_load.py` (#133) repeats the measurement with and without frame load.

Set both workers back to `min_containers=0` and redeploy after the demo. The backend API function stays at `min_containers=0` (CPU, `infra/modal_app.py`).
