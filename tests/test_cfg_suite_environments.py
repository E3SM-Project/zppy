"""Tests for how a run's environments are built and reproduced.

Three modes matter, because a difference in results is only attributable if one
of code and dependencies was held fixed:

* ``dev`` solves each repository's dev.yml afresh -- differences may come from
  either.
* ``baseline`` rebuilds the environment the baseline was produced with, so a
  difference is attributable to code.
* ``unified`` runs a task from the released E3SM-Unified environment.
"""

import os
from typing import List, Sequence

import pytest

from tests.cfg_suite import environments, provenance
from tests.cfg_suite.environments import (
    ENV_TYPE_BASELINE,
    ENV_TYPE_DEV,
    ENV_TYPE_UNIFIED,
    Environment,
)
from tests.cfg_suite.params import MACHINE_PROFILES, REPO_SPECS_BY_NAME
from tests.cfg_suite.worktrees import Checkout

EXPORTED = """name: test-e3sm_diags-main-20260901_000001
channels:
  - conda-forge
dependencies:
  - python=3.13.1
  - xarray=2025.1.0
  - pip:
    - e3sm-diags==3.0.0
"""


@pytest.fixture
def checkout(tmp_path) -> Checkout:
    path = tmp_path / "worktree"
    path.mkdir()
    return Checkout(
        name="e3sm_diags",
        source_repo=str(tmp_path / "clone"),
        path=str(path),
        sha="a" * 40,
        short_sha="a" * 8,
        branch="main",
        remote="upstream",
    )


def _record(monkeypatch, calls):
    monkeypatch.setattr(
        environments,
        "run_command",
        lambda args, **kwargs: calls.append(list(args)) or "",
    )
    monkeypatch.setattr(environments, "environment_exists", lambda name: False)


def test_dev_solves_the_repository_env_file(monkeypatch, checkout) -> None:
    calls: List[List[str]] = []
    _record(monkeypatch, calls)

    environments.create_environment(
        REPO_SPECS_BY_NAME["e3sm_diags"], checkout, "20260918_000001", "/conda.sh"
    )

    created = [c for c in calls if c[:3] == ["conda", "env", "create"]]
    assert created[0][:5] == ["conda", "env", "create", "-f", "conda-env/dev.yml"]


def test_mpas_analysis_uses_dev_spec_not_dev_yml(monkeypatch, checkout) -> None:
    calls: List[List[str]] = []
    _record(monkeypatch, calls)

    environments.create_environment(
        REPO_SPECS_BY_NAME["mpas_analysis"], checkout, "tag", "/conda.sh"
    )

    # MPAS-Analysis pins its environment differently from the others.
    assert ["conda", "create"] == calls[0][:2]
    # dev-spec.txt cannot name channels, and an operator's condarc may list
    # only `defaults`, where MPAS-Analysis's dependencies do not exist.
    assert calls[0][calls[0].index("-c") + 1] == "conda-forge"
    assert "--override-channels" in calls[0]
    assert "--strict-channel-priority" in calls[0]
    assert "dev-spec.txt" in calls[0]


def test_baseline_rebuilds_from_the_exported_environment(
    monkeypatch, checkout, tmp_path
) -> None:
    exported = tmp_path / "e3sm_diags.yml"
    exported.write_text(EXPORTED)
    calls: List[List[str]] = []
    _record(monkeypatch, calls)

    environments.create_environment(
        REPO_SPECS_BY_NAME["e3sm_diags"],
        checkout,
        "tag",
        "/conda.sh",
        environment_file=str(exported),
    )

    created = [c for c in calls if c[:3] == ["conda", "env", "create"]]
    # Dependencies come from the baseline, not from a fresh solve.
    assert str(exported) in created[0]
    assert "conda-env/dev.yml" not in " ".join(created[0])


def test_baseline_still_installs_the_code_under_test(
    monkeypatch, checkout, tmp_path
) -> None:
    exported = tmp_path / "e3sm_diags.yml"
    exported.write_text(EXPORTED)
    calls: List[List[str]] = []
    _record(monkeypatch, calls)

    environments.create_environment(
        REPO_SPECS_BY_NAME["e3sm_diags"],
        checkout,
        "tag",
        "/conda.sh",
        environment_file=str(exported),
    )

    # The whole point: baseline dependencies, the revision under test.
    installs = [c for c in calls if "pip" in c and "install" in c]
    assert installs, "the worktree must still be installed"


def test_missing_export_explains_why(monkeypatch, checkout, tmp_path) -> None:
    _record(monkeypatch, [])
    with pytest.raises(FileNotFoundError, match="predates environment exports"):
        environments.create_environment(
            REPO_SPECS_BY_NAME["e3sm_diags"],
            checkout,
            "tag",
            "/conda.sh",
            environment_file=str(tmp_path / "absent.yml"),
        )


