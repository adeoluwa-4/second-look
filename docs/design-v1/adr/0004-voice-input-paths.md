# ADR-0004: Voice input — native speech candidate primary, Whisper fallback, typed

| Field | Value |
|---|---|
| Decision ID | ADR-0004 |
| Date | 2026-12-05 |
| Status | Accepted |
| Affected components | Text · Integration |
| Approvers | Text (owner); Integration |

## Context
Native speech recognition (`expo-speech-recognition`) needs an Expo development build; Expo Go cannot load it. Teammates work on different machines; only one Mac is available.

## Options considered
| Option | Pros | Cons |
|---|---|---|
| Native only | Free, fast, on-device, private | Dev build required; unverified on the demo phone |
| Server Whisper only | Measured (0.28 s warm STT), works in Expo Go | GPU cost, network dependency, audio upload |
| Native primary + Whisper fallback + typed | Works everywhere; best path when available | Two code paths |

## Decision
Three paths behind one voice adapter and one endpoint. At C1 the voice owner set native as the **planned primary**, with the demo phone confirmed in M0 (M0-TXT-02). Native stays primary if it passes the device test (item word ≥ ~90%, median delay ≤ ~1 s, offline, with camera open); otherwise Whisper is primary. Typed is always available. `expo-speech` speaks the answer after the mic stops.

## Consequences
Guarded native import so Expo Go never crashes. `ios/` and `android/` are not committed. Device test task on the demo phone.
