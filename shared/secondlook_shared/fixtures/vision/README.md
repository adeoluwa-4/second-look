# fixtures/vision/

Synthetic `FrameAnalysis` JSON examples (M1-VIS-01, Ali). No images.

The worker mock accepts `b"mock:<filename stem>"` as its image argument in
direct tests. Ordinary image bytes yield the empty case. The API still requires
valid media. The mock echoes the caller's frame ID, session ID, capture time,
and reference version.

Both `empty` (no item observed) and `none_saved` (items lacked a useful
placement clue) have a completed status and zero sightings. The worker contract
has no field for unsaved observations. The failed case has an error and zero
sightings. The examples are independent of the final demo item list. The JSON in
`invalid/` is for contract rejection tests and is never returned by the mock.
