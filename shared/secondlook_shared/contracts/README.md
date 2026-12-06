# contracts/

Pydantic v2 models from MASTER_SPEC §7.3 (M1-INT-01), `CONTRACT_VERSION = "0.3.0"`.
Import everything from `secondlook_shared.contracts`.

- Every model rejects unknown fields and strips whitespace from strings; `item`,
  `suggested_item` and attributes are also lowercased (§7.5).
- Length caps the spec does not number are named constants in `_base.py`.
- `ParsedQuestion` drops `suggested_item` when `item` is set. The `known_items` check
  cannot run inside the model: the backend must call
  `apply_known_items(parsed, known_items)` on every parsed question before using
  `suggested_item` (§7.5, §7.7).
