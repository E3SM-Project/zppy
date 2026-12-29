"""Tests for the weekly Perlmutter schedule."""

import json
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from tests.cfg_suite import automation, report, schedule, scrontab
from tests.cfg_suite.slurm import JobOutcome

PACIFIC = schedule.PACIFIC
FRIDAY = datetime(2027, 1, 22, 18, 0, tzinfo=PACIFIC)


class _Schedule:
    """A schedule whose clones, jobs and automation visits are simulated."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        config = tmp_path / "cfg-suite.cfg"
        config.write_text(
            f"[cfg_suite]\nmachine = perlmutter\nshared_root = {tmp_path / 'shared'}\n"
        )
        (tmp_path / "state").mkdir()
        self.settings = schedule.Settings.from_environment(
            {
                "REPO_ROOT": str(tmp_path / "clones"),
                "CFG_SUITE_CONFIG": str(config),
                "CONDA_PROFILE": "/conda.sh",
                "CONTROLLER_ENV": "zppy_dev",
                "CHARGE_ACCOUNT": "e3sm",
                "STATE_DIR": str(tmp_path / "state"),
                "LOG_DIR": str(tmp_path / "logs"),
            }
        )
        self.setups: List[str] = []
        self.visits: List[str] = []
        self.commands: List[List[str]] = []
        self.cancelled: List[str] = []
        self.setup_outcome: JobOutcome | None = None
        self.envs: List[str] = []
        monkeypatch.setattr(schedule, "_update_clones", lambda settings: None)
        monkeypatch.setattr(schedule, "submit", self._submit)
        monkeypatch.setattr(schedule, "poll_job", lambda job_id: self.setup_outcome)
        monkeypatch.setattr(schedule, "cancel_job", self.cancelled.append)
        monkeypatch.setattr(schedule, "run_command", self._command)
        monkeypatch.setattr(
            schedule,
            "subprocess",
            SimpleNamespace(run=lambda args, **k: self.visits.append(args[-1])),
        )

    def _submit(self, script: str) -> str:
        self.setups.append(script)
        return str(100 + len(self.setups))

    def _command(self, args: List[str], **kwargs: object) -> str:
        self.commands.append(args)
        return json.dumps({"envs": self.envs}) if "list" in args else ""

    def advance(self, now: datetime) -> None:
        schedule.advance(self.settings, now)

    @property
    def state(self) -> Dict[str, Any]:
        return schedule._read_state(self.settings)

    @property
    def tag(self) -> str:
        return self.state["current"]["tag"]

    def write_status(self, tag: str, **values: object) -> None:
        path = Path(self.settings.layout(tag).status)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values))


@pytest.fixture
def weekly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Schedule:
    return _Schedule(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    "now, expected",
    [
        (datetime(2027, 1, 22, 18, 0, tzinfo=PACIFIC), (1, 22)),
        (datetime(2027, 1, 22, 17, 59, tzinfo=PACIFIC), (1, 15)),
        (datetime(2027, 1, 25, 9, 0, tzinfo=PACIFIC), (1, 22)),
        # Either side of the change to daylight saving time on March 14.
        (datetime(2027, 3, 12, 18, 30, tzinfo=PACIFIC), (3, 12)),
        (datetime(2027, 3, 19, 18, 30, tzinfo=PACIFIC), (3, 19)),
    ],
)
def test_the_start_is_friday_evening_pacific(
    weekly: _Schedule, now: datetime, expected: tuple
) -> None:
    slot = schedule.latest_slot(weekly.settings, now)
    assert (slot.month, slot.day) == expected
    assert (slot.hour, slot.strftime("%a")) == (18, "Fri")


def test_a_week_of_hourly_visits_starts_one_run(weekly: _Schedule) -> None:
    weekly.advance(FRIDAY - timedelta(hours=1))
    assert weekly.setups == []

    weekly.advance(FRIDAY)
    tag = weekly.tag
    assert tag == "20270122_180000_weekly"
    script = Path(weekly.setups[0]).read_text()
    assert f"--new-tag {tag} --stop-after generate" in script

    # The setup is queued, then done; from then on each visit advances the run.
    weekly.advance(FRIDAY + timedelta(hours=1))
    assert weekly.visits == []
    weekly.write_status(tag, stage="generate", completed_stages=["prepare", "generate"])
    weekly.advance(FRIDAY + timedelta(hours=2))
    assert weekly.visits == [tag]

    weekly.write_status(
        tag, stage="passed", completed_stages=["prepare", "generate", "validate"]
    )
    weekly.advance(FRIDAY + timedelta(hours=30))
    assert weekly.state["current"] is None
    assert weekly.state["history"][0]["result"] == "passed"

    # Nothing more until the next Friday.
    for hour in range(31, 7 * 24):
        weekly.advance(FRIDAY + timedelta(hours=hour))
    assert len(weekly.setups) == 1
    weekly.advance(FRIDAY + timedelta(days=7))
    assert len(weekly.setups) == 2


def test_a_run_still_going_is_not_overlapped(weekly: _Schedule) -> None:
    weekly.advance(FRIDAY)
    weekly.write_status(
        weekly.tag, stage="submit", completed_stages=["prepare", "generate"]
    )
    weekly.advance(FRIDAY + timedelta(days=7))
    assert len(weekly.setups) == 1


def test_a_start_missed_by_a_long_outage_is_skipped(weekly: _Schedule) -> None:
    weekly.advance(FRIDAY + timedelta(hours=13))
    assert weekly.setups == []
    weekly.advance(FRIDAY + timedelta(days=7, hours=11))
    assert len(weekly.setups) == 1


def test_a_start_that_fails_is_tried_again(
    weekly: _Schedule, monkeypatch: pytest.MonkeyPatch
) -> None:
    def offline(settings: schedule.Settings) -> None:
        raise schedule.CommandError(["git", "clone"], 128, "no network")

    with monkeypatch.context() as patched:
        patched.setattr(schedule, "_update_clones", offline)
        with pytest.raises(schedule.CommandError):
            weekly.advance(FRIDAY)
    weekly.advance(FRIDAY + timedelta(hours=1))
    assert len(weekly.setups) == 1


def test_a_failed_setup_is_tried_once_more(weekly: _Schedule) -> None:
    weekly.advance(FRIDAY)
    weekly.setup_outcome = JobOutcome("101", "FAILED", "1:0")
    weekly.advance(FRIDAY + timedelta(hours=1))
    assert len(weekly.setups) == 2
    weekly.advance(FRIDAY + timedelta(hours=2))
    weekly.advance(FRIDAY + timedelta(hours=3))
    assert len(weekly.setups) == 2
    assert [run["result"] for run in weekly.state["history"]] == ["setup_failed"] * 2


def test_a_setup_that_never_starts_is_given_up(weekly: _Schedule) -> None:
    weekly.advance(FRIDAY)
    weekly.advance(FRIDAY + timedelta(hours=25))
    assert weekly.cancelled == ["101"]


def test_only_this_schedules_old_environments_are_removed(weekly: _Schedule) -> None:
    weekly.envs = [
        "/envs/test-zppy-main-old_weekly",
        "/envs/test-zppy-main-newer_weekly",
        "/envs/test-zppy-main-someone_else",
        "/envs/zppy_dev",
    ]
    history = [{"tag": tag} for tag in ("old_weekly", "newer_weekly", "new_weekly")]
    schedule._remove_old_environments(weekly.settings, {"history": history})
    removed = [args[-1] for args in weekly.commands if "remove" in args]
    assert removed == ["/envs/test-zppy-main-old_weekly"]
    assert history[0]["envs_removed"]


def test_a_damaged_state_file_stops_the_schedule(weekly: _Schedule) -> None:
    Path(weekly.settings.state_path).write_text("{")
    with pytest.raises(ValueError):
        weekly.advance(FRIDAY)
    assert weekly.setups == []


def test_missing_settings_are_named() -> None:
    with pytest.raises(ValueError, match="REPO_ROOT"):
        schedule.Settings.from_environment({})


def test_the_block_is_replaced_without_touching_other_entries() -> None:
    mine = "#SCRON --time=1\n0 0 * * * mine\n"
    table = scrontab.replace_block(mine, "first")
    table = scrontab.replace_block(table, "second")
    assert "first" not in table and "second" in table
    assert table.startswith(mine.strip())
    assert scrontab.replace_block(table, "") == mine
    with pytest.raises(ValueError, match="damaged"):
        scrontab.replace_block(f"{scrontab.BEGIN}\n", "new")


def test_an_unreadable_scrontab_is_not_treated_as_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = subprocess.CompletedProcess([], 1, "", "connection refused")
    monkeypatch.setattr(scrontab.subprocess, "run", lambda *a, **k: result)
    with pytest.raises(RuntimeError):
        scrontab.install("/cfg/schedule.env", "e3sm", "/logs")


def test_no_scrontab_reads_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    result = subprocess.CompletedProcess([], 1, "no crontab for me\n", "")
    monkeypatch.setattr(scrontab.subprocess, "run", lambda *a, **k: result)
    assert not scrontab.is_installed()


def test_the_rendered_entry_is_complete() -> None:
    text = scrontab.render("/home/me/schedule.env", "e3sm", "/home/me/logs")
    assert "{{" not in text
    assert text.splitlines()[-1] == (
        "0 * * * * /home/me/perlmutter-controller.sh /home/me/schedule.env"
    )
    with pytest.raises(ValueError):
        scrontab.render("/home/me/schedule.env", "e3sm", "/home/me/my logs")


def test_the_controller_passes_its_settings_on(tmp_path: Path) -> None:
    """Run the real script against a stand-in for conda and python."""
    clone = tmp_path / "clones" / "zppy"
    (clone / ".git").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    python = bin_dir / "python"
    python.write_text(
        '#!/bin/bash\necho "$PWD|$*|$CHARGE_ACCOUNT|$CONTROLLER_CONFIG"\n'
        'env | grep -c "^SLURM_"\n'
    )
    python.chmod(0o755)
    (tmp_path / "conda.sh").write_text("conda() { :; }\n")
    env_file = tmp_path / "schedule.env"
    env_file.write_text(
        f"REPO_ROOT={tmp_path}/clones\nCONDA_PROFILE={tmp_path}/conda.sh\n"
        f"CONTROLLER_ENV=x\nSTATE_DIR={tmp_path}/state\nLOG_DIR={tmp_path}/logs\n"
        "CHARGE_ACCOUNT=e3sm\n"
    )
    script = os.path.join(scrontab.HERE, scrontab.CONTROLLER_NAME)
    result = subprocess.run(
        [script, str(env_file)],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "SLURM_X": "1"},
        capture_output=True,
        text=True,
    )
    first, slurm_variables = result.stdout.splitlines()
    assert first == (
        f"{clone}|-m tests.cfg_suite.schedule advance|e3sm|{env_file.resolve()}"
    )
    assert slurm_variables == "0"


def test_the_settings_template_has_every_setting() -> None:
    template = os.path.join(scrontab.HERE, "perlmutter-schedule.env.template")
    names = {
        line.split("=")[0]: "x"
        for line in Path(template).read_text().splitlines()
        if "=" in line and not line.startswith("#")
    }
    names.update(START_DAY="Fri", START_HOUR="18", KEEP_ENVS="2")
    assert not schedule.Settings.from_environment(names).post_reports


def test_the_setup_command_is_accepted_by_the_cli() -> None:
    args = automation._build_parser().parse_args(
        ["--config", "x", "--new-tag", "t", "--stop-after", "generate"]
    )
    assert (args.new_tag, args.stop_after) == ("t", "generate")


def test_the_report_shows_stage_and_setup_times() -> None:
    lines = report._timing_section(
        {
            "stage_times": {
                "submit": {
                    "started_at": "2027-01-22T19:00:00-08:00",
                    "finished_at": "2027-01-23T19:15:00-08:00",
                },
                "prepare": {
                    "started_at": "2027-01-22T18:00:00-08:00",
                    "finished_at": "2027-01-22T18:27:00-08:00",
                },
                "bundles": {"started_at": "2027-01-23T20:00:00-08:00"},
            },
            "setup_seconds": {"zppy environment": 190.0, "zppy checkout": 9.0},
        }
    )
    assert lines[4:-1] == [
        "| prepare | 27 min |",
        "| &nbsp;&nbsp;zppy checkout | 9 s |",
        "| &nbsp;&nbsp;zppy environment | 3 min |",
        "| submit | 24 h 15 min |",
    ]
    assert report._timing_section({}) == []
