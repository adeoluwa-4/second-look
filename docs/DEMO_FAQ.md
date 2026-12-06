# Second Look: judge FAQ

Short answers to the questions judges usually ask, each with its source. Status is as of
2026-12-06; the live environment can change after that, and its log is
[#157](https://github.com/adeoluwa-4/second-look/issues/157). The overview and architecture are
in the [README](../README.md); the 3-minute demo is [DEMO_SCRIPT.md](design-v1/DEMO_SCRIPT.md).

## Privacy

**Do you store photos, video or audio?** No. Frames and room photos are held only in server
memory and released after the frame is skipped, analysed, expired or failed. Our code never
writes them to the database, logs or disk. Room photos become 384-number DINOv2 vectors and the
photos are dropped. The app records no audio: questions come from iPhone keyboard dictation or
typing, and iOS may process dictation on Apple's servers depending on device settings.
Sources: [MASTER_SPEC §10](design-v1/MASTER_SPEC.md#10-security-and-privacy),
[ADR-0006](design-v1/adr/0006-no-media-persistence.md), [ADR-0004](design-v1/adr/0004-voice-input-paths.md).

**Does anyone else keep the images?** Yes, our host may. Modal keeps the inputs of function
calls, and of Web Functions such as our backend, encrypted for up to 7 days, then deletes them.
So a frame may be kept twice: as the upload to our backend and as the call to the vision worker
(once per attempt if it is retried). Modal's docs do not say outright that a Web Function's HTTP
body is its input; we assume it is. Removing these copies is a known follow-up, not built.
Because of this we use only staged rooms and consenting team members, with no health data and no
face or person recognition. Sources: [#162](https://github.com/adeoluwa-4/second-look/pull/162),
§10 "Modal retention (#145)" and "Zero-retention option".

**What is stored?** Text sightings (item, detail, room, place, time), room vectors, frame status
rows, and the questions asked with their answers (`messages.transcript`, at most 2000
characters, and `messages.answer`, at most 500). Sources: §10 "Question text",
[PRIVACY_AUDIT.md](design-v1/PRIVACY_AUDIT.md).

**How do you know?** `scripts/privacy_audit.py` checks the migrations, log calls, server code,
Modal Volumes and Git for media. Its offline run with the no-spool tests has no FAIL
([PRIVACY_AUDIT.md](design-v1/PRIVACY_AUDIT.md)). The live database run comes after the live
walkthrough (tracker M3-INT-04, in review).

**Does it recognise people?** No. A "who is this" question gets *"Sorry, I can't recognize
people yet."* (`text/secondlook_text/compose.py`). Person recognition is deferred (§14.4).

## Accuracy

**How accurate is the vision model?** One real-model run of Qwen3-VL-4B-Instruct on a Modal L4
against 20 labelled photos ([#59 results](https://github.com/adeoluwa-4/second-look/issues/59#issuecomment-7457135393),
tracker M2-VIS-05):

| Metric | Result |
|---|---|
| Recall | 100% (17/17 labelled sightings) |
| Invented items | 5 in 20 frames (0.25 per frame) |
| Surface accuracy | 94% (16/17) |
| Seconds per frame | 2.01 s, warm worker |
| JSON validity | 100% (20/20) |

Read it with these limits:
- **Small, synthetic set.** All 20 photos are AI-generated, so the numbers predict real photos
  less well ([#59](https://github.com/adeoluwa-4/second-look/issues/59#issuecomment-7456698437)).
- **Three invented items were the traps** the set was built to catch: keys held in a hand, a
  calculator reported as a remote, and an empty glasses case reported as glasses. The other two
  (candle, sweater) are not demo items. The prompt and location filter were changed for the
  traps after this run (#211, #213); the re-run is still due
  ([#194](https://github.com/adeoluwa-4/second-look/issues/194)), so the table above is from
  the earlier prompt.
- **Room matching was not measured**: the run had no rooms set up yet (`refs_version` 0).

**How accurate are the answers?** The 13 scripted C3 conversations (19 steps) passed 13/13 on
the deployed backend on seeded data, with the rules parser and the real answer composer
([#109](https://github.com/adeoluwa-4/second-look/issues/109#issuecomment-7454358628)). They also
run in CI (`tests/e2e/test_typed_recall.py`).

**What if it is wrong?** "Those aren't mine" gives the next distinct match, then *"I don't have
another match."* Answers always say "last seen" with a time, never that an item *is* somewhere
or whose it is ([NFR-5](design-v1/MASTER_SPEC.md#4-non-functional-requirements), FR-11). A room
supported by fewer than 2 of the last 3 views is said as "probably in the kitchen". Valid JSON
does not prove an item is real (§14.1), which is why the answer is worded as a sighting.

## Speed

| What | Number | Status |
|---|---|---|
| Question to answer, warm | ≤ 2 s target (NFR-1) | **Not measured yet** under vision load (tracker M4-INT-01; `scripts/latency_under_load.py` is ready) |
| Vision analysis per frame | 2.01 s warm; 20 photos in 41 s | Measured ([#59](https://github.com/adeoluwa-4/second-look/issues/59#issuecomment-7457135393), [#157](https://github.com/adeoluwa-4/second-look/issues/157#issuecomment-7457135180)) |
| GPU cold start | 96.3 s for the first frame, including the start | Measured ([#157](https://github.com/adeoluwa-4/second-look/issues/157#issuecomment-7457135180)); about 90-100 s in #44 |
| Capture to searchable | ≤ 30 s target (NFR-2) | **Not measured** (cap test M4-VIS-01 deferred, #152) |
| LLM parser wait | 1.5 s (`PARSER_TIMEOUT_S`), then the rules parser answers | Setting (`shared/secondlook_shared/config.py`) |

By default the backend sends at most 10 frames a minute to the vision model (`qwen_cap_per_min`), after
screening out blurry and repeated frames on the CPU. For the demo freeze, `main` keeps one
backend container and one GPU container warm (`min_containers=1`,
[#156](https://github.com/adeoluwa-4/second-look/pull/156)), so judges never wait for a cold
start; both go back to 0 right after judging (runbook P1).

## Cost

**What does it cost to run?** It runs inside Modal's free credits and Supabase's free tier
(NFR-3). Modal has a usage limit of $35 and a spend limit of $5 (ADR-0001, tracker M1-INT-08).
The vision worker's spend on 2026-12-06, for all three of that day's worker runs including the
20-photo proof run, was $0.1495, covered by credits
([#157](https://github.com/adeoluwa-4/second-look/issues/157#issuecomment-7457135180)). Modal
bills per second while a container runs, and there is one GPU at most (`max_containers=1`).
During the demo freeze the warm L4 bills even when idle, about $0.80 an hour (a team estimate,
not checked against Modal's price list), which is why it is warm only around judging
([infra/README.md](../infra/README.md)).

## What is real and what is not

| Part | Status on `main` |
|---|---|
| Vision worker (Qwen3-VL-4B + DINOv2 on a Modal L4) | Real models, run on the 20-photo proof set (#59) |
| Backend: screening, queue and cap, search, answer sentence, database writes | Real code. The deployed backend was last logged at `ceec632`, the C3 build; the freeze redeploys it (#157, DEMO_RUNBOOK) |
| Question parsing | Rules parser with aliases. The LLM parser is on `main` but its Modal app is not deployed for the demo (#139), so the rules answer, as in C3 |
| Answer wording | Fixed templates, never written by a model (ADR-0005) |
| Database contents for the remote and spare answers | **Seeded**: three rooms and eight sightings (`scripts/seed.py`). The live keys beat comes from the camera; the remote beats use the seed (DEMO_SCRIPT "Fallbacks") |
| Proof photos | AI-generated, kept outside Git |
| Live walkthrough on the deployed stack (C4) | **Not done yet** (tracker M3-ALL-02). The in-process run of the §12.2 cases uses mock vision (`tests/e2e/test_walkthrough.py`) |
| CI and local runs | Mock providers, no GPU or secrets ([ADR-0007](design-v1/adr/0007-contract-first-monorepo.md)) |
| Phone app | Expo Go. Fake mode (canned data) is the default for development; real mode calls the backend (`app/README.md`) |

## Key decisions

The full records are in [design-v1/adr/](design-v1/adr/README.md).

| ADR | Decision | Main trade-off |
|---|---|---|
| [0001](design-v1/adr/0001-modal-compute.md) | Backend (CPU) and model workers (GPU) on Modal | Free credits and per-second billing, against cold starts and finite credits. The ADR planned an L40S for the demo; `main` deploys an L4 |
| [0002](design-v1/adr/0002-vision-option-b.md) | Screen frames on the CPU, match rooms with DINOv2, describe items with Qwen3-VL-4B | Open-set items and places in one model call, against missing brief glimpses (no detector, no tracker) |
| [0003](design-v1/adr/0003-internal-model-calls.md) | Models are internal functions; the backend is the only database writer | One place for the cap and validation; no public route can write fake sightings or spend GPU credits |
| [0004](design-v1/adr/0004-voice-input-paths.md) | Voice is iPhone keyboard dictation in Expo Go, plus typing | No audio in the app and no custom build, against two taps to start dictation |
| [0005](design-v1/adr/0005-llm-first-parser.md) | The parser returns only `{intent, item, attributes}`, copied from the question, with a rules fallback; templates write the answer | Handles messy phrasing without letting a model invent an answer |
| [0006](design-v1/adr/0006-no-media-persistence.md) | Store text sightings and room vectors only, never images or audio | Privacy and storage, against no visual evidence for debugging; Modal's 7-day retention still applies |
| [0007](design-v1/adr/0007-contract-first-monorepo.md) | One repo, shared Pydantic contracts, a mock beside every real component | Three people work in parallel without GPUs, against shared files needing review |
