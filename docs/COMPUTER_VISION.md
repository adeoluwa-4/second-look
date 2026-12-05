# SecondLook computer vision design and implementation guide

**Owner:** Ali Jebril · **Scope:** one home · **Status:** v1 design agreed on December 5, 2026. Implementation and performance are unverified.

SecondLook helps a person with memory difficulties recall where they last saw a belonging. A phone camera and microphone simulate smart glasses. A caretaker walks through the home once and names the rooms. During everyday use, the wearer looks around naturally. The software discovers visible items, describes their surroundings, and records when it saw them. When asked, the app gives the same answer aloud and in chat.

> “I last saw keys with a blue ring on the kitchen counter beside the fruit bowl at 2:10 p.m.”

**A sighting is evidence from a particular view at a particular time.** It does not prove ownership, that the wearer put the item down, or that it is still there. Room, item identity, and placement can be uncertain independently.

The **Resolution** and **Message to the Option B owner** in the updated review govern v1. They supersede conflicting proposals earlier in that review and in the original project handoff. This guide separates agreed behavior from implementation choices that remain open. Examples illustrate the contract and are not model results.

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
| Capture | Expo Camera samples one candidate per second during an active session. Upload each candidate for server-side screening and delete the temporary phone cache file immediately after upload. |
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
| **Storage / hosting** | Manage the database, worker deployment, approved data handling and cost limits. Apply the agreed sighting write rules. Verify that the selected models can run within the free-only constraint. |
| **Audio / AI** | Handle microphone input, speech-to-text, intent, follow-up questions and speech output. Use retrieved sightings for the answer. |

These are responsibility boundaries. One teammate may cover multiple roles. Vision supplies structured evidence to the backend. The frontend and voice assistant do not need to call a specific model or understand its raw output.

## 2. End-to-end workflow

The microphone and camera are the only live sensor inputs. Object memory runs as the wearer moves. A spoken request can arrive later and use completed sightings without waiting for a new camera view.

```mermaid
flowchart TD
    A["Phone camera · 1 candidate per second"] --> B["Server screens views and selects anchors"]
    B --> C["Selected views with capture times"]
    C --> D["DINOv2 room matching"]
    R["Caretaker room references"] --> D
    C --> E["Bounded queue and Qwen analysis"]
    D --> F["Validate and combine results by frame"]
    E --> F
    F --> G["Backend saves sightings"]
    H["Microphone and speech recognition"] --> I["Interpret request and search sightings"]
    G --> I
    I --> J["One answer in chat and speech"]
```

The branches describe responsibilities. They do not prescribe separate services or a fixed DINOv2 call rate. **Join the results using the frame and its capture time.** A kitchen view analyzed after the wearer enters the bedroom still belongs to the earlier observation.

## 3. Room setup and recognition

### Caretaker walkthrough

1. Start a scan for one room. The caretaker supplies the name, including a personal name if useful, such as “Guest bedroom.” The app assigns a permanent UUID as the `room_id`.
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

The room match describes the scene in view. An object beyond a doorway may be in a different room from the wearer. Assign the room to each sighting only when supported. A `room_match_score` measures similarity and is not a probability or an item-confidence score.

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

**Capture and inference are separate.** The fixed timer does not guarantee an inference for every anchor. A queue absorbs bursts but cannot sustain more incoming work than the worker can finish. Queue length, expiry, screening thresholds and the exact overload policy for distinct views remain open.

A short delay can be acceptable because the wearer may ask minutes or hours later. A skipped glimpse cannot be recovered. Keys visible for two seconds may appear in sampled frames and still be missed because of blur, screening, queue pressure, or Qwen overlooking them.

## 5. Item discovery and placement

Qwen3-VL-4B-Instruct examines the selected scene without a required detector label or object list. This lets an item first seen after the walkthrough become searchable. DINOv2 supplies room evidence. The caretaker supplies none of the item, surface or landmark descriptions.

For each clearly visible portable item, ask Qwen for the item type, distinguishing details and the most specific location the view supports. Furniture and nearby landmarks can describe the spot without becoming separately enrolled places. For example, the type may be “glasses,” the detail “black frames,” and the location “on the desk beside the monitor.”

| Evidence | What to record |
|---|---|
| Item, room, surface and landmark are clear | Include the room and a short placement description. |
| Item and room are clear, placement is uncertain | Keep the room. Use `null` for location. |
| Item and surface are clear, room is uncertain | Keep the supported description. Use `null` for the item’s room. |
| Item is visible against a surface or in someone’s hand | Do not infer contact or that it was left there. Omit unsupported placement. No ongoing held, moved or discarded state is required. |
| Item cannot be identified reliably | Omit the unsupported identification. An empty sightings list is valid. |

