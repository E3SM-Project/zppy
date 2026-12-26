"""Run the cfg suite every week on Perlmutter, in short scheduled visits.

NERSC limits a scheduled (``scrontab``) job to a day, and a run takes longer than
that, nearly all of it waiting in the queue. So nothing here waits: an hourly job
starts a run when one is due, or advances the current one with
``automation --no-wait``, and exits. The setup needs more memory than a scheduled
job may have, so it is a batch job of its own.

Run it through ``perlmutter-controller.sh``, which supplies the settings::

    perlmutter-controller.sh /path/to/schedule.env [status|start|logs|install|remove]
"""

from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, Mapping, Sequence
from zoneinfo import ZoneInfo

from tests.cfg_suite import automation, scrontab
from tests.cfg_suite.commands import CommandError, run_command
from tests.cfg_suite.layout import (
    RunLayout,
    read_json_object,
    run_layout,
    shared_root,
    write_json,
)
from tests.cfg_suite.params import REPO_SPECS, resolve_machine
from tests.cfg_suite.slurm import cancel_job, poll_job, submit

logger: logging.Logger = logging.getLogger(__name__)

PACIFIC: ZoneInfo = ZoneInfo("America/Los_Angeles")
WEEKDAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# A start missed by more than this, say during maintenance, is skipped: the run
# would not be finished when its results are expected.
START_WINDOW: timedelta = timedelta(hours=12)
SETUP_WAIT_LIMIT: timedelta = timedelta(hours=24)
SETUP_ATTEMPTS: int = 2

CLONE_URLS: Dict[str, str] = {
    "e3sm_to_cmip": "https://github.com/E3SM-Project/e3sm_to_cmip.git",
    "e3sm_diags": "https://github.com/E3SM-Project/e3sm_diags.git",
    "mpas_analysis": "https://github.com/MPAS-Dev/MPAS-Analysis.git",
    "zppy_interfaces": "https://github.com/E3SM-Project/zppy-interfaces.git",
    "zppy": "https://github.com/E3SM-Project/zppy.git",
}


@dataclass(frozen=True)
class Settings:
    """The operator's settings, from the environment the controller exports."""

    repo_root: str
    suite_config: str
    conda_profile: str
    controller_env: str
    account: str
    state_dir: str
    log_dir: str
    start_day: str = "Fri"
    start_hour: int = 18
    keep_envs: int = 2
    group: str = "e3sm"

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> Settings:
        """Read the settings.

        Raises
        ------
        ValueError
            If a required setting is missing or one is invalid.
        """
        required = {
            "repo_root": "REPO_ROOT",
            "suite_config": "CFG_SUITE_CONFIG",
            "conda_profile": "CONDA_PROFILE",
            "controller_env": "CONTROLLER_ENV",
            "account": "CHARGE_ACCOUNT",
            "state_dir": "STATE_DIR",
            "log_dir": "LOG_DIR",
        }
        missing = [name for name in required.values() if not environ.get(name)]
        if missing:
            raise ValueError(f"Missing settings: {', '.join(missing)}")
        settings = cls(
            repo_root=environ["REPO_ROOT"],
            suite_config=environ["CFG_SUITE_CONFIG"],
            conda_profile=environ["CONDA_PROFILE"],
            controller_env=environ["CONTROLLER_ENV"],
            account=environ["CHARGE_ACCOUNT"],
            state_dir=environ["STATE_DIR"],
            log_dir=environ["LOG_DIR"],
            start_day=environ.get("START_DAY") or cls.start_day,
            start_hour=int(environ.get("START_HOUR") or cls.start_hour),
            keep_envs=int(environ.get("KEEP_ENVS") or cls.keep_envs),
            group=environ.get("RESULTS_GROUP") or cls.group,
        )
        if settings.start_day not in WEEKDAYS:
            raise ValueError(f"START_DAY must be one of {', '.join(WEEKDAYS)}")
        if not 0 <= settings.start_hour <= 23:
            raise ValueError("START_HOUR must be from 0 to 23")
        return settings

    @property
    def zppy_clone(self) -> str:
        return os.path.join(self.repo_root, "zppy")

    @property
    def state_path(self) -> str:
        return os.path.join(self.state_dir, "schedule-state.json")

    def layout(self, tag: str) -> RunLayout:
        """Return where a run's results are."""
        values = automation._read_config(self.suite_config)
        machine = resolve_machine(str(values.get("machine") or "perlmutter"))
        root = shared_root(machine.cfg_suffix, str(values.get("shared_root") or ""))
        return run_layout(root, tag)


