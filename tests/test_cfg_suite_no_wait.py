"""Tests for advancing a cfg suite run in short visits (``--no-wait``)."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List

import pytest

from tests.cfg_suite import automation, validate
from tests.cfg_suite.commands import CommandError
from tests.cfg_suite.slurm import JobOutcome

CFGS: List[str] = ["weekly_comprehensive_v3", "weekly_bundles"]


class _Suite:
    """A run whose SLURM queue and zppy submissions are simulated."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = tmp_path / "shared"
        self.run_dir = self.root / "runs" / "tag"
        self.run_dir.mkdir(parents=True)
        self.worktree = tmp_path / "zppy"
        self.worktree.mkdir()
        self.submitted: List[str] = []
        self.image_checks: int = 0
        self.queue: Dict[str, str] = {}
        self.queue_error: bool = False
        self.image_outcome: JobOutcome | None = None
        self.cancelled: List[str] = []
        self.write(
            created_at="2026-12-25T18:00:00-08:00",
            stage="generate",
            completed_stages=["prepare", "generate"],
            cfgs=CFGS,
            repos={
                "zppy": {
                    "worktree": str(self.worktree),
                    "environment": "env",
                    "environment_type": "dev",
                }
            },
        )

        monkeypatch.setattr(automation, "ensure_scratch_dir", lambda path: None)
        monkeypatch.setattr(automation, "ensure_unlimited_stack", lambda: None)
        monkeypatch.setattr(automation, "_clear_stale_status_files", lambda *a: 0)
        monkeypatch.setattr(automation, "_stage_report", self._report)
        monkeypatch.setattr(
            automation, "generated_cfg_path", lambda worktree, cfg, suffix: __file__
        )
        monkeypatch.setattr(automation, "run_command", self._zppy)
        monkeypatch.setattr(
            automation, "_unfinished_job_ids", lambda run, cfgs: {"1", "2"}
        )
        monkeypatch.setattr("tests.cfg_suite.slurm.queued_jobs", self._queued)
        monkeypatch.setattr("tests.cfg_suite.slurm.cancel_job", self.cancelled.append)
        monkeypatch.setattr(automation, "poll_job", lambda job_id: self.image_outcome)
        for name in ("wait_for_user_jobs",):
            monkeypatch.setattr(automation, name, self._must_not_wait)
        monkeypatch.setattr(validate, "wait_for_job", self._must_not_wait)
        monkeypatch.setattr(
            validate, "sweep_status_files", lambda *a: validate.StatusSweep()
        )
        monkeypatch.setattr(validate, "run_pytest_files", lambda *a, **k: [])
        monkeypatch.setattr(validate, "submit", self._submit_image_check)
        monkeypatch.setattr(validate, "write_image_lists", lambda *a: {})
        monkeypatch.setattr(validate, "capture_settings_baselines", lambda *a: [])
        monkeypatch.setattr(validate, "collect_artifacts", lambda *a: [])
        monkeypatch.setattr(
            automation.provenance, "distribute_env_descriptions", lambda *a: {}
        )

    def _zppy(self, args: List[str], **kwargs: object) -> str:
        self.submitted.append(args[-1])
        return ""

    def _queued(self, user: str) -> Dict[str, str]:
        if self.queue_error:
            raise CommandError(["squeue"], 1, "down")
        return dict(self.queue)

    def _submit_image_check(self, script: str) -> str:
        self.image_checks += 1
        return "99"

    def _report(self, run: automation._Run, stages: List[str]) -> None:
        if run.status["stage"] not in automation.FAILURE_STAGES:
            run.status["stage"] = "passed"

    @staticmethod
    def _must_not_wait(*args: object, **kwargs: object) -> None:
        raise AssertionError("--no-wait must never wait")

    def write(self, **values: object) -> None:
        (self.run_dir / "status.json").write_text(json.dumps(values))

    @property
    def status(self) -> dict:
        return json.loads((self.run_dir / "status.json").read_text())

    def visit(self, *extra: str) -> int:
        return automation.main(
            ["--machine", "perlmutter", "--shared-root", str(self.root)]
            + ["--username", "me", "--tag", "tag", "--no-wait", *extra]
        )

    def age_submission(self, stage: str, hours: float) -> None:
        status = self.status
        status["submissions"][stage]["submitted_at"] = (
            datetime.now().astimezone() - timedelta(hours=hours)
        ).isoformat()
        self.write(**status)


@pytest.fixture
def suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Suite:
    return _Suite(tmp_path, monkeypatch)