def test_existing_environment_is_not_silently_reused(monkeypatch, checkout) -> None:
    monkeypatch.setattr(environments, "run_command", lambda args, **kwargs: "")
    monkeypatch.setattr(environments, "environment_exists", lambda name: True)

    with pytest.raises(FileExistsError, match="already exists"):
        environments.create_environment(
            REPO_SPECS_BY_NAME["e3sm_diags"], checkout, "tag", "/conda.sh"
        )


def test_nominated_environment_is_reused_and_reinstalled(monkeypatch, checkout) -> None:
    calls: List[List[str]] = []
    _record(monkeypatch, calls)

    environment = environments.create_environment(
        REPO_SPECS_BY_NAME["e3sm_diags"],
        checkout,
        "tag",
        "/conda.sh",
        existing_env="my-env",
    )

    assert environment.reused
    assert environment.name == "my-env"
    # Reused or not, the code under test is installed from the worktree.
    assert any("pip" in c and "install" in c for c in calls)


def test_unified_tasks_get_the_machine_activation_command() -> None:
    machine = MACHINE_PROFILES["chrysalis"]
    environment = environments.unified_environment("mpas_analysis", machine)
    assert environment.env_type == ENV_TYPE_UNIFIED
    assert environment.activation_command == machine.unified_env_cmd
    assert "e3sm-unified" in environment.activation_command


def test_task_environment_commands_cover_every_task() -> None:
    machine = MACHINE_PROFILES["chrysalis"]
    built = {
        name: Environment(name, ENV_TYPE_DEV, f"env-{name}", f"activate env-{name}")
        for name in REPO_SPECS_BY_NAME
    }
    by_task = environments.environments_by_task(built, machine)

    assert by_task["e3sm_diags"].activation_command == "activate env-e3sm_diags"
    # zppy-interfaces backs two tasks.
    assert by_task["global_time_series"] is by_task["pcmdi_diags"]
    # livvkit has no dev repo of its own.
    assert by_task["livvkit"].activation_command == machine.unified_env_cmd


def test_run_args_run_inside_the_environment() -> None:
    environment = Environment("zppy", ENV_TYPE_DEV, "env-zppy", "activate")
    assert environment.run_args(["zppy", "-c", "x.cfg"]) == [
        "conda",
        "run",
        "--no-capture-output",
        "-n",
        "env-zppy",
        "zppy",
        "-c",
        "x.cfg",
    ]
    unified = Environment("livvkit", ENV_TYPE_UNIFIED, "", "source u.sh")
    assert unified.run_args(["python", "-m", "pytest"]) == [
        "bash",
        "-c",
        'source u.sh && export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" '
        "&& exec python -m pytest",
    ]
    assert (
        "from zppy.__main__ import main; main()"
        in unified.run_args(["zppy", "-c", "x.cfg"])[2]
    )
    assert "export PYTHONPATH" not in unified.run_args(["zppy", "-c", "x.cfg"])[2]


def test_apply_dependency_pins_uses_the_selected_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: List[List[str]] = []

    def record_call(args: Sequence[str], **kwargs: object) -> str:
        calls.append(list(args))
        return ""

    monkeypatch.setattr(
        environments,
        "run_command",
        record_call,
    )
    environment = Environment("e3sm_diags", ENV_TYPE_DEV, "diags-env", "activate")

    environments.apply_dependency_pins(environment, ["xarray==2025.1.0"])

    assert calls == [
        [
            "conda",
            "run",
            "--no-capture-output",
            "-n",
            "diags-env",
            "conda",
            "install",
            "-n",
            "diags-env",
            "--yes",
            "xarray==2025.1.0",
        ]
    ]


def test_environment_from_status_restores_a_resumed_run() -> None:
    machine = MACHINE_PROFILES["chrysalis"]
    dev = environments.environment_from_status(
        "zppy",
        {"environment": "test-zppy-main-t", "environment_type": ENV_TYPE_DEV},
        machine,
        "/conda.sh",
    )
    assert dev.name == "test-zppy-main-t"
    assert dev.activation_command == "source /conda.sh; conda activate test-zppy-main-t"

    unified = environments.environment_from_status(
        "e3sm_diags", {"environment_type": ENV_TYPE_UNIFIED}, machine, "/conda.sh"
    )
    assert unified.activation_command == machine.unified_env_cmd


def test_activation_sources_the_profile_first() -> None:
    # Task scripts are not login shells, so `conda activate` alone would fail.
    command = environments.activation_command("/home/me/conda.sh", "my-env")
    assert command.index("source /home/me/conda.sh") < command.index("conda activate")


