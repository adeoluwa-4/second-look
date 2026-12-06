"""Recompute the progress-count rows in docs/design-v1/TASK_TRACKER.md from its task rows.

The "By milestone" and "By workstream" tables in section 1 are derived data. Editing them by
hand makes almost every PR conflict, so this script owns their numeric columns:

    python scripts/tracker_counts.py --check   # exit 1 if the counts are stale
    python scripts/tracker_counts.py --write   # rewrite the counts in place

Rules (they match how the rows were counted by hand):
- A task row is a table row in section 4 (from ``## 4.`` to the next ``## `` heading) whose first cell is an ID like ``M2-VIS-01``.
- Milestone = the ``Mn`` prefix; workstream = the middle code (VIS, TXT, INT, ALL).
- "In progress / review" counts IN_PROGRESS and IN_REVIEW. DEFERRED rows still count as tasks.
- Text columns (Checkpoint, Next task) are never changed.

``--write`` also resolves git conflict hunks that lie entirely inside the two progress tables:
it keeps the first side of each hunk (the text columns) and recomputes the counts. In a
``git merge`` that is your branch; in a rebase the sides swap, so check ``git diff`` after.
A conflict anywhere else is left alone and the script exits 2.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

TRACKER = Path(__file__).resolve().parent.parent / "docs" / "design-v1" / "TASK_TRACKER.md"

TASK_ID = re.compile(r"^(M\d+)-(VIS|TXT|INT|ALL)-\d+$")
STATUSES = {"NOT_STARTED", "IN_PROGRESS", "IN_REVIEW", "BLOCKED", "COMPLETED", "DEFERRED"}
WORKSTREAMS = {"Vision": "VIS", "Text": "TXT", "Integration": "INT", "Shared (ALL)": "ALL"}
MILESTONE_HEADER = "### By milestone"
WORKSTREAM_HEADER = "### By workstream"
TASKS_HEADER = "## 4."
CONFLICT_START, CONFLICT_MID, CONFLICT_END = "<<<<<<<", "=======", ">>>>>>>"


class TrackerError(Exception):
    """The tracker cannot be parsed or has conflicts outside the progress tables."""


def _cells(line: str) -> list[str]:
    """Split a table row on ``|``, ignoring pipes inside code spans or escaped as ``\\|``."""
    cells, cur, in_code, prev = [], [], False, ""
    for ch in line.strip().strip("|"):
        if ch == "`":
            in_code = not in_code
        if ch == "|" and not in_code and prev != "\\":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
        prev = ch
    cells.append("".join(cur).strip())
    return cells


def count_tasks(lines: list[str]) -> tuple[Counter, Counter]:
    """Return (per-milestone, per-workstream) counters keyed by (group, bucket)."""
    by_ms: Counter = Counter()
    by_ws: Counter = Counter()
    in_tasks = found = False
    for line in lines:
        if line.startswith("## "):
            in_tasks = line.startswith(TASKS_HEADER)
            found = found or in_tasks
        if not in_tasks or not line.startswith("|"):
            continue
        cells = _cells(line)
        m = TASK_ID.match(cells[0])
        if not m:
            continue
        status = cells[5] if len(cells) > 5 else ""
        if status not in STATUSES:
            raise TrackerError(f"{cells[0]}: unknown status {status!r}")
        milestone, ws = m.groups()
        bucket = {"COMPLETED": "done", "IN_PROGRESS": "active", "IN_REVIEW": "active"}.get(
            status, "blocked" if status == "BLOCKED" else None
        )
        for counter, key in ((by_ms, milestone), (by_ws, ws)):
            counter[(key, "tasks")] += 1
            if bucket:
                counter[(key, bucket)] += 1
    if not found:
        raise TrackerError(f"missing a {TASKS_HEADER!r} heading")
    return by_ms, by_ws


def _resolve_progress_conflicts(lines: list[str]) -> list[str]:
    """Keep the current side of conflict hunks that sit inside the progress tables."""
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not lines[i].startswith(CONFLICT_START):
            out.append(lines[i])
            i += 1
            continue
        try:
            mid = next(j for j in range(i + 1, len(lines)) if lines[j].startswith(CONFLICT_MID))
            end = next(j for j in range(mid + 1, len(lines)) if lines[j].startswith(CONFLICT_END))
        except StopIteration as exc:
            raise TrackerError(f"unterminated conflict at line {i + 1}") from exc
        ours, theirs = lines[i + 1 : mid], lines[mid + 1 : end]
        before = next((ln for ln in reversed(out) if ln.startswith("### ")), "")
        in_tables = before in (MILESTONE_HEADER, WORKSTREAM_HEADER) and all(
            ln.startswith("|") for ln in ours + theirs
        )
        if not in_tables:
            raise TrackerError(f"conflict outside the progress tables at line {i + 1}")
        out.extend(ours)
        i = end + 1
    return out


def _rewrite_table(lines: list[str], header: str, key_of, counts: Counter, cols) -> None:
    """Rewrite numeric columns ``cols`` (index -> bucket) for each row in the table."""
    try:
        start = lines.index(header)
    except ValueError as exc:
        raise TrackerError(f"missing {header!r}") from exc
    seen = set()
    for i in range(start + 3, len(lines)):  # skip header, column row, separator
        if not lines[i].startswith("|"):
            break
        cells = _cells(lines[i])
        key = key_of(cells[0])
        if key is None:
            raise TrackerError(f"unrecognised row in {header!r}: {cells[0]!r}")
        seen.add(key)
        for idx, bucket in cols.items():
            cells[idx] = str(counts[(key, bucket)])
        lines[i] = "| " + " | ".join(cells) + " |"
    missing = {k for k, _ in counts} - seen
    if missing:
        raise TrackerError(f"{header!r} has no row for {sorted(missing)}")


def recompute(text: str) -> str:
    """Return the tracker text with both progress tables recomputed."""
    trailing_newline = text.endswith("\n")
    lines = _resolve_progress_conflicts(text.splitlines())
    by_ms, by_ws = count_tasks(lines)
    _rewrite_table(
        lines,
        MILESTONE_HEADER,
        lambda c: m.group(1) if (m := re.match(r"^(M\d+)\b", c)) else None,
        by_ms,
        {1: "tasks", 2: "done", 3: "active", 4: "blocked"},
    )
    _rewrite_table(lines, WORKSTREAM_HEADER, WORKSTREAMS.get, by_ws, {1: "tasks", 2: "done"})
    return "\n".join(lines) + ("\n" if trailing_newline else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="exit 1 if the counts are stale")
    mode.add_argument("--write", action="store_true", help="update the counts in place")
    parser.add_argument("--path", type=Path, default=TRACKER, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    raw = args.path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    text = raw.replace("\r\n", "\n")
    try:
        if args.check and CONFLICT_START in text:
            raise TrackerError("tracker has conflict markers; run --write or resolve them")
        new = recompute(text)
    except TrackerError as exc:
        print(f"tracker_counts: {exc}", file=sys.stderr)
        return 2

    if new == text:
        print("tracker_counts: progress rows are up to date")
        return 0
    if args.check:
        print(
            "tracker_counts: progress rows are stale; "
            "run `python scripts/tracker_counts.py --write`",
            file=sys.stderr,
        )
        return 1
    args.path.write_text(new, encoding="utf-8", newline=newline)
    print(f"tracker_counts: updated {args.path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
