# tests/e2e/

End-to-end tests. Run everything with `pytest` from the repo root.

- `test_typed_recall.py` (M3-ALL-01, checkpoint C3): the scripted typed-recall conversations in `shared/secondlook_shared/fixtures/e2e/typed_recall.json`, run in-process through the real `/assistant/query` route (rules parser and composer) over the `scripts/seed.py` sightings. No database, GPU or network; it runs in CI. Against the deployed stack, run the same list with `python scripts/smoke_deployed.py --url <base> --script` (see `scripts/README.md`).
