****************************
Adding a new batch scheduler
****************************

``zppy`` submits every job through a scheduler layer, so supporting a batch
scheduler other than Slurm (for example Flux or PBS) starts in one place.
The submission itself is only part of the work, though: the job scripts run
commands that assume Slurm, and some of the tools they call only recognize
Slurm and PBS batch jobs.

This page lists everything a new scheduler touches. It is based on adding
Flux for LLNL's Tuolumne, kept on the ``flux-support`` branch, where the
items marked *(Flux)* below were found by running real jobs.

Submitting jobs
===============

These are the parts the scheduler layer covers.

* **Scheduler class**: add a subclass of ``Scheduler`` to
  ``zppy/scheduler.py`` and register it in ``SCHEDULERS``. It implements

  * ``get_submit_command()``: the command that submits a job script, how a job
    waits for others to succeed (Slurm's ``--dependency=afterok:<id>``), and
    how ``export = "NONE"`` keeps the submitting shell's environment out of
    the job (Slurm's ``--export=NONE``);
  * ``parse_job_id()``: the job id, read from the submit command's output.

  Job ids are strings, since not every scheduler uses integers (PBS:
  ``12345.server``; Flux: ``f3oQqL9R6GJ3``).

* **Job header**: add ``zppy/templates/inclusions/<name>_header.bash``.
  ``inclusions/batch_header.bash`` includes it when ``scheduler = "<name>"``.
  Map zppy's ``account``, ``partition``, ``qos``, ``nodes``, ``walltime`` and
  output file onto the scheduler's options, and say which of ``constraint``,
  ``reservation``, ``mail_type`` and ``mail_user`` it ignores.

  * *(Flux)* Always set the bank (``account``): leaving it out charges the
    user's default bank.
  * *(Flux)* ``walltime`` is ``HH:MM:SS``, which Flux rejects; it needs a
    duration such as ``1800s``.

* **Job id inside the job**: add the scheduler's job id variable to the
  ``id=`` line of ``inclusions/boilerplate.bash``. It goes into the status
  files that later jobs depend on.

  * *(Flux)* ``FLUX_JOB_ID`` is not set in a batch script;
    ``FLUX_ENCLOSING_ID`` is.

* **The** ``scheduler`` **parameter**: add the name to the ``option(...)`` of
  ``scheduler`` in ``zppy/defaults/default.ini``. Consider choosing it from
  ``mache``'s ``[parallel] system`` for the machine, so users need not set it.

* **Standard input**: Slurm gives a batch job ``/dev/null`` as stdin.

  * *(Flux)* A Flux batch job's stdin cannot be opened at all. Give the job
    ``/dev/null`` (``exec < /dev/null`` in the boilerplate).

Commands inside the job scripts
===============================

The task templates still launch work in Slurm-specific ways. Each of these
needs the new scheduler's equivalent:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Template
     - Slurm-specific command
   * - ``climo.bash``
     - ``--jobs=${SLURM_NNODES}`` and ``--parallel=mpi`` for ``ncclimo``
       (see NCO below)
   * - ``ts.bash``
     - ``ncremap -p mpi`` for vertical remapping (``--mpi_pfx='srun ...'`` on
       Dane)
   * - ``e3sm_to_cmip.bash``
     - ``ncremap -p mpi``, and ``srun -N 1 e3sm_to_cmip``
   * - ``e3sm_diags.bash``
     - ``srun -n 1 python -u e3sm.py`` (with ``--cpus-per-task`` on Dane)
   * - ``ilamb.bash``
     - ``srun -N 1 ilamb-run``
   * - ``mpas_analysis.bash``
     - ``mapParallelExec`` and ``ncremapParallelExec`` (``srun ...``), and
       ``baseDirectory``, which is set per machine

Branch on ``scheduler`` in the templates so that Slurm scripts are unchanged.
Many templates also branch on ``machine`` (web permissions, diagnostics
paths); a new machine needs those too.

Tools that only know Slurm and PBS
==================================

These are outside ``zppy``.

* **NCO** (``ncclimo``, ``ncremap``) recognizes Slurm and PBS batch jobs from
  their environment variables (``SLURM_JOBID``, ``PBS_ENVIRONMENT``).

  * Under any other scheduler, they treat the job as an interactive shell,
    where a stdin that is not a terminal holds the input file list. *(Flux)*
    The monthly ``ncclimo`` call then reads an empty list and fails with
    ``fl_in[0]: unbound variable``, and an ``ncremap`` call with input files
    on its command line fails with "expecting input from both stdin and
    positional command-line arguments". Every call that does not pipe its
    file list in needs ``--no_stdin``.
  * ``ncclimo``'s MPI mode (``-p mpi``) gets its node list only from
    ``$SLURM_NODELIST`` or ``$PBS_NODEFILE``, and launches with ``srun`` or
    ``mpirun``, with no option to supply either. *(Flux)* It fails with
    "MPI master process unable to find node-list"; background mode
    (``-p bck``), on one node, works.

  NCO recognizing the new scheduler's batch jobs would fix both, for every
  tool that calls NCO.

* **pyremap**, which MPAS-Analysis uses for remapping, runs
  ``ncremap ... <in_file> <out_file>`` without ``--no_stdin``, so it is
  expected to fail the same way under a scheduler NCO does not recognize.
  (MPAS-Analysis's own ``ncclimo`` call already passes ``--no_stdin``.)

* **ESMF**: MPAS-Analysis builds mapping files by running
  ``ESMF_RegridWeightGen`` under ``mapParallelExec``, which needs an
  MPI-enabled ESMF that works with the scheduler's launcher.

Testing
=======

* Render the scripts with ``dry_run = True`` before and after the change, for
  every example cfg and several machines, and check that the Slurm scripts
  are byte-for-byte identical.
* Run a small end-to-end test on a machine with the new scheduler, for
  example ``ts`` and ``climo`` for 2 years, and ``e3sm_diags`` depending on
  ``climo``. Check the job header, that dependencies hold, the status files,
  and the outputs.
