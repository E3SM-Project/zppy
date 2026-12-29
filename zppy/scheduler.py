"""Batch schedulers that zppy can submit jobs to.

Each scheduler knows how to submit a job script, how to express that a job
must wait for others to succeed, and how to read the id of the job it
submitted. The job script headers live in the templates
(``templates/inclusions/<name>_header.bash``), chosen by the ``scheduler``
parameter.

Job ids are kept as strings, since not every scheduler uses integers: PBS
ids look like ``12345.server`` and Flux ids like ``f3oQqL9R6GJ3``.
"""

from typing import Dict, List, Type


class Scheduler(object):
    """A batch scheduler zppy submits jobs to."""

    # The value of the ``scheduler`` parameter that selects this scheduler
    name: str = ""

    def get_submit_command(
        self, script_file: str, export: str, dependency_ids: List[str]
    ) -> str:
        """
        Get the command that submits a job script.

        Parameters
        ----------
        script_file : str
            The job script to submit.

        export : str
            Which environment variables the job inherits: ``"NONE"`` or
            ``"ALL"``.

        dependency_ids : list of str
            Ids of jobs that must finish successfully before this one starts.

        Returns
        -------
        command : str
            The submit command, to be split with ``shlex.split()``.
        """
        raise NotImplementedError

    def parse_job_id(self, output: str) -> str:
        """
        Get the id of the submitted job from the submit command's output.

        Raises
        ------
        ValueError
            If the output does not name a submitted job.
        """
        raise NotImplementedError


class SlurmScheduler(Scheduler):
    """Slurm: jobs are submitted with ``sbatch``."""

    name = "slurm"

    def get_submit_command(
        self, script_file: str, export: str, dependency_ids: List[str]
    ) -> str:
        if len(dependency_ids) == 0:
            return f"sbatch --export={export} {script_file}"
        # Note that `--dependency` does handle bundles even though it lists
        # individual tasks, not bundles. Since each task of a bundle lists
        # "RUNNING <Job ID of bundle>", the bundle's job ID will be included.
        jobs = "".join(f":{job_id}" for job_id in dependency_ids)
        return f"sbatch --export={export} --dependency=afterok{jobs} {script_file}"

    def parse_job_id(self, output: str) -> str:
        prefix = "Submitted batch job"
        if not output.startswith(prefix):
            raise ValueError(f"sbatch did not report a submitted job: {output}")
        return output.split()[-1]


SCHEDULERS: Dict[str, Type[Scheduler]] = {
    SlurmScheduler.name: SlurmScheduler,
}


def get_scheduler(name: str) -> Scheduler:
    """
    Get the scheduler selected by the ``scheduler`` parameter.

    Raises
    ------
    ValueError
        If zppy does not support that scheduler.
    """
    try:
        return SCHEDULERS[name]()
    except KeyError:
        supported = ", ".join(sorted(SCHEDULERS))
        raise ValueError(
            f"Unsupported scheduler '{name}'. Supported schedulers: {supported}"
        ) from None
