# Privacy audit (M3-INT-04, #110)

MASTER_SPEC §10 says no image or audio bytes are stored by Second Look: none in the database, the logs or the server disk. `scripts/privacy_audit.py` checks this. Run it from the repo root:

```bash
python scripts/privacy_audit.py                        # offline checks (CI-safe)
python scripts/privacy_audit.py --run-tests            # also run the multipart no-spool tests
python scripts/privacy_audit.py --live --schema test   # also query the database (DATABASE_URL from settings; never printed)
```

The exit code is 1 when any check is FAIL. WARN is reported for a person to check, but doesn't fail the audit.

## What it checks

| Check | How |
|---|---|
| A. Database | The migrations are read offline: no `bytea`, `oid` or large-object column; no column named like media (image, photo, audio, bytes, base64 and so on); text and JSON columns without a length cap are listed. With `--live`, the same checks run on `information_schema`, plus the largest stored text or JSON value (FAIL above 16 KB; a 300 KB JPEG is about 400 KB as base64) and the large-object count. |
| B. Logs | The JSON formatter's `ALLOWED_FIELDS` has no body or media field. A static scan of `backend/` checks that no log or `print` call receives a request body, bytes or upload, that `extra=` keys are allow-listed (others are dropped silently), and that there's no `print`. |
| C. Server disk | A static scan of the deployed packages and `infra/` finds no file writes, temp files or image saves (saving into `io.BytesIO` is allowed). Modal Volumes hold only model weights (`secondlook-models`), and no Modal Dict, Queue or NetworkFileSystem is used. Starlette writes a file part over 1 MB to a temp file before the route runs, so uploads need the `BodyLimit` guard. The source checks find the `app.add_middleware(BodyLimit, ...)` call (an import alone is not enough), check that its `limits` cover both upload routes (`POST /vision/frames` and `POST /rooms/{room_id}/reference-frames`), and look for the no-spool tests. They show that the guard is present, not that it works: only `--run-tests`, which runs the no-spool tests through the real app, can give the guard a PASS. Without it that row is WARN. |
| D. Git | `.gitignore` ignores 25 image, video and audio extensions in lower, upper and title case (checked with `core.ignorecase=false`, as on Linux and CI), and no media file is tracked. |

## Result

Offline run on `main` at `8a32255` (2026-12-06), plus this PR's changes:

| Check | Item | Result | Detail |
|---|---|---|---|
| A. Database | migrations: no binary columns (bytea, oid, lo) | **PASS** | 79 columns checked |
| A. Database | migrations: no column named like media | **PASS** |  |
| A. Database | migrations: text/json columns have a length cap | **WARN** | uncapped (metadata, check by hand): schema_migrations.version (text), sightings.attributes (text[]), searches.attributes (text[]), messages.attributes (text[]) |
| B. Logs | log allow-list excludes body and media fields | **PASS** | 11 fields |
| B. Logs | log and print calls never receive a body, bytes or upload | **PASS** | 6 calls scanned |
| B. Logs | extra= keys are in the log allow-list | **WARN** | dropped by the formatter: backend/secondlook_api/assistant.py:160 (error); backend/secondlook_api/assistant.py:168 (error) |
| B. Logs | no print() in server code | **PASS** |  |
| C. Server disk | no file writes, temp files or image saves in server code | **PASS** | backend/secondlook_api, shared/secondlook_shared, text/secondlook_text, vision/secondlook_vision, infra |
| C. Server disk | Modal Volumes hold model weights only | **PASS** | allowed: secondlook-models |
| C. Server disk | no Modal Dict, Queue or NetworkFileSystem | **PASS** |  |
| C. Server disk | BodyLimit installed in create_app (static) | **WARN** | not on this branch yet: lands with #79 / #107 |
| C. Server disk | upload routes capped by BodyLimit (static) | **WARN** | no cap for POST /vision/frames, POST /rooms/{room_id}/reference-frames |
| C. Server disk | no-spool tests present | **WARN** | none yet (#79 / #107) |
| D. Git | .gitignore ignores media in any letter case | **PASS** | 25 extensions x 3 cases |
| D. Git | no media file tracked | **PASS** |  |
| C. Server disk | BodyLimit guard verified: no-spool tests run | **WARN** | not run: pass --run-tests |

**Status: no FAIL.** Before this PR, check D failed: `.gitignore` matched only lowercase `*.jpg` and `*.png` and a few uppercase forms. On a case-sensitive checkout, an iPhone `IMG_0001.JPG` or `.PNG` could have been committed, and `.gif`, `.webp`, `.heif`, `.aac`, `.caf` and others weren't ignored at all. This PR makes every media pattern case-insensitive.

### WARN items

- **Uncapped text columns** (`schema_migrations.version` and the `attributes` arrays): metadata only, with array length limited to 3. They hold no media. A cap on each `attributes` element is optional.
- **`extra={"error": ...}` in `backend/secondlook_api/assistant.py`** (the parse-failed and storage-unavailable warnings): `error` is not in `ALLOWED_FIELDS`, so the formatter drops it and the reason never reaches the log. This is safe for privacy but loses the reason. The follow-up for Integration is to rename it to `error_type` (which is allow-listed).
- **BodyLimit guard and no-spool tests**: they land with #79 (frame intake) and #107 (reference uploads). Once they merge, the three source checks should PASS. Then rerun the audit with `--run-tests`; the "verified" row is PASS only if the no-spool tests pass.

## Still to run (needs M3-ALL-02)

The live part, on the deployed stack after the live walkthrough:

```bash
python scripts/privacy_audit.py --run-tests --live --schema public
```

Record its table here, together with a manual check of the Modal logs for one capture-and-question walkthrough: search the logs for `/9j/` (the start of a base64 JPEG) and for `image/jpeg`.
