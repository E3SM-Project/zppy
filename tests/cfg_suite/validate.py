"""Validation stage of the cfg suite test.

Three checks, in order: every submitted job reported OK, the integration tests
pass, and the image checker -- submitted as its own batch job, since it needs a
compute node -- finds no reviewable differences.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shutil
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from tests.cfg_suite.commands import run_command_status
from tests.cfg_suite.envdiff import EnvironmentDiff
from tests.cfg_suite.environments import Environment
from tests.cfg_suite.layout import SETTINGS_BASELINE_NAMES, RunLayout
from tests.cfg_suite.params import (
    INTEGRATION_TEST_FILES,
    MachineProfile,
    case_name_for_cfg,
    package_for_task,
    repo_for_task,
)
from tests.cfg_suite.slurm import (
    JobOutcome,
    build_batch_script,
    job_passed,
    submit,
    wait_for_job,
)
from tests.cfg_suite.viewer import (
    REVIEW_SUMMARY_FILENAME,
    SummaryRow,
    count_severities,
    load_new_images,
    load_scores,
    write_summary,
    write_viewer,
)
from tests.integration.image_severity import (
    NEW_IMAGES_FILENAME,
    REVIEWABLE_SEVERITIES,
    SEVERITY_ORDER,
)
from tests.integration.weekly_cfgs import (
    PLOTTING_TASKS,
    TASK_NAMES,
    checker_name,
    task_for_status_file,
    task_sections_for_cfg,
)

logger: logging.Logger = logging.getLogger(__name__)

SUMMARY_FILENAME: str = "test_images_summary.md"
EARLY_SUMMARY_FILENAME: str = "early_test_images_summary.md"

# The single image-checker job is polled more often than the queue as a whole:
# it runs for minutes, not hours, and a long interval would dominate its wait.
IMAGE_CHECK_POLL_SECONDS: int = 120

# Artifacts zppy writes inside its own repo. A run works from a throwaway
# worktree, so these must be collected before the worktree is removed.
IN_REPO_ARTIFACTS: tuple[str, ...] = (
    SUMMARY_FILENAME,
    EARLY_SUMMARY_FILENAME,
    "images_logs",
    "tests/integration/generated",
)


@dataclass
class StatusSweep:
    """Result of grepping every cfg's job status files for non-OK entries."""

    # cfg name -> the non-OK status lines found for it.
    failures_by_cfg: Dict[str, List[str]] = field(default_factory=dict)
    # cfgs whose status directory did not exist at all.
    missing_dirs: List[str] = field(default_factory=list)
    job_counts_by_cfg_task: Dict[str, Dict[str, int]] = field(default_factory=dict)
    failed_jobs_by_cfg_task: Dict[str, Dict[str, int]] = field(default_factory=dict)
    # cfg name -> selected tasks that left no status file at all. zppy skips a
    # task whose dependency left none, so these ran no jobs, and there is
    # nothing non-OK to find in a status file that was never written.
    tasks_without_jobs: Dict[str, List[str]] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return (
            not self.failures_by_cfg
            and not self.missing_dirs
            and not self.tasks_without_jobs
        )

    @property
    def failure_count(self) -> int:
        return sum(len(lines) for lines in self.failures_by_cfg.values())


@dataclass
class PytestResult:
    """Outcome of one pytest file."""

    path: str
    returncode: int
    output: str

    @property
    def passed(self) -> bool:
        return self.returncode == 0


@dataclass
class ImageCheckResult:
    """Outcome of the image-checker batch job."""

    job_id: str = ""
    state: str = "NOT_RUN"
    exit_code: str = "N/A"
    # "final", "early", or "missing" -- which summary file was recovered.
    summary_source: str = "missing"
    summary_path: str = ""
    stdout_path: str = ""
    stderr_path: str = ""
    severity_counts: "OrderedDict[str, int]" = field(default_factory=OrderedDict)

    @property
    def passed(self) -> bool:
        return job_passed(self.state, self.exit_code)

    @property
    def reviewable_count(self) -> int:
        return reviewable_count(self.severity_counts)


