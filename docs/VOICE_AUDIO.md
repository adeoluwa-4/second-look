# SecondLook voice and audio design and implementation guide

**Decisions in `docs/design-v1/` take precedence over this document.**

**Owner:** Ade Adekoya · **Scope:** spoken and typed item recall for one home · **Status:** C1 design agreed December 5, 2026; implementation pending. Physical iPhone speech accuracy and latency are unverified.

A person taps the microphone and asks, “I found my keys, but where’s my wallet?” The assistant looks up the wallet and shows and speaks the same answer:

> “I last saw the wallet on the living room couch at 3:10 p.m.”

This example illustrates the handoff. The location and time in a real answer must come from a completed sighting.

## Contents

1. [Decisions and responsibilities](#1-decisions-and-responsibilities)
2. [End-to-end workflow](#2-end-to-end-workflow)
3. [Voice input on the demo phone](#3-voice-input-on-the-demo-phone)
4. [Understanding the question](#4-understanding-the-question)
5. [Backend and storage handoff](#5-backend-and-storage-handoff)
6. [Spoken recall and failure handling](#6-spoken-recall-and-failure-handling)
7. [Implementation sequence and checks](#7-implementation-sequence-and-checks)
8. [Deferred work and references](#8-deferred-work-and-references)

## 1. Decisions and responsibilities

| Owner | Handoff |
|---|---|
| Ade · Voice / audio | Capture a question, deliver audio or final text, define how to identify the requested item and handle ambiguity, and speak the returned answer. |
| Vision | Produce structured evidence about an item, visible details, room or placement, and capture time. See the [computer vision guide](COMPUTER_VISION.md#7-sighting-history-and-spoken-recall). |
| Backend / storage | Accept the question, run transcription when audio arrives, search completed sightings, and return an answer with its source. |
| Hosting / integration | Verify phone connectivity, microphone use alongside camera capture, permitted handling of audio, and the free compute budget. |

## 2. End-to-end workflow

~~~mermaid
flowchart LR
    A[Ask on phone] --> B[Record then tap Done]
    B --> C[Server Whisper]
    A --> D[Native final transcript or typed question]
    C --> E[Interpret request]
    D --> E
    E --> F[Look up completed sightings]
    F --> G[Display answer and speak it]
~~~

Vision can keep processing new views while the assistant answers from existing history. The voice request does not need a new camera frame.

## 3. Voice input on the demo phone

Ade selected Expo Go keyboard dictation: the app button opens the keyboard, the user taps its microphone, speaks, and submits with Search. This revision is proposed in PR #21 for issue #12. The C1 input paths below remain the recorded architecture until a reviewed design change settles the request.

| Path | What the user does | Readiness |
|---|---|---|
| Expo Go with keyboard dictation | Open the text field, use the keyboard microphone, then tap Search. Typing follows the same flow. | Local prototype uses sample sightings. The iOS bundle exported; physical-phone dictation is unverified. |
| Expo Go with server Whisper | Tap Ask, speak, then tap Done. Record with expo-audio and upload the clip for Whisper large-v3 on Modal. | Proposed in-app microphone path for Expo Go. Requires a reachable backend and available credits. |
| Native speech in an Expo development build | Tap Ask. Show Listening, allow Done, and submit once on the final transcript. | Planned primary path; the physical-phone decision test remains outstanding. The native module requires a custom build. |

For native speech, use expo-speech-recognition with en-US, check on-device support, and require on-device recognition. Keep interim results on the phone. For the server path, tell the user that their question audio will be uploaded, and clean up temporary recordings after the attempt. Keep native recording persistence disabled. If native speech fails with no saved clip, offer to record again or type. A microphone permission denial takes the user directly to typing.

## 4. Understanding the question

| Question | Expected action |
|---|---|
| “I’m stressed. I can’t find my keys.” | Look up keys. |
| “I found my keys, but where’s my wallet?” | Look up wallet. Mentioning two items alone is insufficient reason to ask for clarification. |
| “Where are my red glasses?” | Preserve the color when searching. |
| “I can’t find it.” | Ask which item the user means. |

Use Qwen3-VL-4B first to produce a validated `{intent, item, attributes}` result, with a rules-and-aliases fallback when the model is unavailable or its output is invalid. The agreed intents are `find_item`, `reject_match`, `identify_person`, and `unknown`. Vision can discover items beyond a fixed demo vocabulary. When the item is unclear or only described, ask a follow-up such as “Do you mean the keys?” The backend retains the pending item, and the parser recognizes a short yes or no reply. A yes searches for that item; a no asks what to look for.

## 5. Backend and storage handoff

Proposed endpoint: `POST /api/v1/assistant/query`. Send a final native transcript or typed question as JSON. For server Whisper, send a multipart audio file with its actual MIME type. Both paths use the same interpretation and retrieval logic.

~~~json
{"text":"I found my keys, but where’s my wallet?","input_mode":"native_text"}
~~~

Use `typed` for keyboard input, including keyboard dictation. The app cannot reliably distinguish those two. A proposed response for a successful lookup:

~~~json
{
  "transcript": "I found my keys, but where’s my wallet?",
  "request_id": "0c05da7b-e320-4daf-95ab-211a5dc50edd",
  "conversation_id": "984e2a6a-d923-4b4d-97da-47105a1b1e44",
  "input_mode": "native_text",
  "outcome": "answered",
  "answer": "I last saw the wallet on the living room couch at 3:10 p.m.",
  "intent": "find_item",
  "item": "wallet",
  "attributes": [],
  "sources": [{"type":"sighting","id":"7d1c6ec6-f54a-4d06-89aa-aaf89d11f26d","seen_at":"2026-12-05T15:10:00-06:00"}],
  "has_more_matches": false,
  "still_processing": false
}
~~~

Rank sightings by requested attribute match, then capture time. Return one plausible match and resolve its stored room ID. Use only supported placement details. If the wearer says “Those aren’t mine,” offer the next distinct match in the active search. When exhausted, say “I don’t have another match.”

## 6. Spoken recall and failure handling

Display the backend’s answer and read that same text using expo-speech. The server composes one ownership-neutral sentence in the household time zone, including the day for older sightings. If a supported room is tentative, say “probably in the living room.” Omit unsupported details and their connecting words. End microphone capture before speaking the answer.

| Outcome | User-facing behavior |
|---|---|
| No matching sighting | “I haven’t seen the wallet yet.” |
| Ambiguous request | Ask a short follow-up and wait for the answer. |
| Database unreachable | “I couldn’t check the last sighting right now.” Preserve the question for retry. |
| Speech unavailable or empty | Keep typed input available. |

## 7. Implementation sequence and checks

1. Connect typed lookup to a seeded sighting. Verify the displayed and spoken answers use the same stored capture time.
2. Exercise the chosen microphone path on the physical phone. Ade’s iPhone is the planned demo phone, with Expo Go selected in the input revision proposed in PR #21. Ade confirmed an iPhone 16 running iOS 26.2. The development-build route is superseded by the Expo Go proposal in PR #21 if it is merged.
3. Test quiet speech, background chatter, and a slow question with a pause. Save the actual final text and score the requested item. Include the keys/wallet example above. “Who is this person?” tests transcription only until a person-intent handler exists.
4. Measure end of speech to final text and end of speech to first audible answer. The proposed native targets are roughly 90% correct requested items and median final-text delay of one second or less. Test offline recognition with local sample data and test again with camera preview active.
5. Trace one real sighting from camera capture through storage to a spoken answer. Measure server Whisper warm and cold from the phone. The integration owner reported about 0.28 s warm transcription and a 46 s cold start on Modal; these are server measurements, not verified phone timings.

## 8. Deferred work and references

Custom wake words, on-phone Whisper, and person identification are outside the first item-lookup demo. The Expo Go prototype, proposed server upload, and proposed native microphone path should be described separately when reporting test results.

- [Expo Audio recording](https://docs.expo.dev/versions/latest/sdk/audio/)
- [Expo Speech playback](https://docs.expo.dev/versions/latest/sdk/speech/)
- [Speech recognition library and native build setup](https://github.com/jamsch/expo-speech-recognition)
- [Apple on-device recognition](https://developer.apple.com/documentation/speech/sfspeechrecognitionrequest/requiresondevicerecognition)
- [Faster Whisper](https://github.com/SYSTRAN/faster-whisper)
