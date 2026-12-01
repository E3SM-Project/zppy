import configparser
import os
from typing import List

import pytest
from configobj import ConfigObj
from validate import Validator

import zppy.utils
from zppy.__main__ import _set_scheduler
from zppy.scheduler import FluxScheduler, SlurmScheduler, flux_duration, get_scheduler
from zppy.utils import DependencySkipError, initialize_template, submit_script

TEMPLATE_DIR = os.path.join("zppy", "templates")
DEFAULT_INI = os.path.join("zppy", "defaults", "default.ini")

HEADER_CONTEXT = {
    "machine": "pm-cpu",
    "prefix": "my_task",
    "account": "my_account",
    "nodes": 1,
    "scriptDir": "/script/dir",
    "walltime": "01:00:00",
    "reservation": "",
    "partition": "",
    "qos": "regular",
    "constraint": "cpu",
    "mail_type": "",
    "mail_user": "",
}


class FakePopen(object):
    """Stand-in for subprocess.Popen that records submit commands."""

    commands: List[List[str]] = []
    stdout = b"Submitted batch job 12345\n"
    returncode = 0

    def __init__(self, args, stdout=None, stderr=None):
        FakePopen.commands.append(args)

    def communicate(self):
        return FakePopen.stdout, b""


@pytest.fixture
def fake_sbatch(monkeypatch):
    FakePopen.commands = []
    FakePopen.stdout = b"Submitted batch job 12345\n"
    FakePopen.returncode = 0
    monkeypatch.setattr(zppy.utils, "Popen", FakePopen)
    monkeypatch.setattr(zppy.utils.time, "sleep", lambda seconds: None)
    return FakePopen


def _render(template_name, **context):
    # the same template environment, with its filters, that zppy itself uses
    template, _ = initialize_template(
        {"default": {"templateDir": TEMPLATE_DIR}}, template_name
    )
    return template.render(**context)


def _write_status(path, text):
    with open(path, "w") as f:
        f.write(text)
    return str(path)


# Scheduler ###################################################################


def test_get_scheduler_slurm():
    assert isinstance(get_scheduler("slurm"), SlurmScheduler)


def test_get_scheduler_unsupported():
    with pytest.raises(ValueError, match="Unsupported scheduler 'pbs'"):
        get_scheduler("pbs")


def test_slurm_submit_command_without_dependencies():
    command = SlurmScheduler().get_submit_command("job.bash", "NONE", [])
    assert command == "sbatch --export=NONE job.bash"


def test_slurm_submit_command_with_dependencies():
    command = SlurmScheduler().get_submit_command("job.bash", "ALL", ["101", "102"])
    assert command == "sbatch --export=ALL --dependency=afterok:101:102 job.bash"


def test_slurm_parse_job_id():
    assert SlurmScheduler().parse_job_id("Submitted batch job 12345") == "12345"


def test_slurm_parse_job_id_rejects_other_output():
    with pytest.raises(ValueError):
        SlurmScheduler().parse_job_id("sbatch: error: invalid account")


# submit_script ###############################################################


def test_submit_script_without_dependencies(tmp_path, fake_sbatch):
    status_file = str(tmp_path / "task.status")
    job_ids_file = str(tmp_path / "jobids.txt")
    jobid = submit_script("task.bash", status_file, "NONE", job_ids_file)
    assert jobid == "12345"
    assert fake_sbatch.commands == [["sbatch", "--export=NONE", "task.bash"]]
    with open(status_file) as f:
        assert f.read() == "WAITING 12345\n"
    with open(job_ids_file) as f:
        assert f.read() == "12345\n"


def test_submit_script_waits_on_pending_dependencies(tmp_path, fake_sbatch):
    done = _write_status(tmp_path / "done.status", "OK\n")
    waiting = _write_status(tmp_path / "waiting.status", "WAITING 101\n")
    running = _write_status(tmp_path / "running.status", "RUNNING 102\n")
    submit_script(
        "task.bash",
        str(tmp_path / "task.status"),
        "NONE",
        str(tmp_path / "jobids.txt"),
        dependFiles=[done, waiting, running],
    )
    assert fake_sbatch.commands == [
        ["sbatch", "--export=NONE", "--dependency=afterok:101:102", "task.bash"]
    ]


