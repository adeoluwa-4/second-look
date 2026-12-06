# tests/contracts/

Tests for this area. Run everything with `pytest` from the repo root.

`test_contract_suite.py` (M1-INT-06, checkpoint C2): every fixture and every mock output
validates; `snapshots/contracts.schema.json` catches any contract drift;
`snapshots/openapi.json` catches API drift (never skipped: a missing or broken backend import fails).

The app's handwritten request/response types (`app/src/api/types.ts`) are not checked by CI.
C2 manual check: for each route the app calls, compare its type in `types.ts` with the
matching schema in `snapshots/openapi.json`. Any PR that regenerates `openapi.json` updates
`types.ts` in the same PR.
After an agreed contract change (bump `CONTRACT_VERSION`, §8.3 approvals), regenerate:

```
UPDATE_SNAPSHOTS=1 pytest tests/contracts/test_contract_suite.py
```
