# Demo script and backup video (M5-ALL-02)

Owner: Integration (issue #155). The judged demo takes 3 minutes. It runs on the frozen,
deployed system (`v1.0-demo`, runbook `DEMO_RUNBOOK.md` F0-F7, #136) with the seeded database
(`scripts/seed.py`) and the demo item list (MASTER_SPEC §13.1). We rehearse it after
M5-INT-02, and it passes when it runs twice in a row on the deployed system (§13 item 8).

## Roles

Names are a suggestion; Chipo confirms them at the rehearsal.

| Role | Who | Does |
|---|---|---|
| **Narrator** | Chipo (Integration) | Speaks to the judges, keeps time, calls the fallbacks |
| **Wearer** | Ali (Vision), confirmed | Holds the demo phone as the camera (chest height, within about 1 m of the counter when the keys go down) and walks the room |
| **Asker** | Ade (Text), or the Narrator | Asks the questions on the Ask screen, by dictation or typing |

One phone (Expo Go, the demo token from the tag's build) and one laptop showing this page.
The judges see the phone's screen (screen mirroring if available, otherwise they look at it).

## Before the judges arrive (not timed)

- [ ] Runbook F7 passed less than 30 min ago: `demo_check.py` is all PASS, with no `WARN warm`
  lines.
- [ ] The database holds only the seed (runbook F6). **No capture runs before the judges'
  slot**: a stray sighting changes the answers below.
- [ ] Props in place: **keys with a blue tag** (§13.1, the proof-set prop) in the bag (they go on the Kitchen counter
  live), and the two remotes (black with a red power button, silver) visible in the Living
  room, matching the seed.
- [ ] **Room references taken with the real vision provider** (Ali on #158): each room's
  reference photos retaken with the backend on `VISION_PROVIDER=modal`, five per room. Photos
  uploaded while the backend ran on mocks are mock vectors, and the worker would match against
  them. If in doubt, clear each room's photos (**Clear photos**) and retake them, or reset and
  retake.
- [ ] Phone: brightness up, Do Not Disturb on, volume up (the answer is spoken), keyboard
  dictation on (Settings > General > Keyboard), app open on Home showing **Backend OK**.
- [ ] Hotspot ready as a network backup. The backup video is downloaded on the laptop.

## The 3 minutes

The time column is when each beat starts. Answers in *italics* are what the app says.
`{when}` is the household-local time phrase, for example "at 3:10 PM".

| Time | Beat | Who | Says or does |
|---|---|---|---|
| 0:00 | **Problem** | Narrator | "People with memory difficulties lose things every day. Trackers need a tag on every item. Second Look needs no tags: a phone camera notices belongings as you move around, and you just ask." |
| 0:20 | **Setup** (shown, not done live) | Narrator, Wearer | Wearer opens **Rooms**: Kitchen, Living room, Bedroom. Narrator: "A caretaker names each room once and takes a few photos. We keep only a numeric fingerprint of each photo, never the photo." |
| 0:40 | **Capture** | Wearer | Opens **Capture**, taps **Start capture**, walks into the Kitchen and **looks around it for about 10 s first** (the room is confirmed only when 2 of the last 3 analysed views agree), then puts the **keys** on the counter and holds the phone **within about 1 m** of them, keys clearly in frame, for about 5 s, then taps **Stop capture** (about 25 s in all). |
| 0:40 | (while walking) | Narrator | "The phone sends about one frame a second. The server skips blurry and repeated views and sends only clear, changed ones to a vision model on a GPU, which writes down each item, where it is and when. Text only: the frame is gone as soon as it is analysed." |
| 1:10 | **Ask** | Asker | On **Ask**, dictates or types **"Where are my keys?"**, then Search. The app shows and speaks: *"I last saw the keys with a blue tag on the counter in the Kitchen {when}."* (The vision model's wording of detail and place may differ slightly.) The Asker reads the answer on screen, never this line: if the seeded silver-ring keys come back, the Narrator takes the Fallbacks row. |
| 1:25 | (point it out) | Narrator | "It says *last saw* and *when*. It never says the keys *are* there, and never whose they are: it can only report what the camera saw." |
| 1:40 | **Look-alikes** | Asker | Asks **"Where is the remote?"** → *"I last saw the remote, black with red power button, on the couch in the Living room {when}."* |
| 1:55 | **Reject** | Asker | Says **"Those aren't mine."** → the next distinct match: *"I last saw the silver remote on the TV stand in the Living room {when}."* |
| 2:10 | **Exhausted** | Asker | Says **"Those aren't mine"** again → *"I don't have another match."* Narrator: "It never invents a third remote. When it runs out, it says so." |
| 2:25 | **Privacy** | Narrator | "No image, video or audio is stored by Second Look: frames live only in server memory, the phone deletes its copy after upload, and the database holds text sightings and the questions asked. Dictation happens in the phone's keyboard; the app records no audio." |
| 2:45 | **Close** | Narrator | "Room setup once, capture as you go, ask in plain words, and get an honest answer within a couple of seconds when warm. Thank you." |

**If a judge asks about retention:** Second Look does not store images or audio. Modal, our
host, may keep the frame bytes encrypted for up to 7 days before deleting them: both the upload
to our backend and each call to the vision worker (MASTER_SPEC §10). That is outside our code,
and we say so plainly.

**Optional extra** (only if time allows, before Close): **"the thing I open the door with"** →
*"Do you mean the keys?"* → **"yes"** → the keys answer again. It shows that a vague question
is never searched until the person confirms.

### Exact seeded answers (fallback and rehearsal check)

These come from the seed and `shared/secondlook_shared/fixtures/e2e/typed_recall.json` (the C3
script that `demo_check.py` runs). If the live keys are not searchable yet, the keys question
answers from the seed instead:

- Keys (seed): *"I last saw the keys with a silver ring on the counter by the fridge in the Kitchen {when}."*
- Remote, then two rejections: as in the table above.
- Red glasses (attribute question, spare): **"Where are my red glasses?"** → *"I last saw the glasses with red frames on the side table in the Living room {when}."*
- Wallet (spare): *"I last saw the brown leather wallet on the nightstand in the Bedroom {when}."*

## Fallbacks

The Narrator calls them; nobody debugs in front of the judges.

| If | Then | Say |
|---|---|---|
| Dictation fails or mishears | Type the question in the same field; the answer is the same either way (G3) | "Typing works the same way." |
| The keys answer ends with *"I'm still processing some recent views."*, or gives the seeded silver-ring keys | Carry on: it is the honest answer from what is already analysed. Ask again after the remote beats if time allows | "It answers from what it has analysed so far, and says so." |
| The keys answer says *"probably in the Kitchen"* | Fine: an acceptable answer. The room had fewer than 2 of 3 agreeing views, so the composer says the room is tentative (§6.1). With #223, a later view that confirms the room clears the flag on the merged sighting; it is live once the tag is deployed (runbook F4) | "It says *probably* when it isn't sure of the room." |
| The live keys never show up (GPU worker slow or down) | Skip to the remote beats. They use seeded data and need no GPU: search and answers run on the CPU backend | "Here's the same thing with data we captured earlier." |
| *"I couldn't check the last sighting right now."* (database unreachable) | Ask once more. If it repeats, switch to the backup video | "That's the honest error when storage is down. Let me show you the recording." |
| Home shows **Backend unavailable**, or no network | Switch to the hotspot, tap **Check again**. If still down within 20 s, play the backup video | — |
| A wrong item or place in the live answer | Do not argue with it. Use "Those aren't mine" if it fits, otherwise move to the remotes | "It only reports what the camera saw; the next match is one phrase away." |

## Backup video

Record it on the frozen system after the first passing rehearsal, and keep it outside the repo
(no media in the repo, §10). It should be about 2:30, with the phone's screen recording plus a
second camera on the room. Use only staged rooms and consenting team members, with no faces in
frame.

| # | Shot | Content | Length |
|---|---|---|---|
| 1 | Title card | "Second Look: find your things by asking" | 5 s |
| 2 | Rooms screen | The three rooms; one room's photo count | 10 s |
| 3 | Room camera + phone | **Start capture**, walk into the Kitchen, keys on the counter, **Stop capture** | 25 s |
| 4 | Phone close-up | Dictate "Where are my keys?"; the answer appears and is spoken (audio on) | 15 s |
| 5 | Phone close-up | Remote, "Those aren't mine" twice, the exhaustion line | 30 s |
| 6 | Phone close-up | Vague question → "Do you mean the keys?" → "yes" | 15 s |
| 7 | Phone close-up | Type a question instead of dictating (same answer) | 10 s |
| 8 | Text card | The privacy points from the 2:25 beat | 15 s |
| 9 | Laptop | `demo_check.py` output: PASS lines, warm containers | 10 s |
| 10 | Closing card | Team names and roles | 5 s |

## After the demo

Follow the runbook's post-demo section (M5-INT-03): scale back to zero, redeploy, and rotate
the demo token.