def latest_slot(settings: Settings, now: datetime) -> datetime:
    """Return the most recent scheduled start, in Pacific time."""
    local: datetime = now.astimezone(PACIFIC)
    days: int = (local.weekday() - WEEKDAYS.index(settings.start_day)) % 7
    slot = (local - timedelta(days=days)).replace(
        hour=settings.start_hour, minute=0, second=0, microsecond=0, fold=0
    )
    return slot if slot <= local else slot - timedelta(days=7)


def advance(settings: Settings, now: datetime) -> None:
    """Make one visit: advance the current run, or start one that is due."""
    state = _read_state(settings)
    if state.get("current"):
        _advance_current(settings, state, now)
        if state.get("current"):
            return
    slot: datetime = latest_slot(settings, now)
    if state.get("last_slot") == slot.isoformat():
        return
    if now - slot > START_WINDOW:
        logger.info("No run is due")
        return
    start_run(settings, state, now)
    # After the start, so a failure such as a network outage is retried.
    state["last_slot"] = slot.isoformat()
    _write_state(settings, state)


def start_run(
    settings: Settings, state: Dict[str, Any], now: datetime, attempt: int = 1
) -> str:
    """Submit the setup of a new run and return its tag."""
    _update_clones(settings)
    tag: str = now.astimezone(PACIFIC).strftime("%Y%m%d_%H%M%S") + "_weekly"
    script_path: str = os.path.join(settings.state_dir, f"setup_{tag}.sbatch")
    with open(script_path, "w", encoding="utf-8") as stream:
        stream.write(_setup_script(settings, tag))
    job_id: str = submit(script_path)
    state["current"] = {
        "tag": tag,
        "setup_job_id": job_id,
        "started_at": now.isoformat(),
        "attempt": attempt,
    }
    _write_state(settings, state)
    logger.info("Started run %s; setup is job %s", tag, job_id)
    return tag


def _setup_is_complete(settings: Settings, tag: str) -> bool:
    return "generate" in _run_status(settings, tag).get("completed_stages", [])


def _advance_current(settings: Settings, state: Dict[str, Any], now: datetime) -> None:
    current: Dict[str, Any] = state["current"]
    tag: str = current["tag"]
    if not _setup_is_complete(settings, tag):
        if poll_job(current["setup_job_id"]) is None:
            started = datetime.fromisoformat(current["started_at"])
            if now - started < SETUP_WAIT_LIMIT:
                logger.info("Run %s: waiting for its setup", tag)
                return
            cancel_job(current["setup_job_id"])
        # Look again: the setup may have finished since the first look.
        if not _setup_is_complete(settings, tag):
            _finish(settings, state, "setup_failed", now)
            if current["attempt"] < SETUP_ATTEMPTS:
                logger.warning("The setup of %s failed; trying once more", tag)
                start_run(settings, state, now, attempt=current["attempt"] + 1)
            return

    subprocess.run(
        [sys.executable, "-m", "tests.cfg_suite.automation"]
        + ["--config", settings.suite_config, "--no-wait", "--tag", tag],
        cwd=settings.zppy_clone,
        check=False,
    )
    status = _run_status(settings, tag)
    if automation._is_finished(status):
        _finish(settings, state, str(status["stage"]), now)


def _finish(
    settings: Settings, state: Dict[str, Any], result: str, now: datetime
) -> None:
    """Record a run's result, share its files, and drop old environments."""
    tag: str = state["current"]["tag"]
    history: List[Dict[str, Any]] = state.setdefault("history", [])
    history.append({"tag": tag, "result": result, "finished_at": now.isoformat()})
    state["current"] = None
    _write_state(settings, state)
    logger.info("Run %s finished: %s", tag, result)

    root: str = settings.layout(tag).root
    if os.path.isdir(root):
        # Some of the files do not inherit the shared directory's group.
        _try(["chgrp", "-R", settings.group, root])
        _try(["chmod", "-R", "g+rwX", root])
    _remove_old_environments(settings, state)


def _remove_old_environments(settings: Settings, state: Dict[str, Any]) -> None:
    """Remove the environments of all but this schedule's newest runs."""
    keep: int = max(1, settings.keep_envs)
    old = [entry for entry in state["history"][:-keep] if not entry.get("envs_removed")]
    if not old:
        return
    try:
        listing = json.loads(run_command(["conda", "env", "list", "--json"]))
    except (CommandError, ValueError) as error:
        logger.warning("Could not list the environments: %s", error)
        return
    for entry in old:
        removed: bool = True
        for prefix in listing.get("envs", []):
            name: str = os.path.basename(prefix)
            if name.startswith("test-") and name.endswith(f"-{entry['tag']}"):
                removed &= _try(["conda", "env", "remove", "-y", "-p", prefix])
        entry["envs_removed"] = removed
    _write_state(settings, state)