def reviewable_count(severity_counts: Dict[str, int]) -> int:
    """Count the images a human must look at.

    ``IDENTICAL`` and ``NEGLIGIBLE`` differences do not fail a run.
    """
    return sum(
        int(count)
        for severity, count in severity_counts.items()
        if severity in REVIEWABLE_SEVERITIES
    )


def sweep_status_files(
    layout: RunLayout,
    cfgs: Sequence[str],
    tasks_by_cfg: Optional[Dict[str, Set[str]]] = None,
) -> StatusSweep:
    """Check every cfg's status files for entries that are not OK.

    This is the Python form of the documented ``grep -v "OK" *status`` sweep.
    """
    sweep = StatusSweep()
    for cfg in cfgs:
        selected_tasks: Optional[Set[str]] = (
            tasks_by_cfg.get(cfg, set()) if tasks_by_cfg is not None else None
        )
        if selected_tasks is not None:
            sweep.job_counts_by_cfg_task[cfg] = {task: 0 for task in selected_tasks}
            sweep.failed_jobs_by_cfg_task[cfg] = {task: 0 for task in selected_tasks}
        status_dir: str = layout.status_dir(cfg)
        if not os.path.isdir(status_dir):
            if selected_tasks is not None and not selected_tasks:
                logger.info("%s: no selected task sections; skipping status sweep", cfg)
                continue
            logger.warning("Status directory not found for %s: %s", cfg, status_dir)
            sweep.missing_dirs.append(cfg)
            continue

        failures: List[str] = []
        for status_file in sorted(glob.glob(os.path.join(status_dir, "*status"))):
            task = task_for_status_file(status_file)
            if selected_tasks is not None and task not in selected_tasks:
                continue
            if task is not None and selected_tasks is not None:
                sweep.job_counts_by_cfg_task[cfg][task] += 1
            try:
                with open(status_file, encoding="utf-8") as stream:
                    lines = stream.readlines()
                    failed = False
                    for line in lines:
                        stripped: str = line.strip()
                        if stripped and stripped != "OK":
                            failed = True
                            failures.append(
                                f"{os.path.basename(status_file)}: {stripped}"
                            )
            except OSError as error:
                failed = True
                failures.append(
                    f"{os.path.basename(status_file)}: unreadable ({error})"
                )
            if failed and task is not None and selected_tasks is not None:
                sweep.failed_jobs_by_cfg_task[cfg][task] += 1

        if selected_tasks is not None:
            idle: List[str] = sorted(
                task
                for task, count in sweep.job_counts_by_cfg_task[cfg].items()
                if count == 0
            )
            if idle:
                logger.error("%s: selected tasks with no status files: %s", cfg, idle)
                sweep.tasks_without_jobs[cfg] = idle

        if failures:
            logger.error("%s: %s non-OK status entries", cfg, len(failures))
            sweep.failures_by_cfg[cfg] = failures
        elif cfg not in sweep.tasks_without_jobs:
            logger.info("%s: all status files OK", cfg)

    return sweep


def task_statuses_by_cfg(
    sweep: StatusSweep, tasks_by_cfg: Dict[str, Set[str]]
) -> Dict[str, Dict[str, str]]:
    """Return selected task outcomes for the run-level package table."""
    statuses: Dict[str, Dict[str, str]] = {}
    for cfg, tasks in tasks_by_cfg.items():
        statuses[cfg] = {}
        for task in tasks & set(TASK_NAMES):
            total: int = sweep.job_counts_by_cfg_task.get(cfg, {}).get(task, 0)
            failed: int = sweep.failed_jobs_by_cfg_task.get(cfg, {}).get(task, 0)
            if cfg in sweep.missing_dirs or not total:
                statuses[cfg][task] = "not run"
            elif failed:
                statuses[cfg][task] = f"{failed} failed jobs"
            else:
                statuses[cfg][task] = "OK"
    return statuses


