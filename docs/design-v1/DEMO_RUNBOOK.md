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
  `https://<workspace>--second-look-api.modal.run`.

**Scripts used.** Each is merged, or still open as a PR. Use the version on the tag.

| Script | PR | Used in |
|---|---|---|
| `scripts/release_check.py` | #134 | F1: the full offline regression, run twice on one commit |
| `scripts/demo_check.py` | #127 | F7: health, the C3 typed-recall script, `min_containers` in the repo, spend reminder |
| `scripts/latency_under_load.py` | #133 | F0, optional: M4-INT-01 latency evidence. It writes rows and spends GPU, so run it before the reset, never after |
| `scripts/smoke_deployed.py` | merged | Called by `demo_check.py`; on its own for a quick check |
| `scripts/reset.py`, `scripts/seed.py` | merged | F6: database reset and seed |

## Freeze (M5-INT-02, Checkpoint C5)

Acceptance (tracker): tag pushed; health all warm; spend limit verified.

**F0. Before the freeze.**
- [ ] M5-INT-01's dependencies (the M4 P0 tasks) are COMPLETED in the tracker.
- [ ] The PRs going into the demo are merged.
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
Today every app sets `min_containers=0`, so the first request after an idle spell waits for
a cold start: about 90-100 s for the vision GPU worker (#44).
- [ ] Open one PR that sets `min_containers=1` in:
  - `infra/modal_vision.py` (`VisionWorker`, L4 GPU; merged with #111/#119);
  - `infra/modal_app.py` (the `api` function, CPU);
  - the parser worker's Modal file, **if** the M2-TXT-02 parser worker is deployed by then.
    Until it is, `ModalTextClient.parse_question` uses the in-process rules parser
    (`backend/secondlook_api/providers.py`), and there is nothing to warm.
- [ ] Change nothing else in that PR. Once it is merged, run F1 again on the merge commit:
  that commit is the release candidate.
- One warm L4 bills all the time, even while idle. That is why F8 and the post-demo
  section exist.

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
- [ ] Deploy the parser worker the same way, if it exists (see F2).
- [ ] `python -m modal container list` shows one running container per app above.
- [ ] Wait about 2 minutes after the vision container appears, so the model load (DINOv2 and
  Qwen through vLLM) has finished.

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
  Run this after any warm-up captures, because those add sightings that change the answers.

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

**F8. Spend limit.** Who: Chipo.
- [ ] In the Modal workspace settings, a spend limit is set. It covers warm containers until
  the post-demo step, plus a margin.
- [ ] Note in the M5-INT-02 issue the limit and the time the warm containers started.

**F9. Record.**
- [ ] Set M5-INT-02 to COMPLETED in the tracker, with the tag, the SHA and links to the F1
  and F7 output.
- [ ] Run `python scripts/tracker_counts.py --write`.
- [ ] Tick C5 when the rehearsal (M5-ALL-02) is also done.

## Post-demo (M5-INT-03)

Acceptance (tracker): no warm containers; old token rejected. Do it the same day: warm
containers bill until P3.

**P1. Scale back to zero in the repo.** Who: Chipo, through a normal PR.
- [ ] Revert F2: set `min_containers=0` in the same files.
- [ ] Run `release_check.py` on the PR's head.
- [ ] Merge it.

**P2. Rotate the demo token.** Who: Chipo. The new value never goes in the repo, chat or a
log.
- [ ] Make a new token:
  ```
  python -c "import secrets; print(secrets.token_urlsafe(24))"
  ```
  Write it straight into a new `~/.env.demo.new` as `DEMO_TOKEN=<new>`. Keep the old file
  for P4.
- [ ] Overwrite the secret:
  ```
  python -m modal secret create second-look-demo DEMO_TOKEN=<new> --force
  ```
  If `--force` is not in `python -m modal secret create --help`, delete the secret in the
  dashboard and create it again. Clear the shell history line afterwards.
- [ ] Put the new value in the app's `EXPO_PUBLIC_DEMO_TOKEN` only if the app will keep being
  used. The token is treated as public (§10).

**P3. Redeploy.** Who: Chipo. Run from a main checkout that includes P1.
- [ ] Redeploy all three apps:
  ```
  python -m modal deploy infra/modal_app.py
  python -m modal deploy infra/modal_vision.py
  ```
  and the parser worker, if it exists. Containers read secrets at start, so the backend must
  be redeployed for the new token to apply.

**P4. Verify.** Who: Chipo.
- [ ] The old token returns `401` (run it from the old file):
  ```
  sed -n 's/^DEMO_TOKEN=/Authorization: Bearer /p' ~/.env.demo \
    | curl -s -o /dev/null -w "%{http_code}\n" -H @- "<api>/api/v1/rooms"
  ```
- [ ] The new token returns `200`: the same command with `~/.env.demo.new`.
- [ ] Then replace `~/.env.demo` with the new file and delete the old one.
- [ ] Wait for the scaledown window, then check `python -m modal container list`: no
  container is left running for `second-look`, `second-look-vision` or the parser app. If one
  stays up, stop it with `python -m modal app stop <app>`, then redeploy when it is needed
  again.
- [ ] Optional: `python scripts/demo_check.py --url <api> --token-file ~/.env.demo --no-script`
  should show the WARN lines for `min_containers=0`, which is now the expected result.

**P5. Record.**
- [ ] Set M5-INT-03 to COMPLETED in the tracker, with the P4 status codes and the time of
  the empty container list.
- [ ] Run `python scripts/tracker_counts.py --write`.