def test_submit_script_keeps_job_ids_as_strings(tmp_path, fake_sbatch):
    # Not every scheduler uses integer job ids, so they must pass through
    # unchanged rather than be converted with int().
    waiting = _write_status(tmp_path / "waiting.status", "WAITING 0123.server\n")
    fake_sbatch.stdout = b"Submitted batch job 0456\n"
    status_file = str(tmp_path / "task.status")
    jobid = submit_script(
        "task.bash",
        status_file,
        "NONE",
        str(tmp_path / "jobids.txt"),
        dependFiles=[waiting],
    )
    assert jobid == "0456"
    assert "--dependency=afterok:0123.server" in fake_sbatch.commands[0]
    with open(status_file) as f:
        assert f.read() == "WAITING 0456\n"


def test_submit_script_skips_after_failed_dependency(tmp_path, fake_sbatch, capsys):
    failed = _write_status(tmp_path / "failed.status", "ERROR (1)\n")
    status_file = tmp_path / "task.status"
    jobid = submit_script(
        "task.bash",
        str(status_file),
        "NONE",
        str(tmp_path / "jobids.txt"),
        dependFiles=[failed],
    )
    assert jobid is None
    assert fake_sbatch.commands == []
    assert not status_file.exists()
    assert "skipping because dependency says 'ERROR'" in capsys.readouterr().out


def test_submit_script_skips_after_missing_dependency(tmp_path, fake_sbatch):
    jobid = submit_script(
        "task.bash",
        str(tmp_path / "task.status"),
        "NONE",
        str(tmp_path / "jobids.txt"),
        dependFiles=[str(tmp_path / "missing.status")],
    )
    assert jobid is None
    assert fake_sbatch.commands == []


def test_submit_script_fails_on_dependency_skip(tmp_path, fake_sbatch):
    failed = _write_status(tmp_path / "failed.status", "ERROR (1)\n")
    with pytest.raises(DependencySkipError):
        submit_script(
            "task.bash",
            str(tmp_path / "task.status"),
            "NONE",
            str(tmp_path / "jobids.txt"),
            dependFiles=[failed],
            fail_on_dependency_skip=True,
        )


@pytest.mark.parametrize(
    "stdout, returncode",
    [
        (b"sbatch: error: Batch job submission failed\n", 0),
        (b"Submitted batch job 12345\n", 1),
    ],
)
def test_submit_script_raises_when_submission_fails(
    tmp_path, fake_sbatch, stdout, returncode
):
    fake_sbatch.stdout = stdout
    fake_sbatch.returncode = returncode
    status_file = tmp_path / "task.status"
    with pytest.raises(RuntimeError, match="Problem submitting script"):
        submit_script(
            "task.bash", str(status_file), "NONE", str(tmp_path / "jobids.txt")
        )
    assert not status_file.exists()


def test_submit_script_rejects_unsupported_scheduler(tmp_path, fake_sbatch):
    with pytest.raises(ValueError, match="Unsupported scheduler"):
        submit_script(
            "task.bash",
            str(tmp_path / "task.status"),
            "NONE",
            str(tmp_path / "jobids.txt"),
            scheduler="pbs",
        )
    assert fake_sbatch.commands == []


# Templates ###################################################################


@pytest.mark.parametrize("scheduler", [None, "slurm"])
def test_batch_header_renders_slurm_header(scheduler):
    context = dict(HEADER_CONTEXT)
    if scheduler is not None:
        context["scheduler"] = scheduler
    expected = _render("inclusions/slurm_header.bash", **HEADER_CONTEXT)
    assert _render("inclusions/batch_header.bash", **context) == expected


@pytest.mark.parametrize("scheduler", [None, "slurm"])
def test_boilerplate_slurm_job_id(scheduler):
    context = {"debug": False, "scriptDir": "/script/dir", "prefix": "my_task"}
    if scheduler is not None:
        context["scheduler"] = scheduler
    rendered = _render("inclusions/boilerplate.bash", **context)
    assert "\nid=${SLURM_JOBID}\n" in rendered


# Configuration ###############################################################


def _validate(default_lines):
    config = ConfigObj(
        ["[default]", "case = my_case", "input = /in", "output = /out"] + default_lines,
        configspec=DEFAULT_INI,
    )
    return config, config.validate(Validator())


