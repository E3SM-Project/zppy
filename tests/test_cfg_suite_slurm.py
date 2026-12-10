"""Tests for SLURM submission and monitoring."""

from typing import List, Set

import pytest

from tests.cfg_suite import slurm
from tests.cfg_suite.commands import CommandError


def test_submit_returns_the_job_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "123456")
    assert slurm.submit("/tmp/job.sbatch") == "123456"


def test_submit_strips_the_cluster_suffix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "123456;chrysalis")
    assert slurm.submit("/tmp/job.sbatch") == "123456"


def test_submit_raises_when_no_job_id_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "")
    with pytest.raises(CommandError, match="no job ID"):
        slurm.submit("/tmp/job.sbatch")


@pytest.mark.parametrize(
    ("state", "terminal"),
    [
        ("COMPLETED", True),
        ("FAILED", True),
        ("CANCELLED by 1234", True),
        ("TIMEOUT", True),
        ("OUT_OF_MEMORY", True),
        ("NODE_FAIL", True),
        ("PREEMPTED", True),
        ("BOOT_FAIL", True),
        ("DEADLINE", True),
        ("SPECIAL_EXIT", True),
        ("RUNNING", False),
        ("PENDING", False),
        ("COMPLETING", False),
    ],
)
def test_terminal_state_classification(state: str, terminal: bool) -> None:
    assert slurm.is_terminal_state(state) is terminal


@pytest.mark.parametrize(
    ("state", "exit_code", "passed"),
    [
        ("COMPLETED", "0:0", True),
        ("COMPLETED", "1:0", False),
        ("FAILED", "1:0", False),
        ("TIMEOUT", "N/A", False),
    ],
)
def test_job_outcome_passed(state: str, exit_code: str, passed: bool) -> None:
    assert slurm.JobOutcome("1", state, exit_code).passed is passed


def test_job_status_matches_the_requested_job(monkeypatch: pytest.MonkeyPatch) -> None:
    # sacct can return sibling rows; only the exact job ID counts.
    output = "999|RUNNING|0:0\n123|COMPLETED|0:0\n"
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: output)
    assert slurm.job_status("123") == ("COMPLETED", "0:0")


def test_job_status_is_none_before_accounting_catches_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "")
    assert slurm.job_status("123") is None


def test_wait_for_job_returns_the_terminal_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(["RUNNING", "", ""])
    monkeypatch.setattr(
        slurm, "run_command", lambda args, **kwargs: next(responses, "")
    )
    monkeypatch.setattr(slurm, "job_status", lambda job_id: ("COMPLETED", "0:0"))

    outcome = slurm.wait_for_job(
        "123", check_interval=1, max_wait=10, sleep=lambda _: None
    )
    assert outcome.state == "COMPLETED"
    assert outcome.passed


def test_wait_for_job_times_out_without_cancelling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "RUNNING")
    outcome = slurm.wait_for_job(
        "123", check_interval=1, max_wait=3, sleep=lambda _: None
    )
    assert outcome.state == "TIMEOUT"


def test_wait_for_user_jobs_returns_drained(monkeypatch: pytest.MonkeyPatch) -> None:
    queued = iter([{"123": "Priority"}, {"123": "None"}, {}])
    monkeypatch.setattr(slurm, "queued_jobs", lambda user: next(queued, {}))

    assert (
        slurm.wait_for_user_jobs(
            "me", job_ids={"123"}, check_interval=1, max_wait=10, sleep=lambda _: None
        )
        == "drained"
    )


def test_wait_for_user_jobs_cancels_directly_blocked_run_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued = iter(
        [
            {"111": slurm.DEPENDENCY_NEVER_SATISFIED, "999": "Priority"},
            {"999": "Priority"},
            {},
        ]
    )
    cancelled: List[str] = []
    monkeypatch.setattr(slurm, "queued_jobs", lambda user: next(queued, {}))
    monkeypatch.setattr(slurm, "cancel_job", cancelled.append)

    reported: Set[str] = set()
    outcome = slurm.wait_for_user_jobs(
        "me",
        job_ids={"111"},
        check_interval=1,
        max_wait=10,
        sleep=lambda _: None,
        cancelled=reported,
    )
    assert outcome == "dependency_never_satisfied"
    assert cancelled == ["111"]
    assert reported == {"111"}


