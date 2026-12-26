"""Deterministic reports for the cfg suite test.

Two artifacts come out of every run, including one that failed partway:
``cfg-suite-report.json`` for machines and ``cfg-suite-report.md`` for
the weekly testing log. Both are written under the run's results directory.

Rendering never raises on a missing input. A run that died before producing an
artifact is exactly the run whose report a maintainer most needs.
"""

from __future__ import annotations

import argparse
import html
import logging
import os
from collections import OrderedDict
from datetime import datetime
from typing import Any, Dict, List, Sequence

from tests.cfg_suite.layout import RunLayout, read_json_object, write_json
from tests.cfg_suite.provenance import REPO_CONDA_PACKAGES
from tests.cfg_suite.slurm import job_passed
from tests.cfg_suite.validate import reviewable_count
from tests.integration.image_severity import REVIEWABLE_SEVERITIES
from tests.integration.image_summary_report import render_failing_image_summary_text

logger: logging.Logger = logging.getLogger(__name__)

SCHEMA_VERSION: int = 2
JSON_FILENAME: str = "cfg-suite-report.json"
MARKDOWN_FILENAME: str = "cfg-suite-report.md"
LEGACY_JSON_FILENAME: str = "complete-run-report.json"

# Written so the web portal can serve the report, matching how zppy sets the
# mode on its own provenance files.
REPORT_MODE: int = 0o644

_PASSED: str = "passed"


def render_report(status: Dict[str, Any], layout: RunLayout) -> Dict[str, Any]:
    """Build the report for one run from its status file."""
    stage: str = str(status.get("stage", "unknown"))
    image_check: Dict[str, Any] = _mapping(status.get("image_check"))
    sweep: Dict[str, Any] = _mapping(status.get("status_sweep"))
    pytest_results: List[Dict[str, Any]] = _sequence(status.get("pytest_results"))
    repos: Dict[str, Any] = _mapping(status.get("repos"))
    uses_unified: bool = bool(status.get("unified")) or any(
        _mapping(entry).get("environment_type") == "unified" for entry in repos.values()
    )

    severity_counts: "OrderedDict[str, int]" = OrderedDict(
        (str(name), int(count))
        for name, count in _mapping(image_check.get("severity_counts")).items()
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "status": _report_status(
            stage,
            sweep,
            pytest_results,
            image_check,
            _sequence(status.get("cancelled_jobs")),
        ),
        "stage": stage,
        "tag": status.get("tag"),
        "machine": status.get("machine"),
        "baseline": _mapping(status.get("baseline")),
        "baseline_by_cfg_task": _mapping(status.get("baseline_by_cfg_task")),
        "error": status.get("error"),
        "failed_during": status.get("failed_during", ""),
        "stage_times": _mapping(status.get("stage_times")),
        "setup_seconds": _mapping(status.get("setup_seconds")),
        "cancelled_jobs": _sequence(status.get("cancelled_jobs")),
        "cfgs": list(status.get("cfgs") or []),
        "tasks": list(status.get("tasks") or []),
        "repos": repos,
        "unified": _mapping(status.get("unified")),
        "pins": list(status.get("pin_dependencies") or []),
        "applied_pins": _mapping(status.get("applied_pins")),
        "unified_load_script": (
            status.get("unified_load_script", "") if uses_unified else ""
        ),
        "zppy_runtime": _mapping(status.get("zppy_runtime")),
        "status_sweep": {
            "ran": bool(sweep),
            "passed": bool(sweep.get("passed", False)),
            "failure_count": int(sweep.get("failure_count", 0) or 0),
            "failures_by_cfg": _mapping(sweep.get("failures_by_cfg")),
            "missing_dirs": list(sweep.get("missing_dirs") or []),
            "tasks_without_jobs": _mapping(sweep.get("tasks_without_jobs")),
        },
        "pytest_results": [
            {
                "path": result.get("path"),
                "passed": result.get("returncode") == 0,
                "returncode": result.get("returncode"),
            }
            for result in pytest_results
        ],
        "pytest_skipped": _sequence(status.get("pytest_skipped")),
        "unit_tests": _sequence(status.get("unit_tests")),
        "unit_tests_skipped": bool(status.get("unit_tests_skipped")),
        "image_check": {
            "job_id": image_check.get("job_id", ""),
            "state": image_check.get("state", "NOT_RUN"),
            "exit_code": image_check.get("exit_code", "N/A"),
            "summary_source": image_check.get("summary_source", "missing"),
            "summary_path": image_check.get("summary_path", ""),
            "stdout_path": image_check.get("stdout_path", ""),
            "stderr_path": image_check.get("stderr_path", ""),
            "severity_counts": severity_counts,
            "reviewable_count": reviewable_count(severity_counts),
        },
        "environment_diff": _mapping(status.get("environment_diff")),
        "environment_note": status.get("environment_note", ""),
        "environment_drift": _mapping(status.get("environment_drift")),
        "changes_since_baseline": list(status.get("changes_since_baseline") or []),
        "changes_since_baseline_note": status.get("changes_since_baseline_note", ""),
        "paths": {
            "results_dir": layout.root,
            "output": status.get("output_dir", ""),
            "image_review": status.get("image_review", ""),
            "status": layout.status,
            "env_descriptions": layout.env_descriptions,
            "worktrees": status.get("worktree_root", ""),
            "www_root_by_cfg": _mapping(status.get("www_root_by_cfg")),
        },
    }


