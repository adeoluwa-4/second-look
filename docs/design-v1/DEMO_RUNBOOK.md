# Demo runbook: freeze (M5-INT-02) and post-demo (M5-INT-03)

Owner: Integration. Issue #135. Follow the boxes in order and tick them in a copy of this
checklist, for example in the M5-INT-02 issue. Each step says who runs it.

**Ground rules**
- **Who runs what.** Deploys, secrets, tags and database commands are run only by the person
  named in the step: Chipo, or a teammate she names. Agents and CI never run them.
- **Never print a token or a DSN.** The demo token stays in `~/.env.demo` (a `DEMO_TOKEN=...`
  line, outside the repo). Every command below reads it from that file.
- **Windows.** Set `PYTHONUTF8=1` before any `python -m modal ...` command (`infra/README.md`).
- `<api>` stands for the backend's base URL,
  `https://<workspace>--second-look-api.us-east.modal.run`.

**Scripts used.** Each is merged, or still open as a PR. Use the version on the tag.

| Script | PR | Used in |
|---|---|---|
| `scripts/release_check.py` | merged (#134) | F1: the full offline regression, run twice on one commit |
| `scripts/demo_check.py` | merged (#127) | F7: health, the C3 typed-recall script, `min_containers` in the repo, spend reminder |
| `scripts/latency_under_load.py` | merged (#133) | F0, optional: M4-INT-01 latency evidence. It writes rows and spends GPU, so run it before the reset, never after |
| `scripts/smoke_deployed.py` | merged | Called by `demo_check.py`; on its own for a quick check |
| `scripts/reset.py`, `scripts/seed.py` | merged | F6: database reset and seed |

## Freeze (M5-INT-02, Checkpoint C5)

Acceptance (tracker): tag pushed; health all warm; spend limit verified.

**F0. Before the freeze.**
- [ ] M5-INT-01's dependencies (the M4 P0 tasks) are COMPLETED in the tracker.
- [ ] The PRs going into the demo are merged. This includes the capture worker loop (#102):
  without it no frame is ever analyzed and F4's readiness probe cannot pass.
- [ ] **Spend limit**, checked before anything warm is deployed. Who: Chipo. In the Modal
  workspace settings, a spend limit is set. It must cover warm containers from F4 until the
  post-demo step, plus a margin. Note the limit in the M5-INT-02 issue. If no limit can be set,
  stop: F4 starts billing that does not stop on its own.
- [ ] Optional: run `latency_under_load.py` (#133) against the deployment now, and record
  its p50/p95 under M4-INT-01. Do this only before F6, because it leaves rows.

**F1. Release check on the release candidate.** Who: anyone. Offline.
- [ ] Run it on the exact commit that will be tagged:
  ```
  git fetch origin
  python scripts/release_check.py --ref origin/main
  ```
- [ ] Every row is PASS in both runs and it ends with `RESULT: PASS (<sha>, 2 runs)`.
- [ ] Paste the table into the M5-INT-01 issue and note the 12-character SHA it prints.
  That SHA is the release candidate.
- [ ] If anything fails, stop: fix it, merge, and run F1 again on the new commit.

**F2. Warm containers in the repo.** Who: Chipo, through a normal PR, reviewed.
With `min_containers=0`, the first request after an idle spell waits for a cold start: about
90-100 s for the vision GPU worker (#44).
- [x] Done by #156 (merged 13:49 UTC on 2026-12-06), which sets `min_containers=1` in:
  - `infra/modal_vision.py` (`VisionWorker`, L4 GPU; merged with #111/#119);
  - `infra/modal_app.py` (the `api` function, CPU).
  - `infra/modal_text.py` (`TextWorker` in the app `second-look-text`, L4 GPU) stays at
    `min_containers=0`. #139 is merged, but the demo runs on the rules parser and the Text app
    is not deployed (`/health` reports `text_state: not_deployed`, #157).
    `ModalTextClient.parse_question` answers with the in-process rules parser (§11), so there
    is nothing to warm. Warming it would be a second L4 and double the warm cost.
- [x] Besides those two files, #156 changed only `infra/README.md` and tests. It was deployed at about 14:01 UTC from `3cdf486` (#157).
  F1 still runs on the commit that will be tagged, which is later than `3cdf486`.
- One warm L4 bills all the time, even while idle. That is why the spend limit is checked
  in F0, the spend is recorded in F8, and the post-demo section exists.

**F3. Tag.** Who: Chipo.
- [ ] Tag the commit that passed F1, then push the tag:
  ```
  git tag -a v1.0-demo <sha> -m "Demo freeze (M5-INT-02)"
  git push origin v1.0-demo
  ```
- [ ] Check it: `git ls-remote origin refs/tags/v1.0-demo` shows the tag.
- [ ] Deploy and run F4-F7 from a clean checkout of the tag, not from a working tree:
  ```
  git worktree add ../second-look-demo v1.0-demo
  ```

**F4. Deploy from the tag.** Who: Chipo. This spends credits. Run it from the tag's checkout.
- [ ] Deploy the vision worker: `python -m modal deploy infra/modal_vision.py`.
  It needs the secret `second-look-vision-db` (the read-only role; #126).
- [ ] Deploy the backend: `python -m modal deploy infra/modal_app.py`.
  It needs the secrets `second-look-supabase` and `second-look-demo`.
- [ ] **Only if Integration and Text decide to demo the LLM parser** (#139 is merged, but F2 did
  not warm it and it is not deployed today), deploy the text worker:
  `python -m modal deploy infra/modal_text.py`. It needs no secret. Deploy it before the
  backend, or redeploy the backend afterwards, so the backend finds `second-look-text`.
- [ ] The tag includes #223 (a merge clears `room_tentative` when the new frame confirms the
  room), which the 14:01 UTC deploy of `3cdf486` (#157) does not. Deploying from the tag picks
  it up.
- [ ] `python -m modal container list` shows one running container per app above. A listed
  container only means it started, not that its models loaded, so the probe below is the check.
- [ ] **Vision readiness probe.** Who: Chipo with the phone. It is bounded and stops the freeze
  on failure. `/health` reports only the configured providers, and F7 can pass on the rules
  parser without calling Vision, so neither of them proves the worker works.
  1. Note the time, then start a capture session on the phone in any room. Keep it running
     for 60 s, then stop it.
  2. Read the queue status. The token goes in on stdin and the output holds no token:
     ```
     sed -n 's/^DEMO_TOKEN=/Authorization: Bearer /p' ~/.env.demo \
       | curl -s -H @- "<api>/api/v1/vision/status"
     ```
  3. It passes when `latest_completed_captured_at` is set and later than the time you noted.
     That means at least one frame went through `analyze_frame` on the GPU worker and was
     stored as completed.
  4. Repeat step 2 every 30 s for at most 5 minutes after the capture stops. The first frames
     after a cold boot may time out (#44); later ones must complete. If none completes, stop
     the freeze: read `python -m modal app logs second-look-vision`, fix the cause, then
     redeploy.
  5. Optional: add one reference photo to a room on the phone. A `200` there means
     `embed_images` works too.
  - `latest_completed_captured_at` is kept in memory by one backend container. If it reads
    `null` right after a backend restart, capture again.
  - Paste the step 2 output and the times into the M5-INT-02 issue. This is the evidence for
    "health all warm".
- [ ] **Parser readiness**, only if the text worker was deployed above (#139). The C3 script
  alone does not prove it, because a parser failure falls back to the rules parser (§11). It
  is bounded and stops the freeze on failure.
  1. Wait until `python -m modal container list` shows the `second-look-text` container. Its
     cold start is longer than `PARSER_TIMEOUT_S`, so questions asked during it use rules.
  2. Ask one typed question on the phone ("Where are my keys?").
  3. It passes when `python -m modal app logs second-look` shows no
     `parser fallback to rules` line for that question, and `python -m modal app logs
     second-look-text` shows the `complete_json` call finishing. Chipo can also read
     `parser` on the newest `messages` row (expected `llm`).
  4. Retry once a minute for at most 5 minutes. If every attempt falls back, stop the freeze
     and read the logs. Or decide, with Text, to demo on the rules parser: then undeploy
     `second-look-text` with `python -m modal app stop second-look-text` and record that
     choice in the M5-INT-02 issue.
  - This question adds a `messages` row; F6 deletes it.

**F5. Token check.** Who: Chipo. The token is read from the file and never printed.
- [ ] The app's `EXPO_PUBLIC_DEMO_TOKEN` matches `DEMO_TOKEN` in `~/.env.demo`. Compare the
  two values without echoing them, for example by checking that their hashes are equal.
- [ ] A protected read with the token returns `200`:
  ```
  sed -n 's/^DEMO_TOKEN=/Authorization: Bearer /p' ~/.env.demo \
    | curl -s -o /dev/null -w "%{http_code}\n" -H @- "<api>/api/v1/rooms"
  ```
  The header comes in on stdin, so the token never appears in the command line or the output.
- [ ] The same request without a token returns `401`:
  ```
  curl -s -o /dev/null -w "%{http_code}\n" "<api>/api/v1/rooms"
  ```

**F6. Database reset and seed.** Who: **Chipo only**, on `public`. Agents never run this.
- [ ] Nothing else is capturing (no phone in a capture session).
- [ ] Reset and seed. The reset deletes sessions, frames, sightings, conversations, searches
  and messages; it keeps rooms and references:
  ```
  python scripts/reset.py --session-data --schema public --yes
  python scripts/seed.py --schema public
  ```
  Run this after F4's readiness probe and any other warm-up captures, because those add
  sightings that change the answers.

**F7. Demo check.** Who: anyone with the token file. Run it from the tag's checkout.
- [ ] Run it:
  ```
  python scripts/demo_check.py --url <api> --token-file ~/.env.demo
  ```
- [ ] `health` and `script` are PASS (exit 0). The script adds conversation rows only, which
  is fine.
- [ ] The warm-containers lines show no WARN; they read `min_containers` from the tag's
  `infra/` files. They cannot see a change made in the Modal dashboard, so F4's container
  list is the live check.
- [ ] Paste the output (it never contains the token) into the M5-INT-02 issue.
- F7 does not call the vision worker: its typed questions read the seeded sightings. Vision
  readiness is F4's probe.

**F8. Spend record.** Who: Chipo.
- [ ] Note in the M5-INT-02 issue the time the warm containers started (F4) and the spend so
  far. The limit itself was checked in F0, before anything warm started.

**F9. Record.**
- [ ] Set M5-INT-02 to COMPLETED in the tracker, with the tag, the SHA and links to the F1,
  F4 (readiness) and F7 output.
- [ ] Run `python scripts/tracker_counts.py --write`.
- [ ] Tick C5 when the rehearsal (M5-ALL-02) is also done.

## Post-demo (M5-INT-03)

Acceptance (tracker): no warm containers; old token rejected. Do it the same day: warm
containers bill until P3.

**P1. Scale back to zero in the repo.** Who: Chipo, through a normal PR.
- [ ] Revert F2: set `min_containers=0` in `infra/modal_vision.py` and `infra/modal_app.py`, the
  files #156 changed. PR #197 (open, for #185) adds a script for this section.
- [ ] Run `release_check.py` on the PR's head.
- [ ] Merge it.

**P2. Rotate the demo token.** Who: Chipo. The new value never goes in the repo, chat or a
log.
- [ ] Generate the new token straight into a new file. It is never printed and never
  appears on a command line or in shell history:
  ```
  python - <<'PY'
  import os, pathlib, secrets
  path = pathlib.Path.home() / ".env.demo.new"
  fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # fails if it exists
  with os.fdopen(fd, "w", newline="\n") as f:
      f.write("DEMO_TOKEN=" + secrets.token_urlsafe(24) + "\n")
  PY
  ```
  - `0o600` leaves the file readable by you only on macOS and Linux. On Windows the file
    inherits your user profile's permissions.
  - Keep the old `~/.env.demo` for P4.
- [ ] Upload the file to the secret. The value goes from the file to Modal and never through
  argv:
  ```
  python -m modal secret create second-look-demo --from-dotenv ~/.env.demo.new --force
  ```
  If the installed CLI has no `--from-dotenv` or no `--force` (check
  `python -m modal secret create --help`), update `modal`. Do not fall back to typing
  `DEMO_TOKEN=<new>` on the command line.
- [ ] Put the new value in the app's `EXPO_PUBLIC_DEMO_TOKEN` only if the app will keep being
  used. Copy it from the file in an editor, not through the terminal. The token is treated
  as public (§10).

**P3. Redeploy.** Who: Chipo. Run from a main checkout that includes P1.
- [ ] Redeploy the apps:
  ```
  python -m modal deploy infra/modal_app.py
  python -m modal deploy infra/modal_vision.py
  ```
  and `python -m modal deploy infra/modal_text.py` if it was deployed for the demo (#139).
  Containers read secrets at start, so the backend must be redeployed for the new token to
  apply.

**P4. Verify.** Who: Chipo.
- [ ] The old token returns `401` (run it from the old file):
  ```
  sed -n 's/^DEMO_TOKEN=/Authorization: Bearer /p' ~/.env.demo \
    | curl -s -o /dev/null -w "%{http_code}\n" -H @- "<api>/api/v1/rooms"
  ```
- [ ] The new token returns `200`: the same command with `~/.env.demo.new`.
- [ ] Then replace `~/.env.demo` with the new file and delete the old one.
- [ ] Wait for the scaledown window, then check `python -m modal container list`: no
  container is left running for `second-look`, `second-look-vision` or `second-look-text`. If one
  stays up, stop it with `python -m modal app stop <app>`, then redeploy when it is needed
  again.
- [ ] Optional: `python scripts/demo_check.py --url <api> --token-file ~/.env.demo --no-script`
  should show the WARN lines for `min_containers=0`, which is now the expected result.

**P5. Record.**
- [ ] Set M5-INT-03 to COMPLETED in the tracker, with the P4 status codes and the time of
  the empty container list.
- [ ] Run `python scripts/tracker_counts.py --write`.
