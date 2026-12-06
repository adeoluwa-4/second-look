# tests/contracts/

Tests for this area. Run everything with `pytest` from the repo root.

`test_contract_suite.py` (M1-INT-06, checkpoint C2): every fixture and every mock output
validates; `snapshots/contracts.schema.json` catches any contract drift;
`snapshots/openapi.json` catches API drift (skipped until the backend app exists, #32).
After an agreed contract change (bump `CONTRACT_VERSION`, §8.3 approvals), regenerate:

```
UPDATE_SNAPSHOTS=1 pytest tests/contracts/test_contract_suite.py
```
