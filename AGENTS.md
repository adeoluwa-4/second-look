# Rules for coding agents

Read `docs/design-v1/CONTRIBUTION_GUIDELINES.md` and `docs/design-v1/MASTER_SPEC.md` before changing anything.

- Work only on the task (GitHub issue) you were given, on its own branch (`vision/`, `text/`, `integration/`, `fix/`, `docs/`). Change only files that task needs.
- Use mocks by default (`*_PROVIDER=mock`). Do not deploy, spend GPU credits or call hosted models unless the human asks.
- Never commit secrets, `.env`, images, video, audio, face data, model weights, `node_modules` or generated `app/ios` / `app/android`.
- Do not add tool or AI attribution, co-author lines or emojis to commits or PRs.
- Do not commit, push, open PRs or merge unless the human you work for asks.
- If a task raises a design question, stop and report it; design changes go in a small doc PR, not in code.
- Before saying a task is done, run `pytest` and `ruff check .` and report the actual output.