The application can use agreement across nearby views when available. Repeated descriptions can still be wrong. A bounding box locates something within an image and does not establish depth, contact, or a permanent position in the home.

**Clutter is a known limitation.** One request can list five objects on a counter. The backend can save five independent sightings together. If Qwen misses a sixth object behind a bowl, a later view can add it. An omission provides no evidence that a previously seen object disappeared.

### Why this model combination

DINOv2 gives the app features for matching a particular room in this home. Qwen can describe unfamiliar belongings and relationships in ordinary language. The standard COCO detector label set omits keys, eyeglasses and wallets. Requiring a detection from that label set could prevent those items from reaching scene analysis. ByteTrack follows nearby detections and cannot establish permanent identity across visits.

Option B therefore uses Qwen directly and leaves additional detectors and tracking out of the required v1 path. This is a scope decision. The models have not demonstrated better recall, placement accuracy or speed than the alternatives on the team’s setup.

## 6. Vision output and database handoff

### Shared observation format

The vision service produces **one JSON message for an analyzed frame**. The backend can write one row per sighting. JSON is the exchange format. No image file, snapshot URL, or separate JSON file on disk is needed.

| Field | Scope | Meaning |
|---|---|---|
| `frame_id` | Frame | Unique frame identifier. Reuse it when retrying the same submission. |
| `captured_at` | Frame | Time the camera captured the view, with a time zone. This determines ordering even if processing finishes later. |
| `sightings` | Frame | A list of zero or more item observations. |
| `item` | Sighting | Item type, such as keys, glasses or mug. |
| `detail` | Sighting | Visible distinguishing features. Leave unclear details blank. |
| `room_id` | Sighting | UUID of the supported room, or `null`. |
| `location` | Sighting | Brief surface or landmark description, or `null`. |
| `bbox` | Sighting, optional | Image coordinates in the discussed order `[x1, y1, x2, y2]`. Coordinate units were not finalized. |
| `room_match_score` | Room match | Numerical similarity. The name and meaning are agreed. Its nesting and handling when a match is unavailable were not specified. |

### Illustrative JSON

In this example the UUID resolves to “Kitchen.” The score is shown at frame level for illustration. It describes the view and does not override a missing room ID on an individual item. The glasses are visible beyond a doorway.

```json
{
  "frame_id": "69741413-a4b1-4904-80ef-c7dd118825c7",
  "captured_at": "2026-12-05T14:10:00-06:00",
  "room_match_score": 0.91,
  "sightings": [
    {
      "item": "keys",
      "detail": "blue key ring",
      "room_id": "7791a36c-43d5-43bc-96fc-4e9791510dbc",
      "location": "on the counter beside the fruit bowl"
    },
    {
      "item": "mug",
      "detail": "red",
      "room_id": "7791a36c-43d5-43bc-96fc-4e9791510dbc",
      "location": null
    },
    {
      "item": "glasses",
      "detail": "black frames",
      "room_id": null,
      "location": "on a dresser"
    }
  ]
}
```

### What application code does

- Join the room result and Qwen descriptions for the same captured view. The application supplies IDs and timestamps. Qwen does not issue database writes or choose permanent IDs.
- Validate the response against the agreed JSON structure before saving. Schema-constrained generation was discussed as an aid. Reject malformed responses and log errors without frame bytes. A failed request is different from a valid empty list.
- Keep room similarity separate from certainty about the item or its surface. Do not invent a numerical Qwen confidence score. Valid JSON can still contain a false observation.
- Give each saved sighting its own identity. A permanent physical `object_id` can remain unset. Keep repeated frame submissions from duplicating the entire batch. Coalescing observations from *different* frames is a separate decision described in Section 7.
- Keep model-specific responses internal. Return the shared observation structure to integration. Exact database column definitions and which component generates each ID are integration details.

### Connection to the earlier API handoff

These are the logical interfaces already discussed. The integration owner controls the final routes, request envelopes and worker wiring. Internal operations can be ordinary calls within the worker.

