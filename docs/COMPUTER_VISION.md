# SecondLook computer vision design and implementation guide

Decisions in `docs/design-v1/` take precedence over this document.

**Owner:** Ali Jebril · **Scope:** one home · **Status:** v1 design agreed on December 5, 2026. Implementation and performance are unverified.

SecondLook helps a person with memory difficulties recall where they last saw a belonging. A phone camera and microphone simulate smart glasses. A caretaker walks through the home once and names the rooms. During everyday use, the wearer looks around naturally. The software discovers visible items, describes their surroundings, and records when it saw them. When asked, the app gives the same answer aloud and in chat.

> “I last saw keys with a blue ring on the kitchen counter beside the fruit bowl at 2:10 p.m.”

**A sighting is evidence from a particular view at a particular time.** It does not prove ownership, that the wearer put the item down, or that it is still there. Room, item identity, and placement can be uncertain independently.

Examples illustrate the merged contract and are not model results.

## Contents

1. [Decisions and responsibilities](#1-decisions-and-responsibilities)
2. [End-to-end workflow](#2-end-to-end-workflow)
3. [Room setup and recognition](#3-room-setup-and-recognition)
4. [Frame selection and compute limits](#4-frame-selection-and-compute-limits)
5. [Item discovery and placement](#5-item-discovery-and-placement)
6. [Vision output and database handoff](#6-vision-output-and-database-handoff)
7. [Sighting history and spoken recall](#7-sighting-history-and-spoken-recall)
8. [Privacy and hosting dependencies](#8-privacy-and-hosting-dependencies)
9. [Implementation sequence and checks](#9-implementation-sequence-and-checks)
10. [Deferred work and references](#10-deferred-work-and-references)

## 1. Decisions and responsibilities

### Agreed v1 design

| Component | Decision |
|---|---|
| Home setup | Caretaker names rooms only. The app learns reference views. No one catalogs belongings, names furniture or marks locations. |
| Room recognition | DINOv2 Small (ViT-S/14) produces visual features. Application code matches them to references for the home. |
| Capture | Expo Camera samples one candidate per second during an active session. Upload each candidate for server-side screening and delete the temporary phone cache file per §8. |
| Selection | A fixed anchor every 10 seconds plus clear, changed views between anchors. Extra views never restart the timer. |
| Compute | Bounded queue. Start at **10 Qwen calls/minute**. Prefer a clear new view over a duplicate anchor under load. Compare with 5 and 3 calls/minute before choosing the operating cap. |
| Scene analysis | Qwen3-VL-4B-Instruct inspects selected views directly. One request can yield zero, one or many item sightings. |
| Persistence | Keep room references and structured sightings. No retained images, video, thumbnails, or image URLs. The phone cache is a temporary v1 exception. |
| Recall | Search by item and visible details, then recency. Give one plausible match at a time with its capture time. |

### Who owns what

| Owner | Responsibilities and handoff |
|---|---|
| **Ali · Vision / Spatial** | Define the frame inputs with integration. Implement server-side screening, room reference generation and matching, Qwen scene analysis, and normalization into the shared JSON format. Specify repeat and uncertainty rules with the backend owner. Provide runnable vision modules or worker, example inputs and outputs, dependencies, failure behavior, and findings from the agreed checks. |
| **Frontend / integration** | Connect Expo capture, upload and cache cleanup to the backend. Coordinate session and frame IDs, worker requests and shared contracts. Connect room setup, memory search, voice and chat. |
| **Storage / hosting** | Manage the database, worker deployment, approved data handling and cost limits. Apply the agreed sighting write rules. Verify the runtime and spending limits before live use. |
| **Text** | Own the phone voice adapter, speech-to-text, query parsing, follow-up wording and answer composition. The phone speaks the backend’s answer. |

These are responsibility boundaries. One teammate may cover multiple roles. Vision supplies structured evidence to the backend. The frontend and voice assistant do not need to call a specific model or understand its raw output.

## 2. End-to-end workflow

The microphone and camera are the only live sensor inputs. Object memory runs as the wearer moves. A spoken request can arrive later and use completed sightings without waiting for a new camera view.

```mermaid
flowchart TD
    A["Phone camera · 1 candidate per second"] --> B["Backend frame intake and internal screening · fixed 10 s anchors"]
    B --> C["Bounded queue · clear new view beats duplicate anchor"]
    C --> D["Internal analyze_frame · DINOv2 and Qwen"]
    R["Walkthrough reference upload"] --> S["Backend calls embed_images and stores embeddings"]
    S --> D
    D --> F["Backend validates FrameAnalysis by frame and capture time"]
    F --> G["Backend writes terminal status and eligible sightings"]
    H["Phone input · native speech, Whisper audio fallback, or typed"] --> I["Backend query · transcribe audio if needed, parse, search and compose"]
    G --> I
    I --> J["Show the answer in chat · play with expo-speech after the mic stops"]
```

Join room and item evidence using the frame and its capture time. A kitchen view analyzed after the wearer enters the bedroom still belongs to the earlier observation.

## 3. Room setup and recognition

### Caretaker walkthrough

1. Start a scan for one room. The caretaker supplies the name, including a personal name if useful, such as “Guest bedroom.” The backend assigns a stable UUID as the `room_id`.
2. Collect views from different positions and directions, including the doorway, inside the room and looking back toward the entrance. The caretaker does not have to describe what is in view.
3. Generate a DINOv2 Small embedding for each selected reference view. An embedding is a numerical description of visual features. The Small model supports a 384-number whole-view representation.
4. Associate several embeddings with the same room ID. End the scan before moving to the next room. Discard the source frames under the v1 capture policy.

The walkthrough builds a reference set for the existing model. It requires no per-home model training. Two bedrooms can have distinct IDs even though their room type is the same.

### Data needed to recognize a room

| Logical record | Contents | Purpose |
|---|---|---|
| `Rooms` | `room_id`, caretaker-chosen room name | Stable identity and the name used in answers. |
| `RoomReferences` | `room_id` and a visual embedding for each reference view | Multiple ways to recognize the same room. Keep caretaker-confirmed references distinguishable from later automatic additions. |

The database owner decides how to represent these logical structures. For one house, the discussed approach is to load a mapping of `room_id → list of embeddings` into memory. No `home_id`, bitmap, chain of images, specialized vector database, or 3D room model is needed. Renaming a room leaves its ID and earlier sightings intact.

### Everyday matching

1. Generate an embedding for the current view using the same model as setup.
2. Compare it with the saved reference views using cosine similarity. Check the best matching room against the next-best **different room**.
3. Look for a strong match, a clear lead, and agreement across recent views. Update the current room estimate when the evidence supports a change. An extra view can reveal a transition before the next anchor.
4. Return unknown when the view is too weak or ambiguous. A close-up of a tabletop, similar bedrooms, or a room missing from setup should not force a match. Weak-match rejection cannot guarantee that every unscanned room will be recognized as unfamiliar.

The room match describes the scene in view. An object beyond a doorway may be in a different room from the wearer. Assign the room to each sighting only when supported. The nullable `room_match_score` on the frame measures similarity. Each sighting carries its own room evidence.

### Keeping rooms recognizable

The agreed direction is to preserve the room ID and original references as furnishings or lighting change. The proposed refresh method adds a limited number of recent views only when several views still match the caretaker-confirmed references strongly. A series of automatic matches alone should not relabel a room. If a major rearrangement makes a room persistently uncertain, the caretaker can refresh just that room.

**Open parameters** include the number of references, similarity threshold, required lead over the next room, number of agreeing views, and automatic refresh frequency and limit. No numerical thresholds or accuracy results have been agreed.

## 4. Frame selection and compute limits

### Three different rates

| Stage | Starting behavior | What the number means |
|---|---|---|
| Candidate capture and upload | 1 per second | About 60 views/minute reach server screening while capture and upload are working. |
| Scheduled anchors | 1 every 10 seconds | Six scheduled views/minute drawn from the candidate stream. |
| Qwen inference | At most 10 calls/minute initially | If all six anchors run, up to four additional views fit. One call can describe many items. |

An anchor is a regularly scheduled opportunity to inspect a scene even when the change check notices nothing. For example, select an anchor at 0 seconds, a clear changed view at 6 seconds and the next anchor at 10 seconds. Process selected views as they arrive. There is no need to wait for a window to end.

### Screening and queue behavior

1. The server uses inexpensive OpenCV checks on small copies of incoming views. Compare changes across the scene and in smaller regions, so a change on part of a counter has a chance to register.
2. Group near-duplicate views and favor a sharp, well-lit candidate. A head turn may change almost every sampled view. The screening step detects visual differences without identifying the items.
3. Keep enough detail in the selected frame for small-object analysis. Discard unused candidates. Admit clear new views and scheduled anchors to the bounded queue.
4. If work accumulates, discard near-duplicates first. A scheduled anchor that repeats the previous scene can yield to a clear new view. Keep the next anchor on schedule.
5. Process selected views asynchronously. Release frames after processing, rejection, or expiry. Only validated results go to the database.

**Capture and inference are separate.** The fixed timer does not guarantee an inference for every anchor. A queue absorbs bursts but cannot sustain more incoming work than the worker can finish. Queue depth, expiry and screening thresholds remain open under O5.

A short delay can be acceptable because the wearer may ask minutes or hours later. A skipped glimpse cannot be recovered. Keys visible for two seconds may appear in sampled frames and still be missed because of blur, screening, queue pressure, or Qwen overlooking them.

## 5. Item discovery and placement

Qwen3-VL-4B-Instruct examines the selected scene without a required detector label or object list. This lets an item first seen after the walkthrough become searchable. DINOv2 supplies room evidence. The caretaker supplies none of the item, surface or landmark descriptions.

For each clearly visible portable item, ask Qwen for the item type, distinguishing details and the most specific location the view supports. Furniture and nearby landmarks can describe the spot without becoming separately enrolled places. For example, the type may be “glasses,” the detail “black frames,” and the location “on the desk beside the monitor.”

| Evidence | What to record |
|---|---|
| Item, room and placement are clear | Include the room and a short supported location description. |
| Item and placement are clear, and the room is plausible but uncertain | Include the supported location and room ID with `room_tentative: true`. |
| Item and placement are clear, but no room is supported | Keep the supported surface or landmark in `location` and set `room_id: null`. |
| Item and room are clear, but no useful location clue is visible | Omit the item. A known room alone does not satisfy the required `location` field. |
| Item is visible against a surface or in someone’s hand | Omit the item if the view lacks a supported location clue. Avoid inferring contact or that someone left it there. |
| Item cannot be identified reliably | Omit the identification. |

If no item qualifies, return `status: "completed"` with `sightings: []`. Reserve `status: "failed"` for analysis failures.

The application can use agreement across nearby views when available. Repeated descriptions can still be wrong. A bounding box locates something within an image and does not establish depth, contact, or a permanent position in the home.

**Clutter is a known limitation.** One request can describe five objects on a counter. The backend can save all five eligible sightings in one transaction. If Qwen misses a sixth object behind a bowl, a later view can add it. An omission provides no evidence that a previously seen object disappeared.

### Why this model combination

DINOv2 gives the app features for matching a particular room in this home. Qwen can describe unfamiliar belongings and relationships in ordinary language. The standard COCO detector label set omits keys, eyeglasses and wallets. Requiring a detection from that label set could prevent those items from reaching scene analysis. ByteTrack follows nearby detections and cannot establish permanent identity across visits.

Option B therefore uses Qwen directly and leaves additional detectors and tracking out of the required v1 path. This is a scope decision. The models have not demonstrated better recall, placement accuracy or speed than the alternatives on the team’s setup.

## 6. Vision output and database handoff

### Shared observation format

The internal vision worker returns one `FrameAnalysis` per analyzed frame. Each eligible item is a `VisionSighting`. See [MASTER_SPEC §7.3](design-v1/MASTER_SPEC.md#73-shared-models).

| Field | Scope | Meaning |
|---|---|---|
| `frame_id` | Frame | Client-generated UUID v4. Reuse it when retrying the same submission. |
| `session_id` | Frame | Server-generated capture session UUID v4. |
| `captured_at` | Frame | Capture time in ISO 8601 with an offset. |
| `status` | Frame | `completed` or `failed`. |
| `room_match_score` | Frame | Nullable scene similarity. It does not measure probability or item confidence. |
| `refs_version` | Frame | Integer version of the room references used. |
| `model` | Frame | Name of the analysis model. |
| `sightings` | Frame | List of eligible item observations. An empty list is valid on completion. |
| `error` | Frame | Optional error text with no media data. Defaults to `null`. |
| `item` | Sighting | Lowercase, trimmed item type of 1–40 characters. |
| `detail` | Sighting | Visible distinguishing details up to 80 characters, or `null`. |
| `room_id` | Sighting | Supported room UUID, or `null` if no room is supported. |
| `room_tentative` | Sighting | Defaults to `false`. Use `true` for a plausible but uncertain room. |
| `location` | Sighting | Required, nonempty supported surface or landmark description of 1–120 characters. |
| `bbox` | Sighting | Optional `[x1, y1, x2, y2]` image coordinates, each normalized to 0–1. Defaults to `null`. |

### Illustrative JSON

In this illustration, the kitchen UUID is supported for the keys and tentative for a remote visibly resting on a shelf beside the doorway. The glasses are visible beyond a doorway, where a dresser is visible but the room is unknown. The mug has no supported location clue and is omitted.

```json
{
  "frame_id": "69741413-a4b1-4904-80ef-c7dd118825c7",
  "session_id": "2016a2e3-8e39-4efc-b9a8-07f8347ed8d7",
  "captured_at": "2026-12-05T14:10:00-06:00",
  "status": "completed",
  "room_match_score": 0.91,
  "refs_version": 2,
  "model": "Qwen3-VL-4B-Instruct",
  "sightings": [
    {
      "item": "keys",
      "detail": "blue key ring",
      "room_id": "7791a36c-43d5-43bc-96fc-4e9791510dbc",
      "room_tentative": false,
      "location": "on the counter beside the fruit bowl",
      "bbox": [0.21, 0.54, 0.32, 0.67]
    },
    {
      "item": "remote",
      "detail": "black",
      "room_id": "7791a36c-43d5-43bc-96fc-4e9791510dbc",
      "room_tentative": true,
      "location": "on the shelf beside the doorway"
    },
    {
      "item": "glasses",
      "detail": "black frames",
      "room_id": null,
      "location": "on the dresser"
    }
  ],
  "error": null
}
```

If the mug were the only visible item, the frame would still complete with no sightings.

```json
{
  "frame_id": "5dc64580-8eab-424a-aae5-50dd05bb5852",
  "session_id": "2016a2e3-8e39-4efc-b9a8-07f8347ed8d7",
  "captured_at": "2026-12-05T14:10:10-06:00",
  "status": "completed",
  "room_match_score": 0.91,
  "refs_version": 2,
  "model": "Qwen3-VL-4B-Instruct",
  "sightings": []
}
```

### Validation and writes

- The worker uses schema-forced JSON for Qwen, joins room and item evidence from the same view, and normalizes it to `FrameAnalysis`. The frame ID, session ID and timestamp come from the request.
- The backend revalidates the result and checks that the frame and session IDs match. Invalid results are failures. Valid JSON still needs accurate visual evidence.
- The backend claims each frame ID atomically and writes eligible sightings and terminal frame status in one transaction. Only the backend writes to the database.

### Public API and internal calls

[ADR-0003](design-v1/adr/0003-internal-model-calls.md) supersedes the earlier public identify, describe and observation-write routes. [MASTER_SPEC §7.2](design-v1/MASTER_SPEC.md#72-public-http-api) lists the public routes under `/api/v1`.

| Interface | Role |
|---|---|
| `POST /rooms` and `PATCH /rooms/{room_id}` | Create or rename a caretaker-named room. |
| `POST /rooms/{room_id}/reference-frames` | Upload walkthrough views for transient processing and embedding storage. |
| `POST /vision/sessions` and `POST /vision/frames` | Start capture and submit each candidate once, with the same frame ID on retry. A 202 is an intake result. |
| `GET /observations` and `GET /observations/{sighting_id}` | Read saved sightings. |
| Earlier `POST /vision/rooms/identify` and `POST /vision/describe` | Superseded. The backend calls `analyze_frame` for room matching and item description. |
| Earlier `POST /observations` | Superseded. The backend saves validated sightings internally. |

The backend calls `screen` in-process and `analyze_frame` and `embed_images` via Modal `.remote()` with the live provider. Mock providers use the same interfaces. [MASTER_SPEC §7.4](design-v1/MASTER_SPEC.md#74-internal-function-signatures-python-agreed)

## 7. Sighting history and spoken recall

### Write rules

Save the first clear sighting of an item in a glance and skip obvious repeats. A glance ends after about 10 seconds without seeing that item, on a room change, or when the session stops. Update `last_seen_at` once at the end using the latest matching capture time. An out-of-order result cannot move it backward, and `first_seen_at` stays fixed.

The strict merge requires the same session and item, the same non-null room and normalized location, matching visible detail, consecutive analyzed frames, and an earlier `last_seen_at` within 60 seconds. Two sightings from one frame cannot merge with one another or update the same earlier row. See [MASTER_SPEC §7.6](design-v1/MASTER_SPEC.md#76-write-semantics-agreed-from-review-a1a3-x2-x4-feedback-and-c1).

| Situation | Database behavior |
|---|---|
| Obvious repeat in the same glance | Skip repeat writes and update the saved sighting once at glance end. |
| Remote moves from couch to shelf | Preserve the couch sighting and add a shelf sighting. |
| Similar items, ambiguous identity or a later separate glance | Preserve separate sightings. Two items in one frame can share a label. |
| Item leaves view, or the model misses it | End the glance after the timeout if the item stays out of view. Preserve sighting history. |

### Read rules and audio handoff

1. Use native recognition (`expo-speech-recognition` in a development build) as the planned primary, subject to the demo-phone test. The fallback records with `expo-audio`, discloses the upload and uses server-side faster-whisper. Typed input is always available. All three use `POST /api/v1/assistant/query`. [ADR-0004](design-v1/adr/0004-voice-input-paths.md)
2. Parse the question with the validated LLM-first parser and rules fallback, then rank completed sightings by requested attributes and recency. If the item is unclear, ask a neutral clarification such as “Do you mean the keys?”
3. The backend composes one answer using the sighting’s latest seen time in the household timezone. With a tentative room, say “I last saw the black remote on the shelf beside the doorway, probably in the kitchen, at 2:10 p.m.” With an unknown room, say “I last saw black glasses on the dresser at 2:10 p.m.”
4. The phone displays the answer and plays the same sentence with `expo-speech` after the mic stops.
5. For “Those aren’t mine,” continue the current search, skipping entries that would repeat the same spoken answer. Say when there is no further match. The response can mention queued or running frames.

## 8. Privacy and hosting dependencies

### Where frame bytes exist

| Stage | Agreed handling |
|---|---|
| Phone | Expo Camera creates a temporary cache file in v1. Delete the cache file after a 202 or 4xx, or after the final failed retry. Clean up on interruption and app restart. Apply the same cleanup to reference uploads. No gallery, retained snapshot or thumbnail. |
| Server screening | Every sampled candidate leaves the phone. Screen in memory and promptly release rejected views. |
| Queue and model worker | Pending and selected frames stay in memory. Discard them after processing or expiry. No image bytes in logs or disk-backed retries. |
| Database and chat | Keep numerical room references and sighting metadata. Neither Supabase nor chat receives a saved image or image URL. |

**What “no saved images” means in v1.** Expo Camera briefly writes to the phone cache. Server-side processing keeps frames in memory. The cleanup rule is specified in [MASTER_SPEC §11](design-v1/MASTER_SPEC.md#11-error-handling-and-fallback-behavior) and needs device verification. A truly memory-only phone path is deferred.

Server-side screening uses bandwidth even for views that never reach Qwen. The review estimated roughly 0.5 Mbit/s or 200 MB/hour at one candidate per second. Actual usage, phone heat, battery life and uninterrupted capture are unmeasured. The demo assumes an active camera session. Background capture is not an established capability.

### Model and hosting handoff

| Component | Role and dependency |
|---|---|
| [DINOv2 Small](https://github.com/facebookresearch/dinov2) | ViT-S/14, `dinov2_vits14`, for visual embeddings. Standard DINOv2 code and weights are Apache 2.0. |
| [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct) | Selected vision-language model for scene analysis. Apache 2.0 weights. Qwen specifies `vllm >= 0.11.0` when serving this model with vLLM. |
| OpenCV | Server-side screening and preprocessing. Item identification is Qwen’s responsibility. |
| Modal | Deployment target in the updated review. The teammate-reported vLLM 0.10.1.1 setup ran Qwen2.5-VL. Re-pin the runtime and retest Qwen3-VL-4B-Instruct. |

Integration verifies the pinned runtime and checks whether Modal permits processing household frames before live use. The configured limits are $35 for usage and $5 for spend, with notification to Chipo. [ADR-0001](design-v1/adr/0001-modal-compute.md)

If the Qwen3-VL runtime fails, the agreed contingency is Qwen2.5-VL-7B-AWQ on the same host, with Vision approval and the same contract and proof test. [ADR-0002](design-v1/adr/0002-vision-option-b.md)

## 9. Implementation sequence and checks

### Ali’s work and integration points

The sequence below organizes the work already discussed. It describes intended deliverables and does not imply that any module, endpoint or test is complete.

| Step | Vision work | Handoff or check |
|---|---|---|
| 1. Share the contract | Provide the frame and sighting examples, including empty and uncertain results. | Integration can use mock responses while the worker is being built. Validate fixtures against the shared contracts once M1-INT-01 lands. |
| 2. Support setup | Generate and associate embeddings with a named room, then compare later views to the references. | Backend provides room IDs and reference storage. Check a return visit from a different angle and a weak or ambiguous match. |
| 3. Select views | Implement OpenCV screening, the fixed anchor schedule and a bounded Qwen queue. | Frontend supplies timestamped candidates. Hosting provides the worker. Check that an extra view does not move the next anchor. |
| 4. Produce sightings | Run Qwen on selected views. Validate and combine results with room evidence from capture time. | Return multiple eligible sightings from a single frame. Leave unsupported rooms unset and exclude items without a supported location. |
| 5. Connect memory and answers | Check duplicate submissions, continuous-glance repeats and clearly different sightings with the backend owner. | Follow one item from the live feed to a spoken question, a retrieved sighting, and matching chat and voice answers. |
| 6. Compare call limits | Evaluate missed items and queue delay on the same walkthrough at the agreed caps. | Share recall, delay and resource measurements with integration and hosting before choosing a lower cap. |

### Agreed cap comparison

Keep capture at 1 fps and the anchor timer at 10 seconds. Compare **10, 5 and 3 Qwen calls/minute** on the same walkthrough.

| Measure | What it answers |
|---|---|
| Item recall | How many items known to be visible on the walkthrough were found at each cap? |
| Capture-to-searchable delay | How long until a sighting can be retrieved? Does the backlog grow? |
| GPU time and Modal cost per hour of wearing | What compute or cost is saved at each lower cap? |
| Upload bandwidth and phone battery | Does resource use stay similar as expected when capture and upload remain at 1 fps? |

**Agreed selection rule:** choose the lowest cap that keeps recall within five percentage points of the 10/minute result. The comparison alone cannot establish that the 10/minute baseline finds enough items.

**Capacity constraint:** six anchors are scheduled each minute. Caps of five and three cannot analyze every scheduled anchor, even with zero extra views. Under load, a clear new view beats a duplicate anchor. Extra views leave the next scheduled anchor fixed. The reviewed estimates of 0.02–0.05 seconds for screening and 2–4 seconds for Qwen are unverified.

### Representative cases from planning

| Case | What the team needs to learn |
|---|---|
| Look down at an item, then cross a doorway | Can a time-aligned room match survive a close-up without assigning the next room to the previous view? |
| Revisit a similar bedroom or move furniture | Does the correct room retain its ID, or does the app return unknown and allow a room-specific refresh? |
| Glance at keys for two seconds | Was a useful view sampled, selected and analyzed? Did Qwen identify the keys? |
| Carry glasses past a desk, then put them on a shelf | Can the app omit the unsupported desk placement and later describe the shelf? |
| Several items together, including lookalikes | Are distinct sightings preserved, with one plausible match offered at a time? |
| Retry a frame or finish it late | Does history avoid duplicate batches and still reflect capture order? |

Finding a mobile phone as the only demonstration item would demonstrate integration. It would leave small-item recall, surface accuracy and difficult room matches unverified. No test results or minimum accuracy threshold were established in planning.

## 10. Deferred work and references

### Outside the agreed v1 vision path

- **Automatic room naming and discovery without a walkthrough** are later possibilities. Caretaker setup remains required.
- **Live geolocation, directional guidance, XYZ coordinates, SLAM and 3D mapping** are outside the last-seen feature. The v1 location is a supported surface or landmark description, with a room when evidence supports one.
- **YOLOE** is a possible v2 trigger for priority items. It would supplement Qwen without blocking discovery of unlisted items. A second detector would not prove placement. The reviewed Ultralytics implementation would introduce an AGPL-3.0 license consideration. YOLO and ByteTrack are not required for v1.
- **On-phone screening and truly memory-only capture** using a native frame processor such as `react-native-vision-camera` in a development build are deferred to v2.
- **Facial recognition and “Who is this?”** are a separate project feature. No face model or implementation is selected in this guide.
- **Persistent object identity, removal detection and object-state tracking** are outside the required workflow.
- **A 30-day retention job** is deferred. Public feedback, hide and delete routes and thumbnails are superseded proposals.

### Source notes

The [master spec](design-v1/MASTER_SPEC.md), [C1 decisions](design-v1/signoff/DECISIONS.md) and [accepted ADRs](design-v1/adr/) govern this guide. The implementation sequence is in the [roadmap](design-v1/IMPLEMENTATION_ROADMAP.md).

Technical references support model and platform details. They do not establish SecondLook’s performance.

- [DINOv2 model repository and license](https://github.com/facebookresearch/dinov2) · [Small model dimensions](https://huggingface.co/facebook/dinov2-small/blob/main/config.json)
- [AnyLoc visual place recognition](https://github.com/AnyLoc/AnyLoc) uses an additional feature aggregation step. Its results do not validate the simpler room matcher proposed here.
- [Qwen3-VL-4B-Instruct model card and license](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct) · [Qwen3-VL deployment requirements](https://github.com/QwenLM/Qwen3-VL)
- [Standard COCO labels](https://github.com/ultralytics/ultralytics/blob/main/ultralytics/cfg/datasets/coco.yaml) · [ByteTrack](https://github.com/FoundationVision/ByteTrack) · [Ultralytics licensing](https://github.com/ultralytics/ultralytics)
- [Expo Camera cache behavior](https://docs.expo.dev/versions/latest/sdk/camera/) · [Modal pricing and free credits](https://modal.com/pricing)