def test_wait_for_user_jobs_cancels_cascading_dependency_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued = iter(
        [
            {
                "111": slurm.DEPENDENCY_NEVER_SATISFIED,
                "222": "Dependency",
                "333": "Priority",
            },
            {"222": slurm.DEPENDENCY_NEVER_SATISFIED, "333": "Priority"},
            {"333": "Priority"},
            {},
        ]
    )
    cancelled: List[str] = []
    monkeypatch.setattr(slurm, "queued_jobs", lambda user: next(queued, {}))
    monkeypatch.setattr(slurm, "cancel_job", cancelled.append)

    assert (
        slurm.wait_for_user_jobs(
            "me",
            job_ids={"111", "222", "333"},
            check_interval=1,
            max_wait=10,
            sleep=lambda _: None,
        )
        == "dependency_never_satisfied"
    )
    assert cancelled == ["111", "222"]


def test_wait_for_user_jobs_preserves_healthy_and_unrelated_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued = iter(
        [
            {
                "111": "Priority",
                "222": "Dependency",
                "999": slurm.DEPENDENCY_NEVER_SATISFIED,
            },
            {
                "111": "Priority",
                "222": "None",
                "999": slurm.DEPENDENCY_NEVER_SATISFIED,
            },
            {},
        ]
    )
    monkeypatch.setattr(slurm, "queued_jobs", lambda user: next(queued, {}))
    monkeypatch.setattr(
        slurm, "cancel_job", lambda job_id: pytest.fail("should not cancel")
    )

    assert (
        slurm.wait_for_user_jobs(
            "me",
            job_ids={"111", "222"},
            check_interval=1,
            max_wait=10,
            sleep=lambda _: None,
        )
        == "drained"
    )


def test_wait_for_user_jobs_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slurm, "queued_jobs", lambda user: {"123": "Priority"})
    assert (
        slurm.wait_for_user_jobs(
            "me", job_ids={"123"}, check_interval=1, max_wait=2, sleep=lambda _: None
        )
        == "timed_out"
    )


def test_batch_script_initializes_conda_before_activating() -> None:
    script = slurm.build_batch_script(
        job_name="zppy_image_checker_x",
        output_prefix="/results/image_checker_x",
        directives=("#SBATCH --partition=debug", "#SBATCH --account=e3sm"),
        conda_profile="/home/me/conda/etc/profile.d/conda.sh",
        env_name="test-zppy-main-x",
        workdir="/worktree/zppy",
        body="python -m pytest tests/integration/test_images.py",
    )

    # A batch shell is not a login shell, so activation must come first.
    assert script.index("source /home/me/conda/etc/profile.d/conda.sh") < script.index(
        "conda activate test-zppy-main-x"
    )
    # Nothing from the submitter's personal shell setup: an alias such as
    # `lcrc_conda` exists only in some people's ~/.bashrc.
    assert "bashrc" not in script
    assert "lcrc_conda" not in script
    # Running from elsewhere would silently test the installed zppy instead.
    assert "cd /worktree/zppy" in script
    assert "#SBATCH --partition=debug" in script
    assert "#SBATCH --job-name=zppy_image_checker_x" in script


def test_unified_batch_script_uses_the_worktree_source() -> None:
    from tests.cfg_suite.environments import ENV_TYPE_UNIFIED, Environment

    script = slurm.build_batch_script(
        job_name="zppy_image_checker_x",
        output_prefix="/results/image_checker_x",
        directives=(),
        conda_profile="",
        env_name="",
        workdir="/worktree/zppy",
        body="python -m pytest tests/integration/test_images.py",
        environment=Environment("zppy", ENV_TYPE_UNIFIED, "", "source unified.sh"),
    )

    assert "source unified.sh" in script
    assert 'export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"' in script
    assert script.index("cd /worktree/zppy") < script.index("export PYTHONPATH")