def write_report(report: Dict[str, Any], output_dir: str) -> tuple[str, str]:
    """Write the JSON and Markdown reports, returning both paths."""
    json_path: str = write_json(os.path.join(output_dir, JSON_FILENAME), report)
    markdown_path: str = os.path.join(output_dir, MARKDOWN_FILENAME)

    with open(markdown_path, "w", encoding="utf-8") as stream:
        stream.write(render_markdown(report))

    for path in (json_path, markdown_path):
        try:
            os.chmod(path, REPORT_MODE)
        except OSError as error:
            logger.warning("Could not set mode on %s: %s", path, error)

    return json_path, markdown_path


def render_markdown(report: Dict[str, Any]) -> str:
    """Render the report as Markdown for the weekly testing log."""
    lines: List[str] = [
        f"# zppy cfg suite test -- {report.get('tag') or 'unknown'}",
        "",
        f"* Status: **{report.get('status') or 'unknown'}**",
        f"* Terminal stage: `{report.get('stage') or 'unknown'}`",
        f"* Machine: `{report.get('machine') or 'unknown'}`",
        _baseline_line(
            _mapping(report.get("baseline")),
            _mapping(report.get("baseline_by_cfg_task")),
        ),
        *filter(None, [_unified_line(_mapping(report.get("unified")))]),
        "",
    ]

    if report.get("error"):
        lines.extend(["> " + str(report["error"]), ""])

    lines.extend(_cancelled_jobs_section(report))
    lines.extend(_timing_section(report))

    lines.extend(_repos_section(report))
    lines.extend(_baseline_selection_section(report))
    lines.extend(_changes_since_baseline_section(report))
    lines.extend(_environment_section(report))
    lines.extend(_unit_test_section(report))
    lines.extend(_status_section(report))
    lines.extend(_pytest_section(report))
    lines.extend(_image_section(report))
    lines.extend(
        [
            "## Next steps",
            "",
            "Failures above are for human review. A cfg suite never promotes "
            "its own results; after review, promote this run explicitly with "
            "`python -m tests.cfg_suite.promote --machine "
            f"{report.get('machine') or '<machine>'} run {report.get('tag') or '<tag>'}` "
            "(add `--cfg`/`--task` for a partial update).",
            "",
        ]
    )
    return "\n".join(lines)


