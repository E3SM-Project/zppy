"""Render the failing-only section of the image summary, grouped by task.

``test_images_summary.md`` has one row per cfg and task. A reviewer usually
wants the rows that need attention, gathered by the task whose developers have
to look at them; this module produces that from the summary file alone, so it
works on a summary from any run.
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import DefaultDict, List, Optional, Sequence, Tuple

TableRow = Tuple[str, List[str]]

# The summary's current attention column. "Total needing attention" counts
# missing images and every other reviewable difference.
TOTAL_ATTENTION_COLUMN: str = "Total needing attention"
# Older summaries had no total, only these two.
LEGACY_ATTENTION_COLUMNS: Tuple[str, str] = ("Missing images", "Needs review")


def _parse_summary_table(
    lines: Sequence[str],
) -> Tuple[Optional[str], List[str], List[TableRow]]:
    header: Optional[str] = None
    header_cols: List[str] = []
    rows: List[TableRow] = []
    in_table: bool = False

    for line in lines:
        stripped: str = line.strip()
        if stripped.startswith("| Test name"):
            header = line.rstrip("\n")
            header_cols = [col.strip() for col in stripped.strip("|").split("|")]
            in_table = True
            continue
        if in_table and stripped.startswith("| ---"):
            continue
        if in_table and stripped.startswith("|"):
            cols: List[str] = [col.strip() for col in stripped.strip("|").split("|")]
            rows.append((line.rstrip("\n"), cols))
        elif in_table:
            in_table = False

    return header, header_cols, rows


def _has_failures(value: str) -> bool:
    """Whether a cell starts with a nonzero count, e.g. "3 ([list](...))"."""
    match = re.match(r"\s*(\d+)", value)
    if match is None:
        return False
    return int(match.group(1)) > 0


def _match_task(name: str, tasks: Sequence[str]) -> str:
    tokens = {token for token in re.split(r"[^A-Za-z0-9_]+", name) if token}
    # Longest first, so a task that ends with another task's name wins.
    for task in sorted(tasks, key=len, reverse=True):
        if name == task or name.endswith(f"_{task}") or task in tokens:
            return task
    return "other"


def _attention_indices(header_cols: List[str]) -> Optional[List[int]]:
    if TOTAL_ATTENTION_COLUMN in header_cols:
        return [header_cols.index(TOTAL_ATTENTION_COLUMN)]
    if all(column in header_cols for column in LEGACY_ATTENTION_COLUMNS):
        return [header_cols.index(column) for column in LEGACY_ATTENTION_COLUMNS]
    return None


def render_failing_image_summary_text(text: str, tasks: Sequence[str]) -> str:
    """Render the failing-only rows of a summary's text, grouped by task."""
    header, header_cols, rows = _parse_summary_table(text.splitlines())
    indices = _attention_indices(header_cols) if header is not None else None
    if header is None or indices is None:
        return "Unable to identify failing image-check columns.\n"

    separator: str = "| " + " | ".join(["---"] * len(header_cols)) + " |"
    by_task: DefaultDict[str, List[str]] = defaultdict(list)
    for line, cols in rows:
        if len(cols) <= max(indices):
            continue
        if any(_has_failures(cols[index]) for index in indices):
            by_task[_match_task(cols[0], tasks)].append(line)

    if not by_task:
        return "No failing image-check tests.\n"

    output_lines: List[str] = []
    for task in sorted(by_task):
        output_lines.extend([f"`{task}`", "", header, separator, *by_task[task], ""])
    return "\n".join(output_lines).rstrip() + "\n"


def render_failing_image_summary(summary_file: str, tasks: Sequence[str]) -> str:
    """Render the failing-only rows of a summary file, grouped by task."""
    return render_failing_image_summary_text(Path(summary_file).read_text(), tasks)


def main(argv: Sequence[str] | None = None) -> int:
    args: Sequence[str] = sys.argv[1:] if argv is None else argv
    if not args:
        raise SystemExit(
            "Usage: python -m tests.integration.image_summary_report"
            " <summary_file> [task...]"
        )
    sys.stdout.write(render_failing_image_summary(args[0], args[1:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