def test_queued_job_ids_parses_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "111\n222\n333")
    assert slurm.queued_job_ids("me") == {"111", "222", "333"}


def test_queued_job_ids_is_empty_for_a_drained_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(slurm, "run_command", lambda args, **kwargs: "\n  \n")
    assert slurm.queued_job_ids("me") == set()


def test_queued_job_ids_asks_only_for_the_users_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: List[List[str]] = []

    def record(args, **kwargs) -> str:
        seen.append(list(args))
        return ""

    monkeypatch.setattr(slurm, "run_command", record)
    slurm.queued_job_ids("me")
    assert seen == [["squeue", "-h", "-u", "me", "-o", "%i"]]


def test_queued_jobs_parses_job_ids_and_reasons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        slurm,
        "run_command",
        lambda args, **kwargs: "111|DependencyNeverSatisfied\n222|Priority",
    )
    assert slurm.queued_jobs("me") == {
        "111": "DependencyNeverSatisfied",
        "222": "Priority",
    }


def _failing_queue(monkeypatch: pytest.MonkeyPatch, answers: list) -> list:
    """Make queued_jobs return each answer in turn; a CommandError is raised."""
    polls: list = []
    remaining = iter(answers)

    def queued_jobs(user: str):
        polls.append(user)
        answer = next(remaining)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(slurm, "queued_jobs", queued_jobs)
    return polls


def test_a_failed_squeue_is_an_error_not_an_empty_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(args, **kwargs) -> str:
        if kwargs.get("check", True):
            raise CommandError(list(args), 1, "slurm_load_jobs error")
        return ""

    monkeypatch.setattr(slurm, "run_command", fail)

    with pytest.raises(CommandError):
        slurm.queued_job_ids("me")
    with pytest.raises(CommandError):
        slurm.queued_jobs("me")
    with pytest.raises(CommandError):
        slurm.queued_job_count("me")


def test_one_failed_poll_is_not_read_as_a_drained_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Validation must not start while jobs are still running.
    polls = _failing_queue(
        monkeypatch,
        [
            CommandError(["squeue"], 1, "timed out"),
            {"123": "Running"},
            {},
        ],
    )
    sleeps: List[float] = []

    outcome = slurm.wait_for_user_jobs(
        "me",
        job_ids={"123"},
        check_interval=1,
        max_wait=100,
        sleep=sleeps.append,
    )

    assert outcome == "drained"
    # The failed poll and the one that still saw the job both kept waiting.
    assert len(polls) == 3
    assert len(sleeps) == 2


def test_repeated_failed_polls_give_up_instead_of_guessing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = CommandError(["squeue"], 1, "down")
    polls = _failing_queue(monkeypatch, [error] * 10)

    with pytest.raises(CommandError):
        slurm.wait_for_user_jobs(
            "me",
            job_ids={"123"},
            check_interval=1,
            max_wait=100,
            sleep=lambda _: None,
        )
    assert len(polls) == slurm.MAX_CONSECUTIVE_POLL_FAILURES


def test_a_good_poll_resets_the_failure_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error = CommandError(["squeue"], 1, "blip")
    _failing_queue(
        monkeypatch,
        [error, error, {"1": "Running"}, error, error, {}],
    )
    assert (
        slurm.wait_for_user_jobs(
            "me",
            job_ids={"1"},
            check_interval=1,
            max_wait=100,
            sleep=lambda _: None,
        )
        == "drained"
    )


def test_there_is_no_way_to_cancel_every_job_of_the_user() -> None:
    # scancel -u would take other runs' jobs with it; waiting and cancelling go
    # by job ID.
    assert not hasattr(slurm, "cancel_all")