def test_repeated_visits_take_a_run_from_submission_to_passed(suite: _Suite) -> None:
    suite.queue = {"1": "Priority", "2": "Dependency"}
    assert suite.visit() == 0
    assert suite.status["stage"] == "submit"
    assert "2 job(s)" in suite.status["waiting_for"]
    assert len(suite.submitted) == 2

    # Nothing is submitted again while the jobs are pending.
    suite.visit()
    suite.visit()
    assert len(suite.submitted) == 2

    # The queue drains, but the bundles stage submits more jobs that finish at
    # once, so this visit goes as far as the image check.
    suite.queue = {}
    suite.visit()
    assert len(suite.submitted) == 3
    assert suite.status["stage"] == "validate"
    assert suite.image_checks == 1

    suite.visit()
    assert suite.image_checks == 1

    suite.image_outcome = JobOutcome("99", "COMPLETED", "0:0")
    assert suite.visit() == 0
    assert suite.status["stage"] == "passed"
    assert "waiting_for" not in suite.status

    # A finished run is left alone.
    before = suite.status
    assert suite.visit() == 0
    assert suite.status == before


def test_the_wait_limit_counts_from_the_submission(suite: _Suite) -> None:
    suite.queue = {"1": "Priority"}
    suite.visit("--max-wait-submit", "7200")
    suite.age_submission("submit", hours=1.9)
    suite.visit("--max-wait-submit", "7200")
    assert suite.status["stage"] == "submit"

    suite.age_submission("submit", hours=2.1)
    assert suite.visit("--max-wait-submit", "7200") == 1
    assert suite.status["stage"] == "timed_out"
    assert suite.status["failed_during"] == "submit"
    assert "submit stage" in suite.status["error"]


def test_a_failed_image_check_fails_the_run(suite: _Suite) -> None:
    suite.visit()
    suite.image_outcome = JobOutcome("99", "FAILED", "1:0")
    assert suite.visit() == 1
    assert suite.status["stage"] == "validation_failed"
    assert suite.status["image_check"]["job_id"] == "99"
    assert suite.visit() == 1


def test_results_found_before_the_image_check_still_count(
    suite: _Suite, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        validate,
        "run_pytest_files",
        lambda *a, **k: [validate.PytestResult("test_bundles.py", 1, "")],
    )
    suite.visit()
    suite.image_outcome = JobOutcome("99", "COMPLETED", "0:0")
    assert suite.visit() == 1
    assert suite.status["stage"] == "validation_failed"


def test_an_unreadable_queue_is_not_a_drained_one(suite: _Suite) -> None:
    suite.queue_error = True
    assert suite.visit() == 0
    assert suite.status["stage"] == "submit"


def test_cancelled_dependencies_are_remembered(suite: _Suite) -> None:
    suite.queue = {"1": "DependencyNeverSatisfied"}
    suite.visit()
    assert suite.cancelled == ["1"]
    suite.queue = {}
    suite.visit()
    assert suite.status["cancelled_jobs"][0]["job_ids"] == ["1"]
    suite.image_outcome = JobOutcome("99", "COMPLETED", "0:0")
    assert suite.visit() == 1


def test_an_explicit_start_stage_submits_again(suite: _Suite) -> None:
    suite.queue = {"1": "Priority"}
    suite.visit()
    suite.visit("--start-stage", "submit")
    assert len(suite.submitted) == 4


def test_an_unfinished_prepare_cannot_be_continued(suite: _Suite) -> None:
    suite.write(stage="prepare")
    with pytest.raises(SystemExit):
        suite.visit()


def test_a_run_whose_report_was_interrupted_gets_one(
    suite: _Suite, monkeypatch: pytest.MonkeyPatch
) -> None:
    status = suite.status
    status.update(stage="validate", completed_stages=list(automation.STAGES[:-1]))
    suite.write(**status)
    seen = []
    monkeypatch.setattr(
        automation, "_stage_report", lambda run, stages: seen.append(stages)
    )
    suite.visit()
    assert seen == [["report"]]
    assert suite.submitted == []


def test_a_new_tag_names_the_run_exactly(suite: _Suite) -> None:
    options = ["--machine", "perlmutter", "--shared-root", str(suite.root)]
    options += ["--username", "me", "--new-tag", "20261225_weekly"]
    parse = automation._build_parser().parse_args
    assert automation._start_run(parse(options)).tag == "20261225_weekly"
    with pytest.raises(ValueError, match="use one"):
        automation._start_run(parse([*options, "--tag", "tag"]))


def test_setup_steps_are_timed() -> None:
    run = SimpleNamespace(status={})
    with automation._timed(run, "zppy checkout"):  # type: ignore[arg-type]
        pass
    assert run.status["setup_seconds"]["zppy checkout"] >= 0
