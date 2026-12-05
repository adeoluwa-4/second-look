# SecondLook team skills

Open the trusted repository root in Codex. The tracked `.agents/skills/<name>/SKILL.md` folders are discovered from the checkout. Use `/skills` or type `$` and select a skill. Each skill can also trigger automatically within the scope in its description. Reopen Codex if a checkout change is missing from the picker. No installer or personal skill is needed. The root ignore rule still covers new untracked skill files. To share an intentional addition, force-add its exact path after review. [Codex skill discovery and invocation](https://learn.chatgpt.com/docs/build-skills)

| Skill | Who and when | Example prompt | Tools and limits |
| --- | --- | --- | --- |
| [secondlook-contracts](secondlook-contracts/SKILL.md) | Integration, backend, storage, vision, audio, and mobile developers changing a shared interface | “Use $secondlook-contracts to update the frame fixture and check that a retry cannot duplicate sightings.” | Code and design inspection. Use existing schema tooling, mocks, and tests when available. No bundled runner. |
| [secondlook-mobile](secondlook-mobile/SKILL.md) | Expo developers working on screens or device I/O | “Use $secondlook-mobile to check what happens when microphone access is denied during camera preview.” | Expo Go or the appropriate development build. Native evidence requires the demo phone, and local iOS development builds require Xcode and signing. |
| [secondlook-review-critique](secondlook-review-critique/SKILL.md) | Any agent asked to review a pull request alongside other independent agent reviewers | “Use $secondlook-review-critique as Reviewer B on PR #4, sections 6 and 7 of MASTER_SPEC.” | `gh` CLI. Posts one `COMMENT` review per review cycle, never approves or requests changes, then stops. |
| [secondlook-verify](secondlook-verify/SKILL.md) | Any contributor reviewing a diff or checking a completion claim | “Use $secondlook-verify to review this branch and report which checks ran.” | Git and the checkout's existing checks. Report missing tools and untested device or hosted paths. |

All four skills contain instructions only. Publishing, deployment, and hosted inference are outside automatic invocation. For a shared API change the contracts skill guides the change. For permission or device behavior the mobile skill guides the implementation. Verification applies at review or completion, including when the same change uses one of the other skills.

## Project scope

The [vision](../../docs/COMPUTER_VISION.md), [voice](../../docs/VOICE_AUDIO.md), and [integration](../../docs/INTEGRATION_DESIGN.md) designs govern product decisions. Mobile owns caretaker setup, camera upload and cache cleanup, input permissions, and the chat and playback experience. Vision owns frame screening, room references and matching, and multi-item observations. Audio owns transcription, intent and follow-up behavior, and speech playback. Backend and storage own validation, write semantics and search of completed sightings. Integration and hosting own the shared contract, queue and deployments, permissions, and free-use limits.

The demo centers on one home, named rooms, selective camera analysis, last-seen evidence, and matching spoken and written answers. Person identification, live guidance and mapping, persistent physical identity, and multi-device accounts are deferred. Status of the phone speech path, model runtime and capacity, route and payload details, and continuation state comes from the designs and team decisions.

## Baseline audit

The starting point was [SecondLook commit 263afde](https://github.com/adeoluwa-4/second-look/tree/263afdebb8c5076095cdff253ca055c6b653bc4d/.agents/skills). The base contained six tracked skills and no app, backend, or test tooling.

| Baseline skill | Classification | Clean-checkout fit and disposition |
| --- | --- | --- |
| `code-review` | Consolidate | Explicit, text-only Sentry-style review worked without setup. Preserved practical regression, security, performance, and component-boundary checks in verification and contracts. Removed duplicate entry point and Django-specific examples. |
| `frontend-design` | Consolidate | Text-only design guidance was usable, with a bundled Apache-2.0 license. Replaced web-first hero and CSS guidance with team-authored Expo instructions that retain the useful plain-language, accessible-control and clear failure-state guidance. |
| `playwright-cli` | Remove | Browser and Node CLI/browser setup would be needed. No browser app is planned for the core demo, and browser automation cannot establish native camera, mic, audio-session or cache behavior. The removed bundle also included global installation, storage-state and PR-upload recipes. |
| `semgrep` | Remove | An optional whole-repo audit, overlapping basic diff review for this prototype. The runner requires external tools, fetches registry and third-party rules, supports licensed Pro mode, and writes scan artifacts. No repository rules, scanner toolchain or recurring full-audit workflow is documented. Keep targeted defensive review in verification. |
| `verification-before-completion` | Adapt | Usable as Markdown from checkout. Renamed and shortened, retaining fresh evidence and adding SecondLook-specific distinctions between seeded, phone and hosted results. Added the upstream MIT notice. |
| `web-design-guidelines` | Remove | Offline pinned Vercel rules were usable for a web UI, but the target is React Native. HTML, DOM and CSS checks duplicate the general UI review role. The mobile skill retains applicable accessibility goals in native terms. |

## Public sources

Star counts are repository-level snapshots from the GitHub API during this review. Push dates describe repository activity, and the linked revisions identify the inspected artifacts.

| Candidate | Stars and recent activity | License and decision |
| --- | --- | --- |
| [Superpowers verification-before-completion](https://github.com/obra/superpowers/tree/3be5aad3dd2400ef23b15680969f4bcd3b6d7b8b/skills/verification-before-completion) | 333,236 stars, last repo push Nov 28, 2026 | MIT. The existing skill follows the same workflow. This revision is the reference for the adaptation. Adapted as `secondlook-verify`, with [upstream copyright and terms](secondlook-verify/LICENSE.txt). The upstream skill is text only and carries no runner. |
| [OpenAI Playwright](https://github.com/openai/skills/tree/a5119697b819090e00e5d11ee1d86834d7c1043a/skills/.curated/playwright) | 29,331 stars, last repo push Oct 28, 2026 | Skill-level Apache-2.0 with NOTICE. The wrapper runs unpinned Playwright through `npx --yes`. Browser use duplicates the removed browser skill and leaves native behavior untested. No files copied. |
| [Anthropic webapp-testing](https://github.com/anthropics/skills/tree/b9e19e6f44773509fbdd7001d77ff41a49a486c1/skills/webapp-testing) | 204,706 stars, last repo push Dec 4, 2026 | Skill-level Apache-2.0. Requires Python Playwright and browser binaries. Its helper launches supplied shell commands and polls local ports. It covers browser apps and adds no native evidence. No files copied. |
| [Expo development client](https://github.com/expo/skills/tree/1223b9b2e3e2081f6728369472601990515d9c58/plugins/expo/skills/expo-dev-client) | 4,302 stars, last repo push Dec 4, 2026 | MIT. Good reference for local versus custom builds. Its instructions also run unpinned CLIs and include EAS builds and TestFlight submission. The team needs device and privacy checks tied to the selected phone path. No files copied. |

`secondlook-contracts` and `secondlook-mobile` are team-authored from the project designs. Their general review and accessibility guidance is written for this project. No public scripts, global tools, credentials, or dependencies are bundled.