def run_pytest_files(
    workdir: str,
    environment: Environment,
    test_files: Sequence[str] = INTEGRATION_TEST_FILES,
) -> List[PytestResult]:
    """Run each pytest file, recording its outcome rather than aborting.

    The files run in the zppy environment under test: they shell out to
    ``zppy -c`` themselves, which must be the revision being tested.
    """
    results: List[PytestResult] = []
    for test_file in test_files:
        logger.info("Running %s", test_file)
        returncode, output = run_command_status(
            environment.run_args(["python", "-m", "pytest", test_file]), cwd=workdir
        )
        if returncode != 0:
            logger.error("%s failed (exit %s)", test_file, returncode)
        results.append(
            PytestResult(path=test_file, returncode=returncode, output=output)
        )
    return results


def summarize_severities(results_dir: str) -> "OrderedDict[str, int]":
    """Count image comparisons by severity across the newest ``image_scores.json``.

    Severities are reported in ``SEVERITY_ORDER`` so two runs' reports line up,
    and every severity appears even at zero. A rerun writes ``_tryN`` beside the
    first attempt, so only each task's newest attempt is counted, as the viewer
    and the summary do; counting every attempt would double a re-entered
    validate's totals.
    """
    counts: "OrderedDict[str, int]" = OrderedDict(
        (severity, 0) for severity in SEVERITY_ORDER
    )
    pattern: str = os.path.join(results_dir, "**", "image_scores.json")
    newest: Dict[Tuple[str, str, str], Tuple[float, str]] = {}
    for scores_file in glob.glob(pattern, recursive=True):
        task_dir: str = os.path.dirname(scores_file)
        attempt_dir: str = os.path.dirname(task_dir)
        key = (
            os.path.dirname(attempt_dir),
            re.sub(r"_try\d+$", "", os.path.basename(attempt_dir)),
            os.path.basename(task_dir),
        )
        try:
            modified: float = os.path.getmtime(scores_file)
        except OSError:
            continue
        if key not in newest or modified >= newest[key][0]:
            newest[key] = (modified, scores_file)
    for _, scores_file in sorted(newest.values(), key=lambda item: item[1]):
        try:
            with open(scores_file, encoding="utf-8") as stream:
                entries = json.load(stream)
        except (OSError, json.JSONDecodeError) as error:
            logger.warning("Could not read %s: %s", scores_file, error)
            continue
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            severity = entry.get("severity")
            if isinstance(severity, str) and severity in counts:
                counts[severity] += 1

    return counts


def run_image_checker(
    workdir: str,
    results_dir: str,
    tag: str,
    machine: MachineProfile,
    env_name: str,
    conda_profile: str,
    *,
    account: str = "",
    check_interval: int = IMAGE_CHECK_POLL_SECONDS,
    max_wait: int = 7200,
    environment: Environment | None = None,
) -> ImageCheckResult:
    """Submit the image checker as a batch job and wait for it."""
    result = submit_image_checker(
        workdir,
        results_dir,
        tag,
        machine,
        env_name,
        conda_profile,
        account=account,
        environment=environment,
    )
    if not result.job_id:
        return result
    outcome: JobOutcome = wait_for_job(
        result.job_id, check_interval=check_interval, max_wait=max_wait
    )
    return collect_image_checker(result, outcome, workdir, results_dir, tag)