def test_scheduler_defaults_to_inferred():
    # empty means "the scheduler mache lists for the machine"
    config, result = _validate([])
    assert result is True
    assert config["default"]["scheduler"] == ""


def test_scheduler_accepts_flux():
    config, result = _validate(['scheduler = "flux"'])
    assert result is True
    assert config["default"]["scheduler"] == "flux"


def test_scheduler_rejects_unsupported_value():
    _, result = _validate(['scheduler = "pbs"'])
    assert result is not True
    assert result["default"]["scheduler"] is not True


# Flux ########################################################################


def test_get_scheduler_flux():
    assert isinstance(get_scheduler("flux"), FluxScheduler)


def test_flux_submit_command_cleans_environment():
    command = FluxScheduler().get_submit_command("job.bash", "NONE", [])
    assert command == (
        "env FLUX_F58_FORCE_ASCII=1 flux batch --env=-* --env=HOME --env=USER "
        "--env=LOGNAME --env=FLUX_F58_FORCE_ASCII=1 job.bash"
    )


def test_flux_submit_command_export_all_with_dependencies():
    command = FluxScheduler().get_submit_command("job.bash", "ALL", ["f1", "f2"])
    assert command == (
        "env FLUX_F58_FORCE_ASCII=1 flux batch "
        "--dependency=afterok:f1 --dependency=afterok:f2 job.bash"
    )


def test_flux_parse_job_id():
    assert FluxScheduler().parse_job_id("f3oQqL9R6GJ3") == "f3oQqL9R6GJ3"


@pytest.mark.parametrize("output", ["", "flux-batch: ERROR: unknown queue"])
def test_flux_parse_job_id_rejects_other_output(output):
    with pytest.raises(ValueError):
        FluxScheduler().parse_job_id(output)


def test_submit_script_flux(tmp_path, fake_sbatch):
    waiting = _write_status(tmp_path / "waiting.status", "WAITING f3oQqL9R6GJ3\n")
    fake_sbatch.stdout = b"f4AbCdEfGhJk\n"
    status_file = str(tmp_path / "task.status")
    jobid = submit_script(
        "task.bash",
        status_file,
        "NONE",
        str(tmp_path / "jobids.txt"),
        dependFiles=[waiting],
        scheduler="flux",
    )
    assert jobid == "f4AbCdEfGhJk"
    command = fake_sbatch.commands[0]
    assert command[:4] == ["env", "FLUX_F58_FORCE_ASCII=1", "flux", "batch"]
    assert "--dependency=afterok:f3oQqL9R6GJ3" in command
    assert command[-1] == "task.bash"
    with open(status_file) as f:
        assert f.read() == "WAITING f4AbCdEfGhJk\n"


@pytest.mark.parametrize(
    "walltime, expected",
    [
        ("02:00:00", "7200s"),
        ("00:30:00", "1800s"),
        ("6:00:00", "21600s"),
        ("1-00:00:00", "86400s"),
        ("45:30", "2730s"),
        ("30", "1800s"),
    ],
)
def test_flux_duration(walltime, expected):
    assert flux_duration(walltime) == expected


def test_flux_duration_rejects_bad_walltime():
    with pytest.raises(ValueError):
        flux_duration("1:2:3:4")


def test_flux_header():
    context = dict(HEADER_CONTEXT, scheduler="flux", machine="tuo")
    context.update(account="e3smtest", partition="pdebug", walltime="00:30:00")
    assert _render("inclusions/batch_header.bash", **context) == (
        "# Running on tuo\n"
        "\n"
        "#flux: --job-name=my_task\n"
        "#flux: --bank=e3smtest\n"
        "#flux: --nodes=1\n"
        "#flux: --output=/script/dir/my_task.o{{id}}\n"
        "#flux: --exclusive\n"
        "#flux: --time-limit=1800s\n"
        "#flux: --queue=pdebug\n"
    )


def test_flux_header_without_queue():
    context = dict(HEADER_CONTEXT, scheduler="flux", partition="")
    assert "--queue" not in _render("inclusions/batch_header.bash", **context)


