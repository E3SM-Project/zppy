import os
from typing import List

import jinja2
import pytest
from configobj import ConfigObj
from validate import Validator

import zppy.utils
from zppy.scheduler import SlurmScheduler, get_scheduler
from zppy.utils import DependencySkipError, submit_script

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
    loader = jinja2.FileSystemLoader(searchpath=TEMPLATE_DIR)
    env = jinja2.Environment(loader=loader)
    return env.get_template(template_name).render(**context)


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


def test_scheduler_defaults_to_slurm():
    config, result = _validate([])
    assert result is True
    assert config["default"]["scheduler"] == "slurm"


def test_scheduler_rejects_unsupported_value():
    _, result = _validate(['scheduler = "pbs"'])
    assert result is not True
    assert result["default"]["scheduler"] is not True
