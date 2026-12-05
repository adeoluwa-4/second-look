---
name: secondlook-contracts
description: Use when changing a SecondLook API, worker payload, database record, or recall continuation that crosses component boundaries.
---

# SecondLook contracts

Team-authored.

1. Read the relevant sections of [integration](../../../docs/INTEGRATION_DESIGN.md), [vision](../../../docs/COMPUTER_VISION.md), and [voice](../../../docs/VOICE_AUDIO.md). Identify the producer, consumer, and agreed contract. Record unresolved alternatives for their owners. Follow explicit supersessions and preserve open decisions.
2. Compare the actual route, encoding, fields, optional versus null values, IDs, timestamp semantics, and failure outcomes at both ends. Update existing schema, fixtures, and generated client types together when the change affects them. Keep model-specific payloads behind the worker boundary.
3. Exercise the affected path with synthetic fixtures or an existing mock provider. Cover relevant cases:
   - Room setup and return visit with the same room ID and current reference set. A weak match stays unknown.
   - A frame with several observations, including two of the same label and independent unknown room or placement. Search each observation without requiring a physical object ID.
   - A retry of the same frame, an older frame arriving late, and a later observation at a different spot. Confirm stored history and capture-time ordering.
   - An initial question and spoken rejection, using agreed continuation semantics. Check that the next answer is distinct, pending frames remain outside completed history, and empty history differs from unavailable storage.
4. Review the diff for compatibility with existing consumers and saved data. A successful response is only useful if the client can interpret it. Keep credentials server-side and use synthetic records when inspecting payloads and logs.
