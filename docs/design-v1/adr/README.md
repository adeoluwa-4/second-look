# Architecture Decision Records

Write an ADR only for decisions that change architecture, a shared contract, a technology choice, privacy behavior, or cost. Minor implementation details go in PR descriptions.

Process: copy `0000-template.md` to the next number, open it with status **Proposed** in the PR that needs it, get approval from every affected workstream, then set **Accepted**. To change a decision, write a new ADR that supersedes the old one; never rewrite an accepted ADR.

| ADR | Title | Status | Affects |
|---|---|---|---|
| [0001](0001-modal-compute.md) | Host backend and models on Modal | Accepted | All |
| [0002](0002-vision-option-b.md) | Vision pipeline: Option B with Qwen3-VL-4B and DINOv2-S | Accepted (contingency clause Proposed) | Vision, Integration |
| [0003](0003-internal-model-calls.md) | Model calls are internal; backend is the sole DB writer | Accepted | All |
| [0004](0004-voice-input-paths.md) | Voice input: native speech candidate primary, Whisper fallback, typed | Accepted | Text, Integration |
| [0005](0005-llm-first-parser.md) | LLM-first question parser with strict output | Proposed (voice owner to confirm) | Text, Integration |
| [0006](0006-no-media-persistence.md) | No images or audio persisted | Accepted | All |
| [0007](0007-contract-first-monorepo.md) | Contract-first monorepo with mock providers | Proposed | All |