def test_export_writes_a_reconstructible_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(provenance, "run_command", lambda *a, **k: EXPORTED)
    environment = Environment("e3sm_diags", ENV_TYPE_DEV, "my-env", "activate")

    written = provenance.export_environment_file(
        environment, str(tmp_path / "environments" / "e3sm_diags.yml")
    )

    # `conda list` output cannot rebuild an environment; this can.
    assert "dependencies:" in open(written).read()


def test_export_skips_unified(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(provenance, "run_command", lambda *a, **k: EXPORTED)
    environment = Environment("livvkit", ENV_TYPE_UNIFIED, "", "source unified.sh")

    # E3SM-Unified is versioned and loaded by its own script; a snapshot of it
    # is not something anything rebuilds from.
    assert (
        provenance.export_environment_file(environment, str(tmp_path / "x.yml")) == ""
    )


def test_export_failure_does_not_abort_the_run(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(provenance, "run_command", lambda *a, **k: "")
    environment = Environment("zppy", ENV_TYPE_DEV, "my-env", "activate")

    # Hours of compute have already been spent by this point.
    assert (
        provenance.export_environment_file(environment, str(tmp_path / "x.yml")) == ""
    )
    assert not os.path.exists(tmp_path / "x.yml")


def test_ilamb_is_described_but_not_given_an_environment_command() -> None:
    # It runs in the cfg's default environment, E3SM-Unified, and its template
    # has no environment_commands of its own. Giving it one would change every
    # generated cfg; leaving it out of the descriptions made "changes since the
    # baseline" show ILAMB going from a version to unknown.
    machine = MACHINE_PROFILES["chrysalis"]

    generation = environments.environments_by_task({}, machine)
    description = environments.environments_by_task(
        {}, machine, include_default_environment=True
    )

    assert "ilamb" not in generation
    assert "livvkit" in generation
    assert description["ilamb"].env_type == ENV_TYPE_UNIFIED
    assert set(description) == set(generation) | {"ilamb"}


def test_a_failed_reexport_keeps_the_exports_the_run_already_has(
    monkeypatch, tmp_path
) -> None:
    # The environment is gone when an old run's report is re-rendered; its
    # export is what baseline mode rebuilds from.
    monkeypatch.setattr(provenance, "run_command", lambda *a, **k: "")
    environment = Environment("zppy", ENV_TYPE_DEV, "my-env", "activate")
    destination = tmp_path / "environments" / "zppy.yml"
    destination.parent.mkdir()
    destination.write_text(EXPORTED)

    assert provenance.export_environment_file(environment, str(destination)) == ""
    assert destination.read_text() == EXPORTED


def test_env_types_are_the_three_documented_modes() -> None:
    assert set(environments.ENV_TYPES) == {
        ENV_TYPE_DEV,
        ENV_TYPE_UNIFIED,
        ENV_TYPE_BASELINE,
    }


def test_mamba_creates_the_environment_when_asked(monkeypatch, checkout) -> None:
    calls: List[List[str]] = []
    _record(monkeypatch, calls)
    environments.create_environment(
        REPO_SPECS_BY_NAME["e3sm_diags"], checkout, "tag", "/conda.sh", solver="mamba"
    )
    created = [c for c in calls if c[1:3] == ["env", "create"]]
    assert created[0] == [
        "mamba",
        "env",
        "create",
        "-f",
        "conda-env/dev.yml",
        "-n",
        created[0][6],
        "--yes",
    ]
    # Installing the code under test still goes through conda.
    assert any(c[:2] == ["conda", "run"] for c in calls)


def test_a_missing_mamba_falls_back_to_conda(monkeypatch) -> None:
    monkeypatch.setattr(environments.shutil, "which", lambda name: None)
    assert environments.resolve_solver("mamba") == "conda"
    monkeypatch.setattr(environments.shutil, "which", lambda name: "/bin/mamba")
    assert environments.resolve_solver("mamba") == "mamba"
    assert environments.resolve_solver("conda") == "conda"


def test_no_repository_defaults_to_a_retired_branch() -> None:
    # MPAS-Analysis retired develop for main; a default naming a branch that no
    # longer exists fails a fresh clone, and silently tests a stale local copy
    # in an older one.
    assert REPO_SPECS_BY_NAME["mpas_analysis"].default_branch == "main"
    assert "develop" not in {
        spec.default_branch for spec in REPO_SPECS_BY_NAME.values()
    }


def test_machine_scratch_directories_exist_on_their_machines() -> None:
    # /lcrc/globalscratch is gone from Chrysalis.
    for machine in MACHINE_PROFILES.values():
        assert "globalscratch" not in machine.scratch_template
    assert (
        MACHINE_PROFILES["chrysalis"].scratch_workspace("me")
        == "/lcrc/group/e3sm/me/scratch/chrys"
    )
