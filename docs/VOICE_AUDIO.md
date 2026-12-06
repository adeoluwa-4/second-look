# SecondLook voice and audio design and implementation guide

**Decisions in `docs/design-v1/` take precedence over this document.**

**Owner:** Ade Adekoya · **Scope:** spoken and typed item recall for one home · **Status:** C1 design agreed December 5, 2026; voice input revised to Expo Go keyboard dictation ([ADR-0004](design-v1/adr/0004-voice-input-paths.md), PR #21); implementation pending. Physical iPhone dictation is unverified.

A person taps the microphone button, dictates with the keyboard microphone, and asks, “I found my keys, but where’s my wallet?” The assistant looks up the wallet and shows and speaks the same answer:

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
| Ade · Voice / audio | Collect a dictated or typed question, send the final text, define how to identify the requested item and handle ambiguity, and speak the returned answer. |
| Vision | Produce structured evidence about an item, visible details, room or placement, and capture time. See the [computer vision guide](COMPUTER_VISION.md#7-sighting-history-and-spoken-recall). |
| Backend / storage | Accept the question text, search completed sightings, and return an answer with its source. |
| Hosting / integration | Verify phone connectivity, keyboard dictation alongside camera capture, and the free compute budget. |

## 2. End-to-end workflow

~~~mermaid
flowchart LR
    A[Tap mic button: keyboard opens] --> B[Dictate with keyboard mic or type]
    B --> C[Tap Search or Find my item]
    C --> E[Interpret request]
    E --> F[Look up completed sightings]
    F --> G[Display answer and speak it]
~~~

Vision can keep processing new views while the assistant answers from existing history. The voice request does not need a new camera frame.

## 3. Voice input on the demo phone

Agreed for the demo: Expo Go with iPhone keyboard dictation and typing, on Ade's iPhone 16 running iOS 26.2 ([ADR-0004](design-v1/adr/0004-voice-input-paths.md), revised in PR #21; it replaces the C1 native-speech plan).

1. The app's large microphone button focuses the question field and opens the keyboard.
2. The user taps the keyboard microphone and speaks. iOS writes the words into the field.
3. The user taps Search or Find my item. The app never submits on its own, because it cannot tell when dictation has finished.
4. The app sends the text with `input_mode: typed`. Typing uses the same flow and is always available.

Keyboard Dictation must be enabled on the phone. iOS controls it and may process the audio on Apple's servers, so offline recognition is not promised. The app records no audio and uploads none.

| Path | Status |
|---|---|
| Expo Go keyboard dictation and typing | **Demo path.** A local prototype with sample sightings exists; dictation on the physical phone is unverified. |
| Native speech (`expo-speech-recognition`) in a development build | **Deferred.** Not part of the demo (M2-TXT-06). |
| Server Whisper upload from the app | **Deferred.** Not part of the demo (M2-TXT-04). Existing audio contracts stay until Integration decides on cleanup. |

## 4. Understanding the question

| Question | Expected action |
|---|---|
| “I’m stressed. I can’t find my keys.” | Look up keys. |
| “I found my keys, but where’s my wallet?” | Look up wallet. Mentioning two items alone is insufficient reason to ask for clarification. |
| “Where are my red glasses?” | Preserve the color when searching. |
| “I can’t find it.” | Ask which item the user means. |

Use Qwen3-VL-4B first to produce a validated `{intent, item, attributes}` result, with a rules-and-aliases fallback when the model is unavailable or its output is invalid. The agreed intents are `find_item`, `reject_match`, `identify_person`, and `unknown`. Vision can discover items beyond a fixed demo vocabulary. When the item is only described, the parser leaves `item` empty and proposes a known item as `suggested_item`, and the backend asks a follow-up such as “Do you mean the keys?” The backend retains the pending item, and the parser recognizes a short yes or no reply. Either reply clears it: a yes searches for that item; a no asks what to look for, and a later standalone yes does not search for the rejected item. With no suggestion (“I can’t find it.”), ask which item.

## 5. Backend and storage handoff

Endpoint: `POST /api/v1/assistant/query`. Send the submitted question text as JSON. Dictated and typed questions use the same interpretation and retrieval logic.

~~~json
{"text":"I found my keys, but where’s my wallet?","input_mode":"typed"}
~~~

Use `typed` for keyboard input, including keyboard dictation; the app cannot tell the two apart. A response for a successful lookup:

~~~json
{
  "transcript": "I found my keys, but where’s my wallet?",
  "request_id": "0c05da7b-e320-4daf-95ab-211a5dc50edd",
  "conversation_id": "984e2a6a-d923-4b4d-97da-47105a1b1e44",
  "input_mode": "typed",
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

Display the backend’s answer and read that same text using expo-speech. The server composes one ownership-neutral sentence in the household time zone, including the day for older sightings. If a supported room is tentative, say “probably in the living room.” Omit unsupported details and their connecting words. Speak the answer only after the question is submitted.

| Outcome | User-facing behavior |
|---|---|
| No matching sighting | “I haven’t seen the wallet yet.” |
| Ambiguous request | Ask a short follow-up and wait for the answer. |
| Database unreachable | “I couldn’t check the last sighting right now.” Preserve the question for retry. |
| Dictation unavailable or the field is empty | Keep typed input available; do not submit an empty question. |

## 7. Implementation sequence and checks

1. Connect typed lookup to a seeded sighting. Verify the displayed and spoken answers use the same stored capture time.
2. Test keyboard dictation and typed submission in Expo Go on the demo phone (Ade’s iPhone 16, iOS 26.2).
3. Test quiet speech, background chatter, and a slow question with a pause. Save the actual final text and score the requested item. Include the keys/wallet example above. “Who is this person?” tests transcription only until a person-intent handler exists.
4. Measure the time from tapping Search to the first audible answer. Record whether dictation works without a network connection, and test again with the camera preview active (M4-TXT-01).
5. Trace one real sighting from camera capture through storage to a spoken answer.

## 8. Deferred work and references

Custom wake words, native speech in a development build, server Whisper upload, on-phone Whisper, and person identification are outside the first item-lookup demo. Report prototype (sample data) and live results separately.

- [Expo Speech playback](https://docs.expo.dev/versions/latest/sdk/speech/)
- [ADR-0004: voice input, Expo Go keyboard dictation](design-v1/adr/0004-voice-input-paths.md)
- Deferred paths: [expo-speech-recognition](https://github.com/jamsch/expo-speech-recognition), [Faster Whisper](https://github.com/SYSTRAN/faster-whisper)
