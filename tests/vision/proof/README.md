# Proof test (M2-VIS-05, #59)

Scores a Vision provider on 15-20 labeled photos. **Photos stay local** (Git ignores image
files); only `labels.json` and `score.py` are committed.

1. Photograph 15-20 frames covering every demo item in MASTER_SPEC §13.1: keys, wallet,
   glasses, remote (two look-alikes), and optionally mug and phone. Include target-free
   frames, a dim or blurry frame, a half-hidden item and a doorway shot.
2. Copy `labels.example.json` to `labels.json` and label one entry per photo. Each item
   needs `item` (the demo name) and `surface` (a word the spoken location must contain, such
   as `counter`).
3. Score the mock today, the real model once it is deployed:

```bash
python tests/vision/proof/score.py tests/vision/proof/labels.json --images ~/proof-photos \
    --provider secondlook_vision.mock:analyze_frame
```

For the real model, collect `[{"file", "seconds", "raw"}]` from the worker and pass
`--results results.json` instead. `--json` prints the summary for the tracker.

**JSON validity does not count partly malformed frames (#141).** A frame whose JSON is valid
but has some malformed entries completes with those entries dropped, so it still counts as
valid and the drops show up only as lower recall (a frame whose entries are all malformed
still fails and counts as invalid). For the real-model run, also report the malformed-entry
count from the worker logs, which never include entry content, next to validity:

```bash
grep -o 'dropped invalid sighting entries: dropped=[0-9]*' worker.log \
    | awk -F= '{n += $2; f++} END {print n + 0, "entries dropped in", f + 0, "frames"}'
```

where `worker.log` is the saved worker output for the run (e.g. `modal app logs`).