def test_boilerplate_flux_job_id():
    context = {
        "debug": False,
        "scriptDir": "/script/dir",
        "prefix": "my_task",
        "scheduler": "flux",
    }
    rendered = _render("inclusions/boilerplate.bash", **context)
    assert "\nid=${FLUX_ENCLOSING_ID}\n" in rendered


class FakeMachineInfo(object):
    """The parts of mache's MachineInfo that _set_scheduler reads."""

    def __init__(self, parallel):
        self.config = configparser.ConfigParser()
        self.config.add_section("parallel")
        for key, value in parallel.items():
            self.config.set("parallel", key, value)


def _scheduler_config(**default):
    values = {
        "scheduler": "",
        "partition": "",
        "mail_type": "",
        "mail_user": "",
        "reservation": "",
        "constraint": "",
    }
    values.update(default)
    return {"default": values}


def test_set_scheduler_infers_flux_and_queue():
    machine_info = FakeMachineInfo({"system": "flux", "queues": "pbatch, pdebug"})
    config = _scheduler_config()
    _set_scheduler(machine_info, config)
    assert config["default"]["scheduler"] == "flux"
    assert config["default"]["partition"] == "pbatch"


def test_set_scheduler_keeps_requested_queue():
    machine_info = FakeMachineInfo({"system": "flux", "queues": "pbatch, pdebug"})
    config = _scheduler_config(partition="pdebug")
    _set_scheduler(machine_info, config)
    assert config["default"]["partition"] == "pdebug"


@pytest.mark.parametrize("system", ["slurm", "pbs", "single_node"])
def test_set_scheduler_uses_slurm_otherwise(system):
    # zppy does not support PBS, so those machines keep using Slurm as they
    # did before the scheduler parameter existed
    machine_info = FakeMachineInfo({"system": system, "partitions": "batch"})
    config = _scheduler_config(partition="batch")
    _set_scheduler(machine_info, config)
    assert config["default"]["scheduler"] == "slurm"
    assert config["default"]["partition"] == "batch"


def test_set_scheduler_without_parallel_section():
    machine_info = FakeMachineInfo({})
    machine_info.config.remove_section("parallel")
    config = _scheduler_config()
    _set_scheduler(machine_info, config)
    assert config["default"]["scheduler"] == "slurm"


def test_set_scheduler_explicit_value_wins():
    machine_info = FakeMachineInfo({"system": "flux", "queues": "pbatch"})
    config = _scheduler_config(scheduler="slurm")
    _set_scheduler(machine_info, config)
    assert config["default"]["scheduler"] == "slurm"
    assert config["default"]["partition"] == ""


def test_set_scheduler_warns_about_unsupported_flux_options(caplog):
    machine_info = FakeMachineInfo({"system": "flux", "queues": "pbatch"})
    config = _scheduler_config(mail_type="FAIL")
    _set_scheduler(machine_info, config)
    assert "mail_type is not supported with the Flux scheduler" in caplog.text


@pytest.mark.parametrize("scheduler, expected", [("flux", True), ("slurm", False)])
def test_boilerplate_stdin_is_dev_null_only_for_flux(scheduler, expected):
    # Flux leaves stdin unreadable, and ncclimo reads stdin when it is not a
    # terminal, so Flux jobs get /dev/null as Slurm jobs already do
    context = {
        "debug": False,
        "scriptDir": "/script/dir",
        "prefix": "my_task",
        "scheduler": scheduler,
    }
    rendered = _render("inclusions/boilerplate.bash", **context)
    assert ("\nexec < /dev/null\n" in rendered) is expected


def test_flux_nco_calls_do_not_wait_on_stdin():
    # ncclimo and ncremap only recognize Slurm and PBS batch jobs. Under Flux
    # they wait for an input file list on any stdin that is not a terminal,
    # so every call that does not pipe its file list in needs --no_stdin.
    for name in sorted(os.listdir(TEMPLATE_DIR)):
        if not name.endswith(".bash"):
            continue
        with open(os.path.join(TEMPLATE_DIR, name)) as f:
            for number, line in enumerate(f, start=1):
                if "run_nco ncclimo" not in line and "run_nco ncremap" not in line:
                    continue
                if line.lstrip().startswith("#") or "| run_nco" in line:
                    continue
                assert "--no_stdin" in line, f"{name}:{number}: {line.strip()}"