def submit_image_checker(
    workdir: str,
    results_dir: str,
    tag: str,
    machine: MachineProfile,
    env_name: str,
    conda_profile: str,
    *,
    account: str = "",
    environment: Environment | None = None,
) -> ImageCheckResult:
    """Submit the image checker as a batch job, without waiting for it.

    The image checker needs a compute node for multiprocessing, which is why it
    was historically the one step left to run by hand. The result has no job ID
    if the submission failed.
    """
    os.makedirs(results_dir, exist_ok=True)
    script_path: str = os.path.join(results_dir, f"image_checker_{tag}.sbatch")
    output_prefix: str = os.path.join(results_dir, f"image_checker_{tag}")

    # A stale summary from an earlier attempt would be silently reported as this
    # run's result.
    for name in (SUMMARY_FILENAME, EARLY_SUMMARY_FILENAME):
        stale: str = os.path.join(workdir, name)
        if os.path.exists(stale):
            os.remove(stale)

    script: str = build_batch_script(
        job_name=f"zppy_image_checker_{tag}",
        output_prefix=output_prefix,
        directives=machine.sbatch_directives
        + ((f"#SBATCH --account={account}",) if account else ()),
        conda_profile=conda_profile,
        env_name=env_name,
        workdir=workdir,
        body="python -m pytest tests/integration/test_images.py",
        environment=environment,
    )
    with open(script_path, "w", encoding="utf-8") as stream:
        stream.write(script)

    result = ImageCheckResult()
    try:
        result.job_id = submit(script_path)
    except Exception as error:  # noqa: BLE001 - recorded, not raised
        logger.error("Could not submit the image checker: %s", error)
        result.state = "SUBMISSION_FAILED"
        return result

    result.stdout_path = f"{output_prefix}.o{result.job_id}"
    result.stderr_path = f"{output_prefix}.e{result.job_id}"
    result.state = "SUBMITTED"
    return result


def collect_image_checker(
    result: ImageCheckResult,
    outcome: JobOutcome,
    workdir: str,
    results_dir: str,
    tag: str,
) -> ImageCheckResult:
    """Record a finished image checker's outcome, summary and severities."""
    result.state = outcome.state
    result.exit_code = outcome.exit_code

    result.summary_source, result.summary_path = _collect_summary(
        workdir, results_dir, tag
    )
    result.severity_counts = summarize_severities(results_dir)
    return result


def _collect_summary(workdir: str, results_dir: str, tag: str) -> tuple[str, str]:
    """Recover the image summary, preferring a complete one over an early one."""
    destination: str = os.path.join(results_dir, f"test_images_summary_{tag}.md")
    for name, source_label in (
        (SUMMARY_FILENAME, "final"),
        (EARLY_SUMMARY_FILENAME, "early"),
    ):
        candidate: str = os.path.join(workdir, name)
        if os.path.isfile(candidate):
            shutil.copy(candidate, destination)
            if source_label == "early":
                logger.warning("Only an early image summary was produced")
            return source_label, destination

    logger.warning("No image summary was produced in %s", workdir)
    return "missing", ""


def collect_artifacts(workdir: str, results_dir: str) -> List[str]:
    """Copy the artifacts zppy leaves inside its repo into the results dir.

    The run works from a throwaway worktree, so anything left behind in the
    repo is lost when that worktree is removed.
    """
    collected: List[str] = []
    artifacts_dir: str = os.path.join(results_dir, "artifacts")
    os.makedirs(artifacts_dir, exist_ok=True)

    for relative in IN_REPO_ARTIFACTS:
        source: str = os.path.join(workdir, relative)
        if not os.path.exists(source):
            continue
        destination: str = os.path.join(artifacts_dir, os.path.basename(relative))
        try:
            if os.path.isdir(source):
                shutil.copytree(source, destination, dirs_exist_ok=True)
            else:
                shutil.copy(source, destination)
        except OSError as error:
            logger.warning("Could not collect %s: %s", source, error)
            continue
        collected.append(destination)

    return collected


# Baseline material ###########################################################
# A run is promotable only if it describes itself: the images it produced, and
# the small settings baselines the cheaper tests compare against. Both are
# captured from the run rather than copied at promotion time, so a baseline's
# image list can never disagree with its images.

# Diff directories live inside the www tree but are this run's review output,
# not part of the baseline it offers.
_DIFF_DIR_MARKER: str = "image_check_failures"


@dataclass(frozen=True)
class _SettingsSource:
    """How one small baseline is produced, mirroring the test that checks it."""

    # tests/integration/<cfg>.cfg, a dry run: it writes scripts and settings
    # into ``<cfg>_output/post/scripts`` relative to the repo, and submits
    # nothing.
    cfg: str
    # Removed before comparing, exactly as the matching test removes them.
    prune: Tuple[str, ...] = ()


