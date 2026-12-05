---
name: secondlook-mobile
description: Use when implementing or diagnosing SecondLook Expo screens or phone camera, microphone, permission, or speech playback behavior.
---

# SecondLook mobile

Team-authored.

1. Read [voice](../../../docs/VOICE_AUDIO.md), [vision](../../../docs/COMPUTER_VISION.md), and the relevant [integration sections](../../../docs/INTEGRATION_DESIGN.md). Check which features the selected build exposes. Expo Go, a custom development build, and typed input exercise different paths. Follow the current speech decision and its device-test conditions.
2. Write clear controls and short, actionable states for room setup, listening, waiting, retry, and unavailable input. Use readable text, accessible names, adequate touch targets, and simple focus order. Keep typed input available. Show the final question and speak exactly the visible answer after microphone capture ends. Preserve uncertainty about room, placement, ownership, and elapsed time.
3. Trace permission and media lifetimes for the affected path. Check phone cache cleanup after success, network failure, and interruption. Use disposable local fixtures or consenting demo participants consistent with the design. Keep images, recordings, auth state, and sensitive logs out of Git and PR artifacts. Confirm audio upload disclosure for the server path and on-device behavior for the native path.
4. Use existing project tooling for the app build and local mock or backend connection. For a native claim, exercise the actual demo phone and build. Check camera preview while listening, final transcript submission, denial or recognizer failure, and playback. Record the build, device, test mode and observed result. Browser and simulator checks cover only the behavior actually exercised.

Use local fixtures for routine checks. Request explicit authorization for hosted inference or deployment when the user has not already authorized it.