def _timing_section(report: Dict[str, Any]) -> List[str]:
    """Show how long each stage took, queue waits included, and the setup steps."""
    rows: List[str] = []
    setup: Dict[str, Any] = _mapping(report.get("setup_seconds"))
    for stage, value in sorted(
        _mapping(report.get("stage_times")).items(),
        key=lambda item: str(_mapping(item[1]).get("started_at") or ""),
    ):
        entry = _mapping(value)
        try:
            started = datetime.fromisoformat(str(entry["started_at"]))
            finished = datetime.fromisoformat(str(entry["finished_at"]))
        except (KeyError, ValueError):
            continue
        seconds: float = (finished - started).total_seconds()
        rows.append(f"| {stage} | {_duration(seconds)} |")
        if stage == "prepare":
            rows.extend(
                f"| &nbsp;&nbsp;{step} | {_duration(float(taken))} |"
                for step, taken in sorted(setup.items())
            )
    if not rows:
        return []
    return ["## Timing", "", "| Stage | Time |", "| --- | --- |", *rows, ""]


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f} s"
    minutes: int = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def _baseline_line(
    baseline: Dict[str, Any], selected: Dict[str, Any] | None = None
) -> str:
    """Say which promoted run this one was compared against, and its age.

    The baseline's production date, not its promotion date, is what matters:
    results normally sit under review before promotion.
    """
    tags = {
        str(_mapping(entry).get("tag") or "")
        for entry in (selected or {}).values()
        if _mapping(entry).get("tag")
    }
    if len(tags) > 1:
        return (
            f"* Baseline: mixed per cfg/task ({len(tags)} runs; see selections below)"
        )
    if tags:
        tag = next(iter(tags))
        produced_values = {
            str(_mapping(entry).get("generated") or "")[:10]
            for entry in (selected or {}).values()
            if str(_mapping(entry).get("tag") or "") == tag
        }
        produced = (
            next(iter(produced_values)) if len(produced_values) == 1 else "varies"
        )
        return f"* Baseline: `{tag}` (produced {produced})"
    if not baseline.get("tag"):
        return "* Baseline: _none promoted_"
    baseline_produced: str = str(baseline.get("generated") or "unknown")[:10]
    return f"* Baseline: `{baseline['tag']}` (produced {baseline_produced})"