| Proposed interface | How Option B uses it |
|---|---|
| `POST /api/v1/rooms` and `PATCH /api/v1/rooms/{room_id}` | Create or rename a caretaker-named room. |
| `POST /api/v1/rooms/{room_id}/reference-frames` | Process walkthrough views transiently and keep embeddings. The earlier proposal to store or list room photos does not apply. |
| `/api/v1/vision/sessions` and `POST /api/v1/vision/frames` | Manage active capture and submit frame bytes with session and capture metadata. No stored-image URL. |
| `POST /api/v1/vision/rooms/identify` and `POST /api/v1/vision/describe` | Match the room and describe visible items. |
| `POST /api/v1/observations` and `GET /api/v1/observations` | Save and search sightings. Retrieval must work without a permanent object ID. |

Use the updated `sightings` format above in place of the earlier example with a frame-wide room, an object ID on each entry and a generic confidence score. FastAPI and Supabase are the team’s preferred backend and database. Vision depends on the shared interface, so mock responses can support parallel work.

## 7. Sighting history and spoken recall

### Write rules

**Merge only a clear repeat** of the same item in the same room with the same location text during one continuous glance of up to roughly 60 seconds. The time limit alone cannot establish continuity. Neither can two missing locations. The earlier two-minute, same-room rule is superseded.

| Situation | Database behavior |
|---|---|
| Same glance, same item and same spot | Refresh `last_seen_at` using the latest capture time. A late result must not move the time backward. |
| Remote moves from couch to shelf 30 seconds later | Add a sighting for the shelf. Keep the couch sighting. |
| Similar items, ambiguous identity, or a later separate glance | Preserve separate sightings. Two items in one frame can have the same label. |
| Item leaves view, the counter looks empty, or the model misses it | Leave history alone. No automatic deletion or removal inference. |
| Someone throws away a plate while the wearer is elsewhere | The app has no new evidence. It can only recall the earlier sighting and time. |

Different wording for the same spot can leave extra records. That is preferable to merging away a meaningful location change. The queue orders pending computation. Searchable history remains available after processing.

### Read rules and audio handoff

1. The audio component transcribes the question. The team discussed Faster-Whisper for speech recognition. The assistant interprets the requested item and any details.
2. The backend searches completed sightings, prioritizing the requested attributes and then capture time. An older sighting of red glasses can be a better answer than a newer sighting of black glasses.
3. Return one plausible match. Resolve the stored room ID to its name, omit unsupported details, and describe when it was last seen. The chat shows the question and answer. The speech component reads the same answer aloud. Piper was proposed for speech output.
4. For “Those aren’t mine,” offer the next distinct match. Say when no further match is available. If recent views are still processing, the assistant can mention the delay.

The wearer can ask “Where did I leave my glasses?” without the system claiming to have observed the act of setting them down. If only the room is known, an appropriate answer is “I last saw black glasses in the office at 2:10.” No ownership or current location is inferred.

## 8. Privacy and hosting dependencies

### Where frame bytes exist

| Stage | Agreed handling |
|---|---|
| Phone | Expo Camera creates a temporary cache file in v1. Upload the candidate and delete the file immediately after upload. No gallery, retained snapshot or thumbnail. |
| Server screening | Every sampled candidate leaves the phone. Screen in memory and promptly release rejected views. |
| Queue and model worker | Pending and selected frames stay in memory. Discard them after processing or expiry. No image bytes in logs or disk-backed retries. |
| Database and chat | Keep numerical room references and sighting metadata. Neither Supabase nor chat receives a saved image or image URL. |

**What “no saved images” means in v1.** The resolution calls for no image retention and also selects an Expo method that briefly writes to the phone’s cache. The selected path cannot promise that bytes never touch disk. Cleanup when an upload fails or the app is interrupted remains to be verified. A truly memory-only phone path is deferred.

Server-side screening uses bandwidth even for views that never reach Qwen. The review estimated roughly 0.5 Mbit/s or 200 MB/hour at one candidate per second. Actual usage, phone heat, battery life and uninterrupted capture are unmeasured. The demo assumes an active camera session. Background capture is not an established capability.

### Model and hosting handoff