def _update_clones(settings: Settings) -> None:
    """Restore clones that a scratch purge removed, and update zppy's own.

    The run fetches the commits it tests itself; zppy's clone is updated because
    the test framework runs from it.
    """
    for spec in REPO_SPECS:
        path: str = os.path.join(settings.repo_root, spec.clone_dirname)
        if not os.path.isdir(os.path.join(path, ".git")):
            run_command(["git", "clone", CLONE_URLS[spec.name], path])
    _try(["git", "-C", settings.zppy_clone, "pull", "--ff-only"])


def _setup_script(settings: Settings, tag: str) -> str:
    log_path: str = os.path.join(settings.log_dir, f"setup_{tag}.log")
    return f"""#!/bin/bash
#SBATCH --job-name=zppy_cfg_suite_setup
#SBATCH --account={settings.account}
#SBATCH --qos=shared
#SBATCH --constraint=cpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=16G
#SBATCH --time=02:00:00
#SBATCH --output={log_path}

set -e
umask 002
source {settings.conda_profile}
conda activate {settings.controller_env}
cd {settings.zppy_clone}
python -m tests.cfg_suite.automation \\
    --config {settings.suite_config} --new-tag {tag} --stop-after generate
"""


def describe(settings: Settings, now: datetime) -> str:
    """Describe the current run, recent results, and the next start."""
    state = _read_state(settings)
    lines: List[str] = []
    current = state.get("current")
    if current:
        tag: str = current["tag"]
        status = _run_status(settings, tag)
        lines.append(f"Current run: {tag}")
        if _setup_is_complete(settings, tag):
            lines.append(f"  Stage:   {status.get('stage')}")
            if status.get("waiting_for"):
                lines.append(f"  Waiting: {status['waiting_for']}")
        else:
            lines.append(f"  Stage:   setup (job {current['setup_job_id']})")
        lines.append(f"  Results: {settings.layout(tag).root}")
    else:
        lines.append("No run is active.")

    history = state.get("history") or []
    if history:
        lines.append("Recent runs, newest first:")
    for entry in history[-5:][::-1]:
        root = settings.layout(entry["tag"]).root
        lines.append(f"  {entry['tag']}  {entry['result']}  {root}")

    if scrontab.is_installed():
        following = latest_slot(settings, now) + timedelta(days=7)
        lines.append(f"Next start: {following:%a %b %d %Y %H:%M} Pacific")
    else:
        lines.append("The schedule is not installed.")
    return "\n".join(lines)


def _run_status(settings: Settings, tag: str) -> Dict[str, Any]:
    path: str = settings.layout(tag).status
    return read_json_object(path) if os.path.isfile(path) else {}


def _read_state(settings: Settings) -> Dict[str, Any]:
    if not os.path.isfile(settings.state_path):
        return {}
    # Not read_json_object: a damaged file must stop the schedule, not look like
    # one with no active run and start another.
    with open(settings.state_path, encoding="utf-8") as stream:
        return json.load(stream)


def _write_state(settings: Settings, state: Dict[str, Any]) -> None:
    write_json(settings.state_path, state)


def _try(command: List[str]) -> bool:
    try:
        run_command(command)
    except CommandError as error:
        logger.warning("%s", error)
        return False
    return True


@contextmanager
def _lock(settings: Settings) -> Iterator[bool]:
    """Hold the schedule's lock, yielding False if another visit has it."""
    with open(os.path.join(settings.state_dir, "schedule.lock"), "w") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def main(argv: Sequence[str] | None = None) -> int:
    """Run one schedule command."""
    parser = argparse.ArgumentParser(
        prog="perlmutter-controller.sh SETTINGS",
        description="Run the cfg suite every week on Perlmutter.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="advance",
        choices=("advance", "status", "start", "logs", "install", "remove"),
    )
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s"
    )
    try:
        settings = Settings.from_environment(os.environ)
    except ValueError as error:
        parser.error(str(error))
    now: datetime = datetime.now(PACIFIC)

    if args.command == "status":
        print(describe(settings, now))
    elif args.command == "logs":
        path = os.path.join(settings.log_dir, scrontab.LOG_NAME)
        subprocess.run(["tail", "-n", "100", path], check=False)
    elif args.command == "install":
        scrontab.install(
            os.environ["CONTROLLER_CONFIG"], settings.account, settings.log_dir
        )
        print(describe(settings, now))
    elif args.command == "remove":
        scrontab.remove()
        print("The schedule was removed. Running jobs and results are untouched.")
    else:
        with _lock(settings) as acquired:
            if not acquired:
                logger.info("Another visit is active")
                return 0 if args.command == "advance" else 1
            if args.command == "advance":
                advance(settings, now)
                return 0
            state = _read_state(settings)
            if state.get("current"):
                logger.error("Run %s is still active", state["current"]["tag"])
                return 1
            start_run(settings, state, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
