# C1 decision table (PR author)

Closes the review cycle on PR #6. Every point raised by a reviewer, and what was done with it.

| From | Point | Decision | Applied in |
| --- | --- | --- | --- |
| Ali | Vision C1 approved: internal model calls, adjustable starting settings, backup model with Vision approval and the same proof test | Accept | ADR-0002, ADR-0003, MASTER_SPEC §6.1 |
| Ali | O4: `room_match_score` on the frame, room per sighting, `bbox` normalized 0–1 | Accept | MASTER_SPEC §7.3, §14.2 |
| Ali | Anchor stays fixed; extra views don't reset it; under load a clear new view beats a duplicate anchor | Accept | ADR-0002, MASTER_SPEC §6.1, §14.2 O6 |
| Ali | Save an item only with a useful location clue; otherwise `completed` with `sightings: []`; failures separate | Accept | MASTER_SPEC §6.1, §7.3 (`location` required), M1-VIS-01 |
| Ali | Per-item `room_tentative`, spoken as "probably in the living room"; no supported room → null plus surface or landmark | Accept | MASTER_SPEC FR-11, §7.3, §6.2 |
| Ali | Save the first clear sighting per glance, skip repeats, update `last_seen_at` once when the glance ends | Accept | MASTER_SPEC §7.6 rule 4 |
| Ade | D-T1, D-T3, D-T4, D-T5, D-T7 | Accept | ADR-0005, MASTER_SPEC §6.2, §7 |
| Ade | D-T2: ask a follow-up when the item is unclear or only described | Accept, with neutral wording "Do you mean the keys?" | MASTER_SPEC FR-11, §7.3 (`reply`), §7.7, ADR-0005 |
| Ade | D-T6: voice decision and demo phone move to M0; native speech is the planned primary | Accept | ADR-0004, MASTER_SPEC §9, tracker M0-TXT-02 (#12) |
| Ade | Added after C1 (#8, 2026-12-05): `ParsedQuestion.suggested_item` lets the parser propose a known item for a described one, so "Do you mean the keys?" can be produced; kept only when `item` is null and it exactly equals a known item; never searched until `reply = "yes"` | Accept (Integration, #8) | MASTER_SPEC §7.3 (`CONTRACT_VERSION` 0.2.0), §7.5, §7.7; ADR-0005 note; tracker M1-TXT-01 |
| Chipo | D-I1, D-I2, D-I5, D-I6 | Accept | MASTER_SPEC §7, §8, §9, §14.2 |
| Chipo | D-I3: no single owner for shared files | Accept | MASTER_SPEC §8.2, guidelines §1, roadmap §4 |
| Chipo | D-I4: usage limit $35, spend limit $5, notification | Accept | ADR-0001, MASTER_SPEC §9, tracker M1-INT-08 |
| Chipo | D-I7: no squash default, no branch protection, git skill unchanged | Defer | Guidelines §2, §5; tracker M0-INT-02 |

## Defaults for the remaining questions
These stand unless the owner objects in their M0 issue; an objection is a small doc PR.

| Question | Default | Owner |
| --- | --- | --- |
| What ends a glance? | ~10 s without seeing that item, or a room change | Ali |
| What does "within ~5%" mean in the cap test? | Within 5 percentage points of recall at 10/min | Ali |
| Tentative-room wording | "…on the counter, probably in the living room, at 3:40 PM" | Ade |
| Clarifying wording | "Do you mean the keys?" (never "your keys") | Ade |
| How a yes/no is handled | The backend keeps a pending item; `ParsedQuestion.reply` = yes/no resolves it; no new intent | Ade |

The critique phase for C1 is closed. Further work happens in issues (#7, #9–#13).
