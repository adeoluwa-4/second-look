# ADR-0004: Voice input — Expo Go keyboard dictation and typing

| Field | Value |
|---|---|
| Decision ID | ADR-0004 |
| Date | 2026-12-05 |
| Status | Accepted (revised 2026-12-06, PR #21) |
| Affected components | Text · Integration |
| Approvers | Text (owner); Integration (review on PR #21) |

## Context

Ade selected Expo Go for the demo and accepted two taps to start dictation. The demo phone is Ade’s iPhone 16 running iOS 26.2. Keyboard Dictation must be enabled on the phone. The earlier custom development-build plan is superseded if this revision is merged.

## Decision

The app’s microphone button focuses an editable question field and opens the keyboard. The user taps the iPhone keyboard microphone, speaks, then finishes dictation and submits with Search or Find my item. The app sends the resulting text as input_mode: typed. Typed entry is always available. The backend interprets the question and returns one answer, which the phone displays and reads using expo-speech.

The demo uses no app-controlled native recognizer or server Whisper transcription. A custom development build and local signing are not required for this input flow. Keyboard dictation processing is controlled by iOS and its settings; this decision does not guarantee offline recognition.

## Consequences

No speech-library microphone permissions or app audio upload are needed for this flow. The app cannot trigger the keyboard microphone or reliably detect when keyboard dictation finishes. Submission remains explicit to avoid searching before the person has finished the question.

Test dictation, typed submission, and playback on the physical phone alongside the camera. Native-recognizer go/no-go thresholds are replaced by verification of this keyboard flow. Physical testing remains outstanding.

## Integration follow-up

Retain existing shared contracts until Integration decides whether to remove unused audio routes and worker interfaces. Those interfaces are outside the selected demo voice path. Any code cleanup should use a separate implementation PR.

## History
- **2026-12-05 (C1):** native phone speech through a development build as the planned primary, server Whisper as fallback, typing always available.
- **2026-12-06 (PR #21):** replaced by Expo Go with iPhone keyboard dictation and typing. No development build and no Whisper in the demo. The ADR was revised in place instead of superseded, to keep one voice ADR.
