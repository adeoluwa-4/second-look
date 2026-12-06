# vision/

Package `secondlook_vision`: screening, room matching, item description and a mock (MASTER_SPEC §6.1). Owner: Ali. No FastAPI or Modal code here.

Call `secondlook_vision.describe.describe_frame(..., client=client)` with a
`DescriptionClient` that enforces the supplied JSON schema during Qwen
decoding. A malformed response or model error produces a failed
`FrameAnalysis`. The GPU client and room evidence are supplied by the vision
worker (#58).