# Each test regenerates its output, prunes it, diffs it against the baseline,
# and then deletes it when it passes. So the baselines are regenerated here
# rather than collected from whatever the tests left behind.
_SETTINGS_SOURCES: Dict[str, _SettingsSource] = {
    "expected_bash_files": _SettingsSource("test_bash_generation"),
    "test_defaults_expected_files": _SettingsSource(
        "test_defaults", prune=("*.bash", "global_time_series_0001-0020_dir")
    ),
    **{
        f"test_campaign_{campaign}_expected_files": _SettingsSource(
            f"test_campaign_{campaign}", prune=("*.bash",)
        )
        for campaign in (
            "cryosphere",
            "cryosphere_override",
            "high_res_v1",
            "none",
            "water_cycle",
            "water_cycle_override",
        )
    },
}


def write_image_lists(layout: RunLayout, cfgs: Sequence[str]) -> Dict[str, int]:
    """List the images each cfg produced, for a future run to compare against.

    Returns the image count per cfg. A cfg that produced nothing is recorded as
    zero rather than skipped, so promoting an empty run is visible.
    """
    os.makedirs(layout.image_lists, exist_ok=True)
    counts: Dict[str, int] = {}

    for cfg in cfgs:
        case: str = case_name_for_cfg(cfg)
        case_dir: str = layout.www_case_dir(cfg, case)
        images: List[str] = []
        for directory, subdirectories, filenames in os.walk(case_dir):
            # Do not offer this run's own diff output as expected images.
            subdirectories[:] = [
                name for name in subdirectories if _DIFF_DIR_MARKER not in name
            ]
            for filename in sorted(filenames):
                if filename.endswith(".png"):
                    relative = os.path.relpath(
                        os.path.join(directory, filename), case_dir
                    )
                    images.append(f"./{relative}")

        images.sort()
        with open(layout.image_list(cfg), "w", encoding="utf-8") as stream:
            stream.write("\n".join(images))
            if images:
                stream.write("\n")
        counts[cfg] = len(images)
        if not images:
            logger.warning("%s produced no images under %s", cfg, case_dir)
        else:
            logger.info("%s: listed %s images", cfg, len(images))

    return counts


def capture_settings_baselines(
    workdir: str,
    layout: RunLayout,
    cfgs: Sequence[str],
    environment: Environment,
) -> List[str]:
    """Regenerate the small settings and bash baselines into the run.

    Each comes from a dry-run cfg that writes scripts and settings files in
    seconds, without submitting anything. It is produced with the zppy under
    test and pruned exactly as its test prunes it, so a later run compares
    like with like.
    """
    os.makedirs(layout.settings, exist_ok=True)
    captured: List[str] = []

    for name, source_spec in _SETTINGS_SOURCES.items():
        output_dir: str = os.path.join(workdir, f"{source_spec.cfg}_output")
        scripts_dir: str = os.path.join(output_dir, "post", "scripts")
        shutil.rmtree(output_dir, ignore_errors=True)
        returncode, output = run_command_status(
            environment.run_args(
                ["zppy", "-c", f"tests/integration/{source_spec.cfg}.cfg"]
            ),
            cwd=workdir,
        )
        if returncode != 0 or not os.path.isdir(scripts_dir):
            logger.warning(
                "Could not generate the %s baseline from %s.cfg:\n%s",
                name,
                source_spec.cfg,
                output[-1000:],
            )
            shutil.rmtree(output_dir, ignore_errors=True)
            continue

        # Provenance files carry a timestamp, so they would differ on every run.
        for pattern in ("provenance*", *source_spec.prune):
            for stale in glob.glob(os.path.join(scripts_dir, pattern)):
                if os.path.isdir(stale):
                    shutil.rmtree(stale)
                else:
                    os.remove(stale)

        destination: str = layout.settings_baseline(name)
        shutil.rmtree(destination, ignore_errors=True)
        try:
            shutil.copytree(scripts_dir, destination)
        except OSError as error:
            logger.warning("Could not capture %s: %s", name, error)
        else:
            captured.append(destination)
        finally:
            shutil.rmtree(output_dir, ignore_errors=True)

    bundle_source: str = layout.status_dir("weekly_bundles")
    if "weekly_bundles" in cfgs and os.path.isdir(bundle_source):
        bundle_destination: str = os.path.join(
            layout.settings_baseline("expected_bundles"), "bundle_files"
        )
        os.makedirs(bundle_destination, exist_ok=True)
        for bundle in sorted(glob.glob(os.path.join(bundle_source, "bundle*.bash"))):
            shutil.copy(bundle, bundle_destination)
        captured.append(bundle_destination)

    missing = [
        name
        for name in SETTINGS_BASELINE_NAMES
        if not os.path.exists(layout.settings_baseline(name))
    ]
    if missing:
        logger.warning(
            "This run is missing %s settings baselines and cannot be promoted "
            "as a complete one: %s",
            len(missing),
            ", ".join(missing),
        )

    return captured