def _baseline_selection_section(report: Dict[str, Any]) -> List[str]:
    """List the baseline run and package commits selected for each cfg/task."""
    selected: Dict[str, Any] = _mapping(report.get("baseline_by_cfg_task"))
    if not selected:
        return []
    lines: List[str] = [
        "## Baseline by cfg/task",
        "",
        "| Cfg | Task | Run | Produced | Repository commits |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key, value in sorted(selected.items()):
        cfg, separator, task = key.partition(":")
        if not separator:
            continue
        entry = _mapping(value)
        repos = _mapping(entry.get("repos"))
        if entry.get("state") == "not-compared":
            reason = str(entry.get("reason") or "new cfg")
            run = f"{reason}: no baseline (not compared)"
            produced = "—"
            commits = "—"
            lines.append(f"| `{cfg}` | `{task}` | {run} | {produced} | {commits} |")
            continue
        commits = (
            ", ".join(
                f"`{name}` {str(_mapping(repo).get('sha') or 'n/a')[:12]}"
                for name, repo in sorted(repos.items())
                if _mapping(repo).get("sha")
            )
            or "—"
        )
        lines.append(
            f"| `{cfg}` | `{task}` | `{entry.get('tag') or 'unknown'}` | "
            f"{str(entry.get('generated') or 'unknown')[:10]} | {commits} |"
        )
    lines.append("")
    return lines


def _changes_since_baseline_section(report: Dict[str, Any]) -> List[str]:
    """List first-parent commits or Unified package changes since each baseline."""
    changes: List[Dict[str, Any]] = _sequence(report.get("changes_since_baseline"))
    if not changes:
        return []

    lines: List[str] = ["## Changes since the baseline", ""]
    note = str(report.get("changes_since_baseline_note") or "")
    if note:
        lines.extend([note, ""])

    for entry in changes:
        baseline = _mapping(entry.get("baseline"))
        tested = _mapping(entry.get("tested"))
        repo = str(entry.get("repo") or "unknown")
        tasks = ", ".join(str(task) for task in entry.get("tasks", []))
        if entry.get("task"):
            tasks = str(entry["task"])
        lines.extend(
            [
                f"### `{repo}`" + (f" ({tasks})" if tasks else ""),
                "",
                f"* Baseline: `{baseline.get('tag') or 'unknown'}` "
                f"(produced {str(baseline.get('generated') or 'unknown')[:10]}); "
                f"commit `{str(baseline.get('commit') or 'date-based')[:12]}`",
                f"* Tested: `{tested.get('branch') or 'unknown'}` "
                f"@ `{str(tested.get('commit') or 'E3SM-Unified')[:12]}`",
                f"* Changes: {int(entry.get('count', 0) or 0)} "
                f"({entry.get('range_type') or 'unknown'})",
                "",
            ]
        )
        if entry.get("note"):
            lines.extend([str(entry["note"]), ""])
        if entry.get("warning"):
            lines.extend([f"Warning: {entry['warning']}", ""])
        if entry.get("error"):
            lines.extend([f"Could not list changes: {entry['error']}", ""])

        for change in _sequence(entry.get("commits")):
            subject = str(change.get("subject") or "")
            subject = (
                subject.replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")
            )
            url = str(change.get("url") or "")
            linked = f"[{subject}]({url})" if url else subject
            lines.append(
                f"* `{str(change.get('sha') or '')[:12]}` "
                f"({change.get('date') or 'date unknown'}): {linked}"
            )
        for change in _sequence(entry.get("changes")):
            lines.append(
                f"* `{change.get('name')}`: "
                f"`{change.get('baseline') or 'unknown'}` → "
                f"`{change.get('tested') or 'unknown'}`"
            )
        if (
            not entry.get("commits")
            and not entry.get("changes")
            and not entry.get("error")
        ):
            lines.append("_No changes since the baseline._")
        lines.append("")
    return lines


def _cancelled_jobs_section(report: Dict[str, Any]) -> List[str]:
    """Say which jobs were cancelled for an unsatisfiable dependency.

    The run carries on past a cancellation, so the sections below describe
    whatever did finish; this explains why some of it is missing.
    """
    cancelled: List[Dict[str, Any]] = _sequence(report.get("cancelled_jobs"))
    if not cancelled:
        return []
    lines: List[str] = ["## SLURM jobs cancelled (DependencyNeverSatisfied)", ""]
    for entry in cancelled:
        job_ids = [str(job_id) for job_id in entry.get("job_ids") or []]
        cfgs = [str(cfg) for cfg in entry.get("cfgs") or []]
        lines.append(
            f"* `{entry.get('stage') or 'unknown'}` stage: "
            f"{len(job_ids)} job(s) cancelled"
            + (
                f" ({', '.join(f'`{job_id}`' for job_id in job_ids)})"
                if job_ids
                else ""
            )
            + (
                f" while waiting on {', '.join(f'`{cfg}`' for cfg in cfgs)}"
                if cfgs
                else ""
            )
        )
    lines.extend(
        [
            "",
            "The checks below still ran against whatever output exists. A "
            "cancelled job usually means an upstream task failed; check that "
            "task's own `.o`/`.e` output.",
            "",
        ]
    )
    return lines


def _unified_line(unified: Dict[str, Any]) -> str:
    """Name the E3SM-Unified release the run's released packages came from."""
    if not unified.get("version"):
        return ""
    script: str = str(unified.get("resolved_load_script") or "")
    suffix: str = f" (`{os.path.basename(script)}`)" if script else ""
    return f"* E3SM-Unified: {unified['version']}{suffix}"


def _repos_section(report: Dict[str, Any]) -> List[str]:
    """Render what each repository was tested at."""
    repos: Dict[str, Any] = _mapping(report.get("repos"))
    lines: List[str] = ["## What was tested", ""]
    if not repos:
        return lines + ["_No repository information was recorded._", ""]

    lines.extend(
        [
            "| Repository | Branch | Commit | Environment |",
            "| --- | --- | --- | --- |",
        ]
    )
    unified: Dict[str, Any] = _mapping(report.get("unified"))
    packages: Dict[str, Any] = _mapping(unified.get("packages"))
    for name in sorted(repos):
        entry: Dict[str, Any] = _mapping(repos[name])
        if entry.get("environment_type") == "unified":
            package: str = str(REPO_CONDA_PACKAGES.get(name, name))
            version: str = str(packages.get(package, "")) or "unknown"
            if name == "zppy":
                runtime: Dict[str, Any] = _mapping(report.get("zppy_runtime"))
                version = str(
                    packages.get(package) or runtime.get("version") or version
                )
                commit: str = str(entry.get("sha", ""))[:12] or "n/a"
                lines.append(
                    f"| `{name}` | `{entry.get('branch', 'n/a')}` | `{commit}` | "
                    f"E3SM-Unified {unified.get('version') or '?'} "
                    f"(`{package}` {version}; `{runtime.get('path') or 'path unknown'}`) |"
                )
                continue
            lines.append(
                f"| `{name}` | — | — | E3SM-Unified {unified.get('version') or '?'}"
                f" (`{package}` {version}) |"
            )
            continue
        sha: str = str(entry.get("sha", "")) or "n/a"
        lines.append(
            f"| `{name}` | `{entry.get('branch', 'n/a')}` | `{sha[:12]}` | "
            f"`{entry.get('environment') or entry.get('environment_type', 'n/a')}` |"
        )
    lines.append("")
    return lines


def _environment_heading(diff: Dict[str, Any], drift: Dict[str, Any], note: str) -> str:
    """Summarize environment drift and baseline differences."""
    drift_count: int = int(drift.get("change_count", 0) or 0)
    diff_count: int = int(diff.get("change_count", 0) or 0)
    unavailable_count: int = len(list(diff.get("unavailable") or []))
    if "meant to reproduce" in note and "does not." in note:
        return (
            f"Environment: WARNING reproduction failed, {diff_count} package"
            f"{'s' if diff_count != 1 else ''} "
            f"{'differs' if diff_count == 1 else 'differ'}"
        )
    if diff_count:
        return (
            f"Environment: WARNING {diff_count} dependenc"
            f"{'y' if diff_count == 1 else 'ies'} differ"
            f"{'s' if diff_count == 1 else ''} from baseline"
        )
    if drift_count:
        return (
            f"Environment: WARNING {drift_count} package"
            f"{'s' if drift_count != 1 else ''} changed during this run"
        )
    if unavailable_count:
        return f"Environment: WARNING {unavailable_count} environments not compared"
    if drift:
        return "Environment: no package changed during this run"
    if diff.get("compared"):
        return "Environment: no dependency changed"
    return "Environment: not compared"


def _environment_change_lines(drift: Dict[str, Any]) -> List[str]:
    """Render environment package changes observed during the run."""
    changed: List[str] = list(drift.get("changed_environments") or [])
    if not changed:
        return []
    environments = _mapping(drift.get("environments"))
    lines = ["Environment changed during run:", ""]
    for environment in changed:
        lines.append(f"* `{html.escape(str(environment))}`:")
        for change in _sequence(environments.get(environment)):
            lines.append(
                f"  * `{html.escape(str(change.get('name', '')))}`: "
                f"`{html.escape(str(change.get('prepared') or '—'))}` → "
                f"`{html.escape(str(change.get('final') or '—'))}`"
            )
    return lines + [""]


def _environment_pin_lines(
    pins: List[Any], applied_pins: Dict[str, Any], load_script: str
) -> List[str]:
    """Render environment setup notes and requested/applied dependency pins."""
    lines: List[str] = []
    if load_script:
        lines.extend([f"E3SM-Unified load script: `{html.escape(load_script)}`", ""])
    if pins:
        lines.extend(["Requested dependency pins:", ""])
        lines.extend(f"* `{spec}`" for spec in pins)
        lines.append("")
    if applied_pins:
        lines.extend(["Applied dependency pins:", ""])
        for repo, specs in sorted(applied_pins.items()):
            values: List[Any] = specs if isinstance(specs, list) else [specs]
            lines.append(
                f"* `{html.escape(str(repo))}`: "
                + ", ".join(f"`{spec}`" for spec in values)
            )
        lines.append("")
    return lines


def _environment_comparison_lines(diff: Dict[str, Any]) -> List[str]:
    """Render unavailable comparisons and changed package versions."""
    unavailable: List[Any] = list(diff.get("unavailable") or [])
    repos: List[Dict[str, Any]] = _sequence(diff.get("repos"))
    lines: List[str] = []
    if unavailable:
        details_by_repo: Dict[str, str] = {
            str(entry.get("repo", "")): str(entry.get("detail") or "")
            for entry in repos
            if not entry.get("available")
        }
        lines.extend(["Not compared for:", ""])
        for repo in sorted(unavailable):
            detail = details_by_repo.get(str(repo), "")
            lines.append(
                f"* `{html.escape(str(repo))}`"
                + (f": {html.escape(detail)}" if detail else "")
            )
        lines.append("")

    changed = [entry for entry in repos if entry.get("change_count")]
    if not changed:
        if diff.get("compared"):
            lines.extend(
                [
                    (
                        "No dependency changed in those compared."
                        if unavailable
                        else "No dependency changed."
                    ),
                    "",
                ]
            )
        return lines

    lines.extend(
        ["| Repository | Package | Baseline | This run |", "| --- | --- | --- | --- |"]
    )
    for entry in changed:
        repo = str(entry.get("repo", ""))
        for change in _sequence(entry.get("changes")):
            marker = " *" if change.get("notable") else ""
            lines.append(
                f"| `{html.escape(repo)}` | "
                f"`{html.escape(str(change.get('name', '')))}`{marker} | "
                f"`{html.escape(str(change.get('baseline') or '—'))}` | "
                f"`{html.escape(str(change.get('candidate') or '—'))}` |"
            )
    lines.extend(["", "\\* Packages that most often move results.", ""])
    return lines


def _environment_section(report: Dict[str, Any]) -> List[str]:
    """Render how this run's dependencies differed from the baseline's.

    Placed before the results, because it decides how to read them: an image
    that changed because a dependency moved is a different finding from one
    that changed because zppy did.
    """
    diff: Dict[str, Any] = _mapping(report.get("environment_diff"))
    drift: Dict[str, Any] = _mapping(report.get("environment_drift"))
    note: str = str(report.get("environment_note") or "")
    pins: List[Any] = list(report.get("pins") or [])
    applied_pins: Dict[str, Any] = _mapping(report.get("applied_pins"))
    load_script: str = str(report.get("unified_load_script") or "")
    if not any((diff, drift, note, pins, applied_pins, load_script)):
        return []

    lines: List[str] = [
        "## Environment",
        "",
        "<details>",
        f"<summary>{html.escape(_environment_heading(diff, drift, note))}</summary>",
        "",
    ]
    if note:
        lines.extend([note, ""])
    lines.extend(_environment_change_lines(drift))
    lines.extend(_environment_pin_lines(pins, applied_pins, load_script))
    lines.extend(_environment_comparison_lines(diff))
    lines.extend(["</details>", ""])
    return lines


def _status_section(report: Dict[str, Any]) -> List[str]:
    """Render the job status-file sweep."""
    sweep: Dict[str, Any] = _mapping(report.get("status_sweep"))
    lines: List[str] = ["## Job status files", ""]
    if not sweep.get("ran", True):
        return lines + ["_The status sweep did not run._", ""]
    if sweep.get("passed"):
        lines.extend(["All status files reported OK.", ""])
        return lines

    failures: Dict[str, Any] = _mapping(sweep.get("failures_by_cfg"))
    missing: List[Any] = list(sweep.get("missing_dirs") or [])
    idle: Dict[str, Any] = _mapping(sweep.get("tasks_without_jobs"))
    lines.append(f"{sweep.get('failure_count', 0)} non-OK entries.")
    lines.append("")
    if idle:
        lines.append(
            "Selected tasks that ran no jobs (zppy skips a task whose dependency "
            "left no status file, so look at what they depend on):"
        )
        lines.append("")
        for cfg in sorted(idle):
            names = ", ".join(f"`{task}`" for task in sorted(idle[cfg] or []))
            lines.append(f"* `{cfg}`: {names}")
        lines.append("")
    for cfg in sorted(failures):
        entries: List[Any] = list(failures[cfg] or [])
        lines.extend([f"`{cfg}`:", "", "```"])
        lines.extend(str(entry) for entry in entries)
        lines.extend(["```", ""])
    if missing:
        lines.extend(
            [
                "Status directories not found for: "
                + ", ".join(f"`{cfg}`" for cfg in sorted(missing)),
                "",
            ]
        )
    output: str = str(_mapping(report.get("paths")).get("output") or "")
    if output:
        lines.extend(
            [
                f"Job scripts and logs are under `{output}`. That is scratch "
                "space, so look before it is purged.",
                "",
            ]
        )
    return lines


def _unit_test_section(report: Dict[str, Any]) -> List[str]:
    """Render the unit tests that gated the run."""
    results: List[Dict[str, Any]] = _sequence(report.get("unit_tests"))
    if report.get("unit_tests_skipped"):
        return ["## Unit tests", "", "_Skipped at the caller's request._", ""]
    if not results:
        return []
    lines: List[str] = [
        "## Unit tests",
        "",
        "| Repository | Tests | Result |",
        "| --- | --- | --- |",
    ]
    for result in results:
        targets = [str(target) for target in result.get("targets") or []]
        outcome: str = "pass" if result.get("passed") else "**FAIL**"
        lines.append(
            f"| `{result.get('repo')}` | "
            + ", ".join(f"`{target}`" for target in targets)
            + f" | {outcome} |"
        )
    lines.append("")
    return lines


def _read_summary(path: str) -> str:
    """Read the image summary, or return nothing if it cannot be read."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as stream:
            return stream.read()
    except OSError as error:
        logger.warning("Could not read the image summary %s: %s", path, error)
        return ""


def _image_summary_lines(report: Dict[str, Any], summary_path: str) -> List[str]:
    """Embed the image summary, then only its rows needing attention by task."""
    text: str = _read_summary(summary_path)
    if not text:
        return []
    # Drop the summary's own H1 so it does not sit beside the report's title.
    body: List[str] = [
        line
        for index, line in enumerate(text.splitlines())
        if not (index == 0 and line.startswith("# "))
    ]
    tasks: List[str] = [str(task) for task in report.get("tasks") or []]
    return [
        "### Complete summary table",
        "",
        *body,
        "",
        "### Only checks needing attention, by task",
        "",
        render_failing_image_summary_text(text, tasks).rstrip("\n"),
        "",
    ]


def _pytest_section(report: Dict[str, Any]) -> List[str]:
    """Render the integration test outcomes."""
    results: List[Dict[str, Any]] = _sequence(report.get("pytest_results"))
    skipped: List[Dict[str, Any]] = _sequence(report.get("pytest_skipped"))
    lines: List[str] = ["## Integration tests", ""]
    if not results and not skipped:
        return lines + ["_The integration tests did not run._", ""]

    lines.extend(["| Test | Result |", "| --- | --- |"])
    for result in results:
        outcome: str = "pass" if result.get("passed") else "**FAIL**"
        lines.append(f"| `{result.get('path')}` | {outcome} |")
    for entry in skipped:
        lines.append(
            f"| `{entry.get('path')}` | skipped ({entry.get('reason') or 'not applicable'}) |"
        )
    lines.append("")
    return lines


def _image_section(report: Dict[str, Any]) -> List[str]:
    """Render the image checker outcome and its severity breakdown."""
    image: Dict[str, Any] = _mapping(report.get("image_check"))
    if image.get("state") == "NOT_APPLICABLE":
        return [
            "## Image checker",
            "",
            "Image check not applicable: no plotting tasks selected.",
            "",
        ]
    lines: List[str] = [
        "## Image checker",
        "",
        f"* SLURM job: `{image.get('job_id') or 'not submitted'}`",
        f"* Terminal state: `{image.get('state', 'unknown')}`",
        f"* Exit code: `{image.get('exit_code', 'unknown')}`",
        f"* Summary source: `{image.get('summary_source', 'unknown')}`",
    ]
    if image.get("stdout_path"):
        lines.append(f"* Full output: `{image['stdout_path']}`")
    if image.get("stderr_path"):
        lines.append(f"* Errors: `{image['stderr_path']}`")
    lines.append("")

    counts: Dict[str, Any] = _mapping(image.get("severity_counts"))
    if not counts:
        return lines + ["_No image scores were recorded._", ""]

    lines.extend(["| Severity | Images | Reviewable |", "| --- | --- | --- |"])
    for severity, count in counts.items():
        reviewable: str = "yes" if severity in REVIEWABLE_SEVERITIES else "no"
        lines.append(f"| {severity} | {count} | {reviewable} |")
    lines.extend(
        [
            "",
            f"{image.get('reviewable_count', 0)} images need review.",
            "",
        ]
    )
    if image.get("summary_path"):
        lines.extend([f"Full summary: `{image['summary_path']}`", ""])
    review: str = str(_mapping(report.get("paths")).get("image_review") or "")
    if review:
        lines.extend(
            [
                f"Review page, with a table across every package: `{review}`",
                "",
            ]
        )
    lines.extend(_image_summary_lines(report, str(image.get("summary_path") or "")))
    return lines


def _report_status(
    stage: str,
    sweep: Dict[str, Any],
    pytest_results: Sequence[Dict[str, Any]],
    image_check: Dict[str, Any],
    cancelled_jobs: Sequence[Dict[str, Any]] = (),
) -> str:
    """Map a run's stage and findings onto one overall status."""
    if stage not in (_PASSED, "validate", "report", "validation_failed"):
        return "incomplete"

    if cancelled_jobs or (sweep and not sweep.get("passed", False)):
        return "jobs_failed"
    if pytest_results and not all(
        result.get("returncode") == 0 for result in pytest_results
    ):
        return "tests_failed"

    state: str = str(image_check.get("state", "NOT_RUN"))
    if state == "NOT_APPLICABLE":
        return _finished_status(stage)
    if state == "NOT_RUN":
        return "incomplete"
    if not job_passed(state, str(image_check.get("exit_code", "N/A"))):
        return "images_failed"

    return _finished_status(stage)


def _finished_status(stage: str) -> str:
    """Return ``passed`` unless the run itself said validation failed.

    Validation can fail after the data above looks clean: writing the image
    lists, capturing the settings baselines or collecting artifacts raises after
    the image check passed, or a resumed validate dies before rewriting these
    fields. Promotion reads this status, so a failure stage must never read as
    passed.
    """
    return "validation_failed" if stage == "validation_failed" else _PASSED


def _mapping(value: Any) -> Dict[str, Any]:
    """Return a dict, whatever the input was."""
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> List[Dict[str, Any]]:
    """Return a list of dicts, whatever the input was."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def main(argv: Sequence[str] | None = None) -> int:
    """Render a report from an existing status file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status", required=True, help="Path to status.json.")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)

    status: Dict[str, Any] = read_json_object(args.status)
    if not status:
        logger.error("Could not read a status object from %s", args.status)

    layout = RunLayout(str(status.get("run_dir") or args.output_dir))
    report = render_report(status, layout)
    write_report(report, args.output_dir)
    return 0 if report["status"] == _PASSED else 1


if __name__ == "__main__":
    raise SystemExit(main())
