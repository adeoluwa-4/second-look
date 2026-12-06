# C1 sign-off: Text (Ade — speech, audio, parsing)

**Signed:** ☑ Ade · Date: 2026-12-05 (decisions given in the Reviewer Ade review on PR #6; recorded here for issue #8)

### D-T1 Text contracts (MASTER_SPEC §7.3, §7.4)
- **Current architecture:** Proposed.
  - `transcribe(audio, mime) -> TranscribeResult`
  - `parse_question(text, known_items) -> ParsedQuestion {intent, item, attributes (max 3), parser: "llm"|"rules"}`
  - `compose_answer(view, outcome, tz, now, still_processing) -> str`
  - `SightingView`: item, detail, room name, location, first seen, last seen.
- **Recommendation:** Approve as written.
- **Why:** Vision and Integration can build against fixed shapes now; your mock returns the same shapes as your real code.
- ☑ Approve ☐ Change · **Notes:** Approved on PR #6.

### D-T2 LLM-first parser (ADR-0005, O2)
- **Current architecture:** `VOICE_AUDIO.md` proposes rules first. The spec proposes LLM first: the LLM returns only `{intent, item, attributes}`. Intent is `find_item`, `reject_match`, `identify_person` or `unknown`. The item and attributes must be words copied from the question; otherwise the rules parser runs and returns the same shape.
- **Recommendation:** Approve LLM-first with the rules parser as the fallback.
- **Why:** Handles messy phrasing ("the thing I open the door with") that rules miss. The strict shape and copy-check stop the LLM from inventing items. You still build the rules parser, as the fallback and the offline path.
- ☐ Approve ☑ Change · **Notes:** Ask a follow-up when the item is unclear or only described, e.g. "Do you mean the keys?" (neutral wording, C1), before searching. The parser may suggest a known item for the follow-up (`ParsedQuestion.suggested_item`, MASTER_SPEC §7.3).

### D-T3 The server writes the answer sentence (FR-11)
- **Current architecture:** Proposed. The backend calls your `compose_answer` and returns one sentence. The phone shows and speaks it unchanged, after the mic stops.
- **Recommendation:** Approve.
- **Why:** Typed and spoken questions get identical answers, the LLM never writes answers (the benchmark showed it adds unsupported claims), and one place to test.
- ☑ Approve ☐ Change · **Notes:** Approved on PR #6.

### D-T4 Answer wording rules (FR-11; Ali's A8)
- **Current architecture:** Proposed; Ali already agreed. Neutral ownership ("I last saw keys…", never "your keys"). Missing parts and their connecting words are dropped ("in the kitchen" without "on the counter"). Household time, with the day added when it isn't today. "Still checking recent frames" is added when frames are still processing.
- **Recommendation:** Approve.
- **Why:** The system can't know whose item it saw, and a half-filled sentence ("on the , in the kitchen") sounds broken when spoken.
- ☑ Approve ☐ Change · **Notes:** Approved on PR #6.

### D-T5 "Those aren't mine" (MASTER_SPEC §7.7)
- **Current architecture:** Proposed. `reject_match` moves to the next distinct match in a frozen, ordered list for the active search. Repeats of the same spoken answer are skipped. At the end it says "I don't have another match". With no active search it asks what to look for.
- **Recommendation:** Approve.
- **Why:** Your parser only needs to detect the intent; the backend keeps the list, so the follow-up works the same for voice and typing.
- ☑ Approve ☐ Change · **Notes:** Approved on PR #6.

### D-T6 Voice input paths and the device test (ADR-0004, O9)
- **Current architecture:** Agreed: built-in phone speech first, Whisper fallback, typing always available, all behind one voice adapter and one endpoint. Open: which phone, and the go/no-go bar.
- **Recommendation:** Built-in speech stays primary if it passes on the demo phone: item word right ≥ 90% of the time, median delay ≤ 1 s, works offline, works with the camera open. Otherwise Whisper becomes primary. Confirm the demo phone now.
- **Why:** Built-in speech is free, fast and private, but it needs a development build. Whisper is proven (0.28 s warm) and works in Expo Go.
- ☐ Approve ☑ Change · **Demo phone:** Ade's iPhone 16, iOS 26.2 · **Notes:** Move the voice-input decision and demo-phone confirmation to M0. Physical phone test stays in M4. Later revised in #12: Expo Go keyboard dictation and typing (PR #21).

### D-T7 Which model runs the parser (O3, joint with Integration)
- **Current architecture:** Open; to be decided by the GPU setup test (M1-INT-07).
- **Recommendation:** Reuse Qwen3-VL-4B (already loaded for vision). Switch to a separate small text model only if latency under vision load breaks the 2 s answer target.
- **Why:** One model to host means less GPU memory and cost. You develop against the mock either way.
- ☑ Approve ☐ Change · **Notes:** Approved on PR #6.