def write_viewers(
    layout: RunLayout,
    cfgs: Sequence[str],
    tasks: Optional[Sequence[str]] = None,
    environment_diffs: Optional[List[EnvironmentDiff]] = None,
    environment_note: str = "",
    repos: Optional[Dict[str, object]] = None,
    baseline: str = "",
    task_status_by_cfg: Optional[Dict[str, Dict[str, str]]] = None,
    baselines_by_cfg_task: Optional[Dict[str, Dict[str, object]]] = None,
    changes_since_baseline: Optional[List[Dict[str, object]]] = None,
    changes_note: str = "",
) -> List[str]:
    """Write a review page for every checked task, and a summary above them.

    The summary (``<run>/index.html``) has one table across every package and
    one row per cfg and task, each linking to its review page. A task the image
    checker was expected to cover but recorded nothing for still gets a row: a
    check that silently did not happen is a finding.

    The environment comparison is repeated on each page: a reviewer opens one
    task's diffs and needs to know there whether a dependency moved, rather
    than having to find that out somewhere else.

    Returns the paths written, the summary last.
    """
    summary_path: str = os.path.join(layout.root, REVIEW_SUMMARY_FILENAME)
    written: List[str] = []
    rows: List[SummaryRow] = []

    for cfg in cfgs:
        diff_subdirs: Dict[str, str] = _latest_diff_subdirs(layout, cfg)
        cfg_tasks: List[str] = [
            task
            for task in task_sections_for_cfg(cfg)
            if tasks is None or task in tasks
        ]
        for task in cfg_tasks:
            diff_subdir: str = diff_subdirs.get(task, "")
            image_applicable: bool = task in PLOTTING_TASKS
            baseline_entry = (baselines_by_cfg_task or {}).get(f"{cfg}:{task}", {})
            baseline_entry = baseline_entry if isinstance(baseline_entry, dict) else {}
            scores = (
                load_scores(diff_subdir) if diff_subdir and image_applicable else None
            )
            new_images: List[str] = (
                load_new_images(diff_subdir) if diff_subdir and image_applicable else []
            )
            viewer_href: str = ""
            if scores is not None or new_images:
                path: str = write_viewer(
                    diff_subdir,
                    cfg,
                    task,
                    environment_diffs=environment_diffs,
                    environment_note=environment_note,
                    summary_href=os.path.relpath(summary_path, diff_subdir),
                )
                if path:
                    written.append(path)
                    viewer_href = os.path.relpath(path, layout.root)
            rows.append(
                SummaryRow(
                    package=package_for_task(task),
                    task=task,
                    cfg=cfg,
                    counts=count_severities(scores) if scores is not None else {},
                    viewer_href=viewer_href,
                    tested_at=_tested_at(task, repos or {}),
                    image_applicable=image_applicable,
                    task_status=(task_status_by_cfg or {})
                    .get(cfg, {})
                    .get(task, "not run"),
                    baseline=_baseline_label(baseline_entry),
                    # Nothing to compare against: the checker found no baseline
                    # for the task, so only its new images were recorded.
                    comparison_state=str(
                        baseline_entry.get("state")
                        or ("not-compared" if scores is None and new_images else "")
                    ),
                    new_images=len(new_images),
                )
            )

    # Grouped by package, in the order the cfgs were run.
    cfg_order: Dict[str, int] = {cfg: index for index, cfg in enumerate(cfgs)}
    rows.sort(key=lambda row: (row.package.lower(), row.task, cfg_order[row.cfg]))
    written.append(
        write_summary(
            summary_path,
            rows,
            os.path.basename(layout.root),
            baseline=baseline,
            environment_diffs=environment_diffs,
            environment_note=environment_note,
            changes_since_baseline=changes_since_baseline,
            changes_note=changes_note,
        )
    )
    return written