| Component | Role and dependency |
|---|---|
| [DINOv2 Small](https://github.com/facebookresearch/dinov2) | ViT-S/14, `dinov2_vits14`, for visual embeddings. Standard DINOv2 code and weights are Apache 2.0. |
| [Qwen3-VL-4B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct) | Selected vision-language model for scene analysis. Apache 2.0 weights. Qwen specifies `vllm >= 0.11.0` when serving this model with vLLM. |
| OpenCV | Server-side screening and preprocessing. Item identification is Qwen’s responsibility. |
| Modal | Deployment target in the updated review. The teammate-reported vLLM 0.10.1.1 setup ran Qwen2.5-VL. Re-pin the runtime and retest Qwen3-VL-4B-Instruct. |

**Three open hosting questions** belong to the hosting owner.

1. Does the updated runtime load both selected models and sustain the selected processing rate?
2. Does the host permit these household frames, including identifiable people who enter view? Discarding an image after inference still means the host processed it.
3. Can the team enforce a hard spending limit within available free credits? Free model weights do not establish that continued cloud use is free.

Beocat was discussed earlier for inference. Its policy says it is unequipped to process or store personally identifiable information. Do not assume it is an approved fallback for household video. No fallback provider or paid service is part of the agreed vision design.

## 9. Implementation sequence and checks

### Ali’s work and integration points

The sequence below organizes the work already discussed. It describes intended deliverables and does not imply that any module, endpoint or test is complete.

| Step | Vision work | Handoff or check |
|---|---|---|
| 1. Share the contract | Provide the frame and sighting examples, including empty and uncertain results. | Integration can use mock responses while the worker is being built. Align the ID responsibilities, field nesting and error handling. |
| 2. Support setup | Generate and associate embeddings with a named room, then compare later views to the references. | Backend provides room IDs and reference storage. Check a return visit from a different angle and a weak or ambiguous match. |
| 3. Select views | Implement OpenCV screening, the fixed anchor schedule and a bounded Qwen queue. | Frontend supplies timestamped candidates. Hosting provides the worker. Check that an extra view does not move the next anchor. |
| 4. Produce sightings | Run Qwen on selected views. Validate and combine results with room evidence from capture time. | Return multiple sightings from a single frame and omit unsupported room or surface claims. |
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

**Agreed selection rule:** choose the lowest cap that keeps recall within approximately 5% of the 10/minute result. The review does not specify whether this means a relative difference or percentage points. The comparison alone cannot establish that the 10/minute baseline finds enough items.

**Capacity constraint:** six anchors are scheduled each minute. Caps of five and three cannot analyze every scheduled anchor, even with zero extra views. The duplicate-anchor rule covers some cases. Priority among distinct anchors when the limit is reached remains unresolved. The reviewed estimates of 0.02–0.05 seconds for screening and 2–4 seconds for Qwen are unverified.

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
- **Live geolocation, directional guidance, XYZ coordinates, SLAM and 3D mapping** are outside the last-seen feature. The v1 location is a room and a supported description.
- **YOLOE** is a possible v2 trigger for priority items. It would supplement Qwen without blocking discovery of unlisted items. A second detector would not prove placement. The reviewed Ultralytics implementation would introduce an AGPL-3.0 license consideration. YOLO and ByteTrack are not required for v1.
- **On-phone screening and truly memory-only capture** using a native frame processor such as `react-native-vision-camera` in a development build are deferred to v2.
- **Facial recognition and “Who is this?”** are a separate project feature. No face model or implementation is selected in this guide.
- **Persistent object identity, removal detection and object-state tracking** are outside the required workflow.
- **A 30-day cleanup policy and “It’s not here” feedback** were discussed as optional. Neither is required. The storage owner retains responsibility for retention decisions. Thumbnails are excluded from v1.

### Source notes

The team materials are the updated *Option B review* (especially the final resolution and cap comparison), the *Second Look API Contract Specification* and *Project Handoff Document*, and the computer vision planning discussion. Earlier suggestions of a 20-second anchor, a two-minute merge rule, thumbnails, and a detector-first pipeline have been superseded.

Technical references support model and platform details. They do not establish SecondLook’s performance.

- [DINOv2 model repository and license](https://github.com/facebookresearch/dinov2) · [Small model dimensions](https://huggingface.co/facebook/dinov2-small/blob/main/config.json)
- [AnyLoc visual place recognition](https://github.com/AnyLoc/AnyLoc) uses an additional feature aggregation step. Its results do not validate the simpler room matcher proposed here.
- [Qwen3-VL-4B-Instruct model card and license](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct) · [Qwen3-VL deployment requirements](https://github.com/QwenLM/Qwen3-VL)
- [Standard COCO labels](https://github.com/ultralytics/ultralytics/blob/main/ultralytics/cfg/datasets/coco.yaml) · [ByteTrack](https://github.com/FoundationVision/ByteTrack) · [Ultralytics licensing](https://github.com/ultralytics/ultralytics)
- [Expo Camera cache behavior](https://docs.expo.dev/versions/latest/sdk/camera/) · [Modal pricing and free credits](https://modal.com/pricing) · [Beocat data policy](https://support.beocat.ksu.edu/Docs/Policy)
