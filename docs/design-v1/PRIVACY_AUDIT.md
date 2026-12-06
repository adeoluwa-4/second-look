# Privacy audit (M3-INT-04, #110)

MASTER_SPEC §10 says no image or audio bytes are stored by Second Look: none in the database, the logs or the server disk. `scripts/privacy_audit.py` checks this. Run it from the repo root:

```bash
python scripts/privacy_audit.py                        # offline checks (CI-safe)
python scripts/privacy_audit.py --run-tests            # also run the multipart no-spool tests
python scripts/privacy_audit.py --live --schema test   # also query the database (DATABASE_URL from settings; never printed)
```

The exit code is 1 when any check is FAIL. WARN and UNVERIFIED are reported for a person to check and leave the exit code unchanged.

## What it checks

| Check | How |
|---|---|
| A. Database | The migrations are read offline: no `bytea`, `oid` or large-object column; no column named like media (image, photo, audio, bytes, base64 and so on); text and JSON columns without a length cap are listed. With `--live`, the same checks run on `information_schema`, plus the largest stored text or JSON value (FAIL above 16 KB; a 300 KB JPEG is about 400 KB as base64) and the large-object count. |
| B. Logs | The JSON formatter's `ALLOWED_FIELDS` has no body or media field. A static scan of every server package (`backend/`, `shared/`, `text/`, `vision/` and `infra/`, the same list as check C) checks that no log or `print` call receives a request body, bytes or upload, that `extra=` keys are allow-listed (others are dropped silently), and that there's no `print`. A `print` inside a Modal `@app.local_entrypoint()` runs on the operator's machine, so it doesn't count as a server `print`, but its arguments are still checked. |
| C. Server disk | A static scan of the deployed packages and `infra/` finds no file writes, temp files or image saves (saving into `io.BytesIO` is allowed). Modal Volumes hold only model weights (`secondlook-models`), and no Modal Dict, Queue or NetworkFileSystem is used. Starlette writes a file part over 1 MB to a temp file before the route runs, so uploads need the `BodyLimit` guard. The source checks find the `app.add_middleware(BodyLimit, ...)` call (an import alone is not enough), check that its `limits` cover both upload routes (`POST /vision/frames` and `POST /rooms/{room_id}/reference-frames`), and look for the no-spool tests. They show that the guard is present, not that it works: only `--run-tests`, which runs the no-spool tests through the real app, can give the guard a PASS, and only when at least one no-spool test ran and passed and none was skipped, xfailed or xpassed. The runtime row is UNVERIFIED if `--run-tests` is omitted, no tests are selected, or any selected test is skipped, xfailed or xpassed. |
| D. Git | `.gitignore` ignores 25 image, video and audio extensions in lower, upper and title case (checked with `core.ignorecase=false`, as on Linux and CI), and no media file is tracked. |

## Result

Run with `--run-tests` (offline checks plus the no-spool tests) on `main` at `bba5604` (2026-12-06), plus this PR's changes:

| Check | Item | Result | Detail |
|---|---|---|---|
| A. Database | migrations: no binary columns (bytea, oid, lo) | **PASS** | 79 columns checked |
| A. Database | migrations: no column named like media | **PASS** |  |
| A. Database | migrations: text/json columns have a length cap | **WARN** | uncapped (metadata, check by hand): schema_migrations.version (text), sightings.attributes (text[]), searches.attributes (text[]), messages.attributes (text[]) |
| B. Logs | log allow-list excludes body and media fields | **PASS** | 12 fields |
| B. Logs | log and print calls never receive a body, bytes or upload | **PASS** | 18 calls scanned |
| B. Logs | extra= keys are in the log allow-list | **PASS** |  |
| B. Logs | no print() in server code | **PASS** |  |
| C. Server disk | no file writes, temp files or image saves in server code | **PASS** | backend/secondlook_api, shared/secondlook_shared, text/secondlook_text, vision/secondlook_vision, infra |
| C. Server disk | Modal Volumes hold model weights only | **PASS** | allowed: secondlook-models |
| C. Server disk | no Modal Dict, Queue or NetworkFileSystem | **PASS** |  |
| C. Server disk | BodyLimit installed in create_app (static) | **PASS** | app.add_middleware(BodyLimit, ...) in app.py |
| C. Server disk | upload routes capped by BodyLimit (static) | **PASS** | POST /vision/frames, POST /rooms/{room_id}/reference-frames |
| C. Server disk | no-spool tests present | **PASS** | tests/api/test_intake.py, tests/api/test_rooms_routes.py |
| D. Git | .gitignore ignores media in any letter case | **PASS** | 25 extensions x 3 cases |
| D. Git | no media file tracked | **PASS** |  |
| C. Server disk | BodyLimit guard verified: no-spool tests run | **PASS** | 3 passed, 414 deselected in 17.69s |

**Status: no FAIL.** Before this PR, check D failed: `.gitignore` matched only lowercase `*.jpg` and `*.png` and a few uppercase forms. On a case-sensitive checkout, an iPhone `IMG_0001.JPG` or `.PNG` could have been committed, and `.gif`, `.webp`, `.heif`, `.aac`, `.caf` and others weren't ignored at all. This PR makes every media pattern case-insensitive.

### WARN items

- **Uncapped text columns** (`schema_migrations.version` and the `attributes` arrays): metadata only, with array length limited to 3. They hold no media. Migration `0003_length_caps` (#144, #167) now caps them with CHECK constraints (each attribute 1-40 characters, the version 1-100), applied to `test` and `public` on 2026-12-06 (#157). The offline check reads column types, not CHECK constraints, so it still reports this row as WARN.

**Re-run on `main` at `d893877`** (`--run-tests`, offline): PASS 15, WARN 1 (the row above), FAIL 0, UNVERIFIED 0; 83 columns checked, 24 log and print calls scanned (including the per-frame `frame` line from #219), no-spool tests 3 passed.

### Fixed since the first run

- **`extra={"error": ...}` in `backend/secondlook_api/assistant.py`** was dropped by the formatter, so the reason never reached the log. #128 renamed it to `error_type`, which is allow-listed.
- **`extra={"count": ...}` in `backend/secondlook_api/worker.py`** (the stale-frame sweep, from #102) was dropped too. This PR adds `count` to `ALLOWED_FIELDS`; it is a number only. `tests/api/test_write_path.py::test_sweep_log_keeps_its_count_through_the_json_formatter` checks the formatted line.
- **BodyLimit guard**: #79 and #107 are on main. The source checks find it installed with caps on both upload routes, and the 3 no-spool tests pass, so the verified row is PASS.

### Stored on purpose: question text

The audit checks for media only; its silence on text does not mean no text is stored. Question text is stored on purpose: MASTER_SPEC §10 keeps it in Supabase for the demo, in `messages.transcript` (capped at 2000 characters) with the spoken answer in `messages.answer` (500). Text sent to the parser LLM on Modal may also be kept by Modal as a function input for up to 7 days, encrypted (§10); #162 records the same 7-day retention for upload bodies. Neither changes the media position.

## Still to run (needs M3-ALL-02)

The live part, on the deployed stack after the live walkthrough:

```bash
python scripts/privacy_audit.py --run-tests --live --schema public
```

Record its table here, together with a manual check of the Modal logs for one capture-and-question walkthrough: search the logs for `/9j/` (the start of a base64 JPEG) and for `image/jpeg`.