def _baseline_label(value: object) -> str:
    """Compactly identify a check's baseline and the commits it contains."""
    entry = value if isinstance(value, dict) else {}
    if entry.get("state") == "not-compared":
        return f"{entry.get('reason') or 'new cfg'}: no baseline"
    tag = str(entry.get("tag") or "")
    if not tag:
        return ""
    produced = str(entry.get("generated") or "")[:10] or "unknown date"
    repos = entry.get("repos", {})
    repos = repos if isinstance(repos, dict) else {}
    commits = [
        f"{name}@{str(repo.get('sha') or '')[:8]}"
        for name, repo in sorted(repos.items())
        if isinstance(repo, dict) and repo.get("sha")
    ]
    return f"{tag} ({produced})" + (f"; {', '.join(commits)}" if commits else "")


def _latest_diff_subdirs(layout: RunLayout, cfg: str) -> Dict[str, str]:
    """Map each task to its newest scored diff directory for a cfg.

    The image checker names diffs after the cfg without its "weekly_" prefix,
    and a rerun writes ``_tryN`` beside the first attempt rather than over it,
    so the newest attempt is the one to show.
    """
    case_dir: str = layout.www_case_dir(cfg, case_name_for_cfg(cfg))
    base: str = f"{_DIFF_DIR_MARKER}_{checker_name(cfg)}"
    try:
        attempts: List[str] = [
            os.path.join(case_dir, name)
            for name in sorted(os.listdir(case_dir))
            if name == base or name.startswith(f"{base}_")
        ]
    except OSError:
        return {}

    newest: Dict[str, tuple] = {}
    for attempt in attempts:
        for task in sorted(os.listdir(attempt)):
            # A task with a baseline has scores; one without has only the list
            # of images that are new. Either means the checker looked at it.
            marker_paths: List[str] = [
                path
                for path in (
                    os.path.join(attempt, task, "image_scores.json"),
                    os.path.join(attempt, task, NEW_IMAGES_FILENAME),
                )
                if os.path.isfile(path)
            ]
            if not marker_paths:
                continue
            modified: float = max(os.path.getmtime(path) for path in marker_paths)
            if task not in newest or modified >= newest[task][0]:
                newest[task] = (modified, os.path.join(attempt, task))
    return {task: path for task, (_, path) in newest.items()}


def _tested_at(task: str, repos: Dict[str, object]) -> str:
    """Say what a task's package was tested at, from the run's recorded repos."""
    spec = repo_for_task(task)
    entry = repos.get(spec.name) if spec is not None else None
    if not isinstance(entry, dict):
        return "E3SM-Unified"
    sha: str = str(entry.get("sha") or "")
    branch: str = str(entry.get("branch") or "")
    if entry.get("environment_type") == "unified" and spec is not None:
        if spec.name == "zppy" and sha:
            return f"{branch} @ {sha[:8]} (E3SM-Unified)"
        return "E3SM-Unified"
    return f"{branch} @ {sha[:8]}" if sha else branch or "unknown"
