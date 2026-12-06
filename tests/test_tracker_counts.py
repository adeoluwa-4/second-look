"""scripts/tracker_counts.py: progress rows are recomputed from the task rows."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("tracker_counts", ROOT / "scripts/tracker_counts.py")
tc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tc)

HEAD = """# Tracker

### By milestone
| Milestone | Tasks | Completed | In progress / review | Blocked | Checkpoint |
|---|---|---|---|---|---|
{m0}
| M1 Shared | 9 | 9 | 9 | 9 | — |

### By workstream
| Workstream | Tasks | Completed | Next task |
|---|---|---|---|
| Vision | 9 | 9 | keep this text |
| Text | 9 | 9 | — |
| Integration | 9 | 9 | — |
| Shared (ALL) | 9 | 9 | — |

### Checkpoint approvals
| Checkpoint | Vision |
|---|---|

## 3. Upcoming dependencies
| When this completes | It unblocks |
|---|---|
| M0-VIS-09 | not a task row, outside section 4 |

## 4. Tasks
| ID | Task | Owner | Pri | Depends on | Status | Acceptance |
|---|---|---|---|---|---|---|
| M0-VIS-01 | a | VIS | P0 | — | COMPLETED | x |
| M0-INT-01 | `A|B` switch | INT | P0 | — | IN_REVIEW | x |
| M0-TXT-01 | c | TXT | P0 | — | DEFERRED | x |
| M1-ALL-01 | d | ALL | P0 | — | BLOCKED | x |
| M1-INT-02 | e | INT + VIS | P0 | — | IN_PROGRESS | x |
"""
M0_ROW = "| M0 Architecture | 9 | 9 | 9 | 9 | C1 reached |"


def _tracker(m0: str = M0_ROW) -> str:
    return HEAD.format(m0=m0)


def test_recompute_counts_from_task_rows() -> None:
    out = tc.recompute(_tracker())
    assert "| M0 Architecture | 3 | 1 | 1 | 0 | C1 reached |" in out
    assert "| M1 Shared | 2 | 0 | 1 | 1 | — |" in out
    assert "| Vision | 1 | 1 | keep this text |" in out
    assert "| Text | 1 | 0 | — |" in out
    assert "| Integration | 2 | 0 | — |" in out
    assert "| Shared (ALL) | 1 | 0 | — |" in out
    assert tc.recompute(out) == out  # idempotent


def test_check_and_write(tmp_path: Path) -> None:
    path = tmp_path / "T.md"
    path.write_bytes(_tracker().replace("\n", "\r\n").encode())
    assert tc.main(["--check", "--path", str(path)]) == 1
    assert tc.main(["--write", "--path", str(path)]) == 0
    assert b"\r\n" in path.read_bytes()  # line endings preserved
    assert tc.main(["--check", "--path", str(path)]) == 0


def test_write_resolves_conflict_inside_progress_table(tmp_path: Path) -> None:
    conflict = (
        "<<<<<<< HEAD\n"
        + M0_ROW
        + "\n=======\n| M0 Architecture | 1 | 1 | 1 | 1 | C1 reached |\n>>>>>>> main"
    )  # the sides differ only in the numbers
    path = tmp_path / "T.md"
    path.write_text(_tracker(conflict), encoding="utf-8")
    assert tc.main(["--check", "--path", str(path)]) == 2
    assert tc.main(["--write", "--path", str(path)]) == 0
    text = path.read_text(encoding="utf-8")
    assert "<<<<<<<" not in text
    assert "| M0 Architecture | 3 | 1 | 1 | 0 | C1 reached |" in text


def test_conflict_outside_progress_tables_is_refused() -> None:
    bad = (
        _tracker()
        .replace("| M0-VIS-01 | a |", "<<<<<<< HEAD\n| M0-VIS-01 | a |", 1)
        .replace("| M0-INT-01 |", "=======\n>>>>>>> main\n| M0-INT-01 |", 1)
    )
    with pytest.raises(tc.TrackerError, match="outside the progress tables"):
        tc.recompute(bad)


def test_unknown_status_is_an_error() -> None:
    with pytest.raises(tc.TrackerError, match="unknown status"):
        tc.recompute(_tracker().replace("BLOCKED", "STUCK"))


def test_missing_tasks_section_is_an_error() -> None:
    with pytest.raises(tc.TrackerError, match="heading"):
        tc.recompute(_tracker().replace("## 4. Tasks", "## Tasks"))


def _hunk(ours: str, theirs: str, label: str = "origin/main") -> str:
    return f"<<<<<<< HEAD\n{ours}\n=======\n{theirs}\n>>>>>>> {label}"


def test_write_refuses_when_checkpoint_text_differs(tmp_path: Path, capsys) -> None:
    conflict = _hunk(M0_ROW, "| M0 Architecture | 1 | 1 | 1 | 1 | C1 reached 2026-12-05 |")
    path = tmp_path / "T.md"
    original = _tracker(conflict)
    path.write_text(original, encoding="utf-8")
    assert tc.main(["--write", "--path", str(path)]) == 3
    assert path.read_text(encoding="utf-8") == original  # nothing written
    err = capsys.readouterr().err
    assert (
        "row 'M0 Architecture', Checkpoint: HEAD 'C1 reached' / origin/main 'C1 reached 2026-12-05'"
        in err
    )
    assert "rerun --write" in err

    # After picking the text by hand (any numbers), --write finishes the job.
    path.write_text(
        _tracker("| M0 Architecture | 0 | 0 | 0 | 0 | C1 reached 2026-12-05 |"), encoding="utf-8"
    )
    assert tc.main(["--write", "--path", str(path)]) == 0
    text = path.read_text(encoding="utf-8")
    assert "| M0 Architecture | 3 | 1 | 1 | 0 | C1 reached 2026-12-05 |" in text


def test_write_refuses_when_next_task_differs() -> None:
    text = _tracker().replace(
        "| Vision | 9 | 9 | keep this text |",
        _hunk("| Vision | 9 | 9 | keep this text |", "| Vision | 2 | 1 | newer plan |"),
    )
    with pytest.raises(tc.TextConflict, match="row 'Vision', Next task: HEAD 'keep this text'"):
        tc.recompute(text)


def test_write_refuses_when_a_row_is_on_one_side_only() -> None:
    conflict = _hunk(M0_ROW, "| M0 Renamed | 3 | 1 | 1 | 0 | C1 reached |")
    with pytest.raises(tc.TextConflict) as info:
        tc.recompute(_tracker(conflict))
    assert "row 'M0 Architecture' is only on the HEAD side" in str(info.value)
    assert "row 'M0 Renamed' is only on the origin/main side" in str(info.value)


def test_numbers_only_conflict_in_workstream_table_resolves() -> None:
    text = _tracker().replace(
        "| Text | 9 | 9 | — |", _hunk("| Text | 9 | 9 | — |", "| Text | 4 | 2 | — |")
    )
    assert "| Text | 1 | 0 | — |" in tc.recompute(text)
