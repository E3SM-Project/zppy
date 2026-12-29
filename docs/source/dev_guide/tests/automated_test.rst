.. _automated-testing-zppy:

*************************
Automated testing of zppy
*************************

The cfg suite builds development environments for ``zppy`` and the four
packages whose tasks it launches, submits selected test configurations,
validates the results, and writes a report.

The automation accepts either command-line options or an INI configuration:

.. code-block:: bash

    python -m tests.cfg_suite.automation \
        --config tests/cfg_suite/cfg-suite.example.cfg

The rest of this page covers what that command does, how to configure it, how to
read its report, and how to run it on a schedule.

What it does
============

The run moves through six stages. Each writes ``status.json`` under the run
directory, so an interrupted run can be resumed and a crashed one still produces
a report.

Everything that exercises zppy -- cfg generation, ``zppy -c``, and every test --
runs inside its selected dev or E3SM-Unified environment, never in whatever
environment launched the run. In dev mode, the zppy worktree is installed into
its environment. In Unified mode, the worktree supplies the tested source and
Unified supplies the dependencies without being modified. The environment you
start the run from only needs Python and ``mache``.

``prepare``
    Resolves each repository's branch to an immutable commit (the remote's, or,
    for a branch the remote does not have, the local one; a fetch that fails for
    any other reason, such as the network, is an error rather than a fallback to
    a possibly stale local copy), checks that commit
    out into a detached worktree, builds or selects its environment, applies any
    requested dependency pins, and runs the unit tests that gate the run
    (every zppy ``tests/test_*.py`` except the framework's own,
    ``zppy-interfaces`` for its tasks, and the tests covering the image checker
    itself), recording each repository's tests and result for the report.
    Records which baseline the run compares against, and writes one
    ``env_description.txt`` per task and a ``manifest.json`` for the run.

``generate``
    Generates the machine-specific cfgs from their templates.

``submit``
    Submits every selected cfg with ``zppy -c`` and waits for the queue to drain.
    A job of this run that SLURM reports as ``DependencyNeverSatisfied`` --
    typically downstream of a failed job, such as ``pcmdi_diags`` after an
    ``e3sm_to_cmip`` failure -- is cancelled by job ID as soon as it is seen.
    Other jobs, including other users' and earlier runs', are left alone. The
    run does **not** stop there: it records the cancellation and carries on, so
    ``validate`` still reports on whatever finished, and the run then fails.

``bundles``
    Resubmits the bundles cfgs, which need a second pass, and waits again.

``validate``
    Sweeps every job's status files for entries that are not ``OK``, runs the
    integration tests, and submits the image checker as its own batch job. A
    selected task that left no status file at all also fails the sweep, since
    zppy skips a task whose dependency left none and there is then nothing
    non-``OK`` to find; the report names those tasks. Every check runs before the
    stage fails, so the report covers what did finish. If the queue cannot be
    read (``squeue`` failing) the run stops after a few tries instead of treating
    that as an empty queue.

``report``
    Writes ``cfg-suite-report.json`` and ``cfg-suite-report.md``.
    These include the repository commits or E3SM-Unified package-version
    changes since each selected cfg/task baseline. The ``index.html`` summary
    carries the same change list and the image-attention counts.

The Markdown image summary and the ``index.html`` tables use the same
attention columns: ``Missing``, ``Needs review (excluding missing)``, and
``Total needing attention``. The last count includes missing images.

A further ``New`` column counts images this run produced that the baseline does
not have -- a new diagnostic, or an output that moved to a different filename
(which is also ``Missing`` under its old name). Nothing can be compared with a
new image, so it is **informational**: it is not part of ``Total needing
attention`` and does not fail the image check. It is resolved by promoting a
baseline that includes it. Each task's check directory lists them in
``new_images.txt``, and its ``index.html`` page links to them under *Present in
this run, absent from the baseline*.

Where a run lives
-----------------

Runs are not written to a personal directory. Each one gets an immutable
directory under a shared, group-writable root that the web portal serves:

.. code-block:: text

    /lcrc/group/e3sm/public_html/zppy_complete_run/
      runs/<tag>/
        manifest.json  status.json
        cfg-suite-report.{json,md}
        env_descriptions/          one per task
        www/                       zppy plots -- also the image baseline
        image_lists/               image_list_<cfg>.txt
        settings/                  small bash and settings baselines
        image_check/               diffs and their viewers
      baselines/
        latest-main -> ../runs/<tag>
        main.overrides.json       optional cfg/task -> run-tag mappings

Any maintainer can read, compare against, or promote any run. Nothing encodes
whose account produced it.

New tags use local time in ``YYYYMMDD_HHMMSS`` format. ``--label NAME`` (or
``label`` in the INI file) appends ``_NAME``. An existing tag cannot be reused
for a new run; pass ``--tag`` only to resume a run that already has
``status.json``. The manifest records the submitting username and the stable
creation time. Pruning orders runs by that manifest time, so older tags remain
compatible with timestamped tags.

Intermediate data stays out of this tree. zppy's post-processing output
(climatologies, time series, job scripts and logs) and the worktrees are large,
and are worthless once a run is validated, so they go to your scratch space:

.. code-block:: text

    /lcrc/group/e3sm/$USER/scratch/chrys/zppy_complete_run/<tag>/
      output/                      zppy post/scripts output
      worktrees/<repo>/            detached checkouts

The directory is created if it does not exist. If it cannot be created, the run
stops and asks you to pass ``--scratch-root`` (or ``scratch_root`` in the INI
file) pointing at a directory you can write to.

Validation copies out everything a baseline needs from it (the bash and
settings baselines, the bundle scripts), so scratch purges never damage a
baseline. On Perlmutter this is ``/pscratch/sd/<u>/$USER/zppy_complete_run``.
Pass ``--scratch-root`` to put it somewhere else. Conda environments live
wherever conda keeps them.

On Perlmutter the root is ``/global/cfs/cdirs/e3sm/www/zppy_complete_run``.
Compy grants no write access to ``/compyfs/www``, so it has no default: pass
``--shared-root`` with a directory a maintainer has provisioned.

Nothing in the code sets permissions, so the shared root has to be set up so that
every maintainer can write to it, and prune what others made. On Chrysalis that
comes from default group ACLs on the directory. On Perlmutter, create
``zppy_complete_run`` with group ``e3sm``, group-writable and setgid
(``chmod 2775``), so runs inherit the group, and world-readable (``o+rx`` on
every directory, ``o+r`` on files) because the web portal serves reports and
image diffs from it. A umask of ``007`` makes everything the suite creates
unreadable to the portal; use ``umask 002`` in the shell that runs it. A seeded
baseline, and the frozen results it links to, need the same group access.

Your checkouts are never modified
---------------------------------

Every repository is used through a **detached worktree of one resolved commit**,
created under ``<scratch>/zppy_complete_run/<tag>/worktrees/`` and removed
when the run passes. Nothing is
committed, no branch is switched, and no clone is left on a different revision
than you left it on. You do not need a separate set of clones for testing, and
you do not need to copy anything out of the repository before starting.

Resolving a commit up front also means a branch that moves mid-run -- someone
merging to ``main`` while your jobs are queued -- cannot change what is under
test.

Because the run works from a throwaway worktree, anything ``zppy`` writes inside
its own repository (``test_images_summary.md``, ``images_logs/``, the generated
cfgs) is copied into ``runs/<tag>/artifacts/`` before cleanup. Worktrees are
**kept** when a run does not pass, so there is always something to inspect, and
when it was stopped early with ``--stop-after``, so it can be resumed. A run
resumed at a later stage that then passes removes them too, found from
``status.json``. The scratch output is never removed automatically: its job logs
are what a later failure is debugged from, and that space is not purged, so the
run logs where it is and leaves removing it to you.

Before you start
================

Step 1: Determine what the current baseline is
----------------------------------------------

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis show

That prints the channel's default run, any cfg/task overrides, and each run's
repository SHAs, commit dates, and ages. Because baselines point to immutable
runs rather than copies, the recorded production and commit dates remain exact.

For a per-task view, read the ``Generated:`` line of the baseline's environment
descriptions:

.. code-block:: bash

    baseline=$(python -m tests.cfg_suite.promote --machine chrysalis show \
        | python -c 'import json,sys; print(json.load(sys.stdin)["run"])')
    head -2 ${baseline}/env_descriptions/e3sm_diags.txt

Step 2: Review changes since expected results were updated
-----------------------------------------------------------

Review each commit log and note commits made since that date:

* For the ``e3sm_to_cmip`` task: `e3sm_to_cmip <https://github.com/E3SM-Project/e3sm_to_cmip/commits/master>`_
* For the ``e3sm_diags`` task: `e3sm_diags <https://github.com/E3SM-Project/e3sm_diags/commits/main>`_
* For the ``mpas_analysis`` task: `MPAS-Analysis <https://github.com/MPAS-Dev/MPAS-Analysis/commits/main/>`_
* For the ``global_time_series`` and ``pcmdi_diags`` tasks: `zppy-interfaces <https://github.com/E3SM-Project/zppy-interfaces/commits/main>`_
* For ``zppy`` itself: `zppy <https://github.com/E3SM-Project/zppy/commits/main>`_

For the remaining tasks (``climo``, ``ts``, ``tc_analysis``, ``ilamb``,
``livvkit``), we typically use the associated package's latest release rather
than making dev environments, so their latest development has no impact unless
we have started using a newer release.

This step is human judgement; the report records what was tested, but deciding
which changes matter is yours.

Running the test
================

The run expects the five repositories cloned under one directory
(``--repo-root``, ``~/ez`` by default):

.. code-block:: text

    ~/ez/zppy
    ~/ez/e3sm_diags
    ~/ez/e3sm_to_cmip
    ~/ez/MPAS-Analysis
    ~/ez/zppy-interfaces

Copy and edit the INI template, then run from the ``zppy`` repository:

.. code-block:: bash

    cp tests/cfg_suite/cfg-suite.example.cfg ~/.zppy-cfg-suite.cfg
    $EDITOR ~/.zppy-cfg-suite.cfg
    screen  # So the run survives a dropped connection.

    python -m tests.cfg_suite.automation --config ~/.zppy-cfg-suite.cfg \
        2>&1 | tee cfg_suite.log
    # Ctrl-A D to detach from screen.

MPAS-Analysis needs an unlimited stack size, and ``screen`` can start with a
lower one. The run raises its own soft limit to unlimited at startup, which its
commands and the SLURM jobs it submits inherit. If the hard limit does not
allow that, a run that submits jobs stops with a message asking you to run
``ulimit -s unlimited`` first (or ask a system administrator to raise the hard
limit); one that starts at ``validate`` or later only warns.

Which cfgs run
--------------

By default the run submits four weekly cfgs: ``weekly_bundles``,
``weekly_comprehensive_v2``, ``weekly_comprehensive_v3``,
and ``weekly_legacy_3.2.0_comprehensive_v3``. They are defined, together with the
case each runs against and the tasks whose plots are image-checked, in
``tests/integration/weekly_cfgs.py``.

.. note::

   **For the team: four legacy cfgs were removed.**
   ``weekly_legacy_3.0.0_bundles``, ``weekly_legacy_3.1.0_bundles``,
   ``weekly_legacy_3.0.0_comprehensive_v2`` and
   ``weekly_legacy_3.1.0_comprehensive_v2`` had been brought up to current
   syntax over time. They ended up identical to ``weekly_bundles`` and
   ``weekly_comprehensive_v2`` except for their output paths, so they reran
   the same jobs on the same data and doubled the image checks for those cases
   without testing any older syntax. The legacy
   ``weekly_legacy_3.2.0_comprehensive_v3`` cfg still differs in syntax and task
   coverage, and is kept.

   If a legacy bundles or v2 cfg is wanted again, restore it from git history
   and make it differ from the current cfg in the syntax it is meant to cover.
   Then add it to ``WEEKLY_CFGS``. ``tests/test_weekly_cfgs.py`` fails until
   the table and the templates agree.

   ``livvkit`` plots from ``weekly_comprehensive_v3`` and ``pcmdi_diags`` plots
   from ``weekly_legacy_3.2.0_comprehensive_v3`` are now image-checked. The
   existing baseline contains ``livvkit`` outputs, so that check starts with
   the next run. The replacement 3.2.0 cfg has no matching baseline and is
   marked ``not compared`` until its first run is promoted.

Choosing what to hold fixed
---------------------------

A comparison cannot attribute a difference to code *and* to dependencies at the
same time. Decide which of the two you are holding fixed before you run.

**Test a branch (hold dependencies fixed).** Rebuild the environment the
baseline was produced with, so any difference is attributable to the code under
review:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --branch e3sm_diags=my-feature-branch \
        --env-type e3sm_diags=baseline

Each run exports every environment it built to ``environments/<repo>.yml``, so
the baseline's are reconstructible. A baseline produced before those exports
existed cannot be reproduced, and the run says so rather than quietly solving a
fresh environment instead.

**Test dependencies (hold code fixed).** Solve every environment afresh from
each repository's ``dev.yml``, from the default branches. This is the default,
and it is what the weekly scheduled run does:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis

``dev.yml`` carries floating constraints that only a fresh solve exercises, so
this is the mode that catches a dependency regression.

**Use E3SM-Unified.** For a package you are not testing, skip building a dev
environment and use the released one:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --env-type mpas_analysis=unified --env-type e3sm_to_cmip=unified

This is much faster when you only care about one package. ``livvkit`` always
runs from E3SM-Unified, as do ``climo``, ``ts``, ``tc_analysis``, and ``ilamb``.
``zppy`` can also use Unified:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --env-type zppy=unified --cfg weekly_comprehensive_v3 --task e3sm_diags

The zppy worktree is still checked out and supplies the tested source; nothing is
installed into Unified. The run requires ``pytest`` and ``zppy`` to be importable
there and records the Unified zppy version, executable, package path, and tested
commit. Override the load script with ``--unified-load-script`` when a different
Unified release is needed.

The three modes mix per repository, so testing an ``e3sm_diags`` branch against
baseline dependencies while everything else comes from E3SM-Unified is one
command:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --branch e3sm_diags=my-feature-branch \
        --env-type e3sm_diags=baseline \
        --env-type mpas_analysis=unified \
        --env-type e3sm_to_cmip=unified \
        --env-type zppy_interfaces=unified \
        --cfg weekly_comprehensive_v3 --task e3sm_diags

The report records which mode each repository used, under ``environment_type``
and ``environment_source``, so a reader can tell what was held fixed.

.. note::

   Reproducing a baseline's environment is not the same as pinning
   dependencies. zppy deliberately does not test against frozen environments
   (see the `testing strategy discussion
   <https://github.com/E3SM-Project/zppy/discussions/856>`_); the exports exist
   so that a *branch* can be evaluated against a known-good environment, not so
   that the weekly run stops seeing dependency changes.

For a temporary dependency-isolation test, add repeatable ``--pin`` options or
the comma-separated ``pin_dependencies`` config key. A spec without a repository
prefix applies to every mutable environment; ``e3sm_diags:xarray==2025.1.0``
limits it to one repository. Unified environments are not modified, so matching
pins are warned about and ignored. The applied pins appear in status, the
manifest, the report, and a final ``Pinned:`` line in each relevant environment
description. This is for isolating a known dependency issue, not frozen-
environment testing.

The ``--config`` INI has a single ``[cfg_suite]`` section. Its keys are the
long option names with underscores (for example, ``env_type`` and
``pin_dependencies``); list values are comma-separated and repo-keyed values use
``repo=value``. Explicit CLI options override the INI, which overrides defaults. A key left
empty in the INI means "use the default", as the example config's many empty
keys intend.
Unknown keys are rejected. The resolved configuration is logged at startup and
stored in ``status.json``.

Common options
--------------

Run a subset of cfgs or tasks:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --cfg weekly_comprehensive_v3 --cfg weekly_bundles \
        --task e3sm_diags --task global_time_series

``--task`` accepts each zppy task independently: ``climo``, ``ts``,
``e3sm_to_cmip``, ``tc_analysis``, ``e3sm_diags``, ``mpas_analysis``,
``global_time_series``, ``ilamb``, ``livvkit``, and ``pcmdi_diags``. Required
input tasks are enabled automatically and logged (for example, selecting
``pcmdi_diags`` also enables ``ts`` and ``e3sm_to_cmip``). Only repositories
and status files for the selected tasks and their dependencies are included, and
the zppy unit tests always all run (``tests/test_*.py`` except the framework's
own); the broad integration suite runs when all tasks are
selected. ``test_bundles.py`` checks ``weekly_bundles`` output, so it runs only
when a bundles cfg is selected; otherwise the report lists it as skipped. The ``By package`` table includes non-plot tasks
such as ``climo`` and ``e3sm_to_cmip``; their image columns are ``n/a`` and
their result comes from the SLURM status files.

For example, to exercise only CMIP conversion without running the image checker:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --cfg weekly_comprehensive_v3 --task e3sm_to_cmip

When no plotting task is selected, the report states that image checking is not
applicable rather than treating the absence of image scores as a failure.

Reuse environments from an earlier run today:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --existing-env zppy=test-zppy-main-20260918_000001

Resume an interrupted run. Pass the same ``--tag``, so it finds the worktrees
and environments the first attempt created. The cfgs, tasks, environments,
baselines and pins recorded in its ``status.json`` carry over. They are resolved
in ``prepare``, so a resume at a later stage refuses a different ``--cfg``,
``--task``, ``--baseline``, ``--env-type`` or ``--pin`` (repeating the recorded
value is fine); start a new run, or resume at ``prepare``, to change one. A run
that dies before its first stage ends still leaves a ``status.json``, so it can
be resumed, and an error from an earlier attempt does not survive a resume that
passes:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --tag 20260918_000001 --start-stage validate

Stop early, to check the setup before committing to a full run:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --stop-after prepare

Build the environments concurrently, which shortens ``prepare`` considerably.
It is off by default because parallel solves load a shared login node:

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis --parallel-envs 5

``--help`` lists every option, including the polling intervals and timeouts.

Reading the report
==================

Both reports land in the run directory under the shared root:

.. code-block:: text

    <shared root>/runs/<tag>/
        cfg-suite-report.json   Machine-readable.
        cfg-suite-report.md     For the weekly testing log.
        manifest.json              Commits, environments, and selections.
        status.json                Stage-by-stage state.
        env_descriptions/          One per task.
        artifacts/                 Copied out of the worktree.
        image_checker_<tag>.o<id>  Image checker output.

The overall status is ``passed`` only if validation passed. Anything else --
``validation_failed``, ``jobs_failed``, ``tests_failed``, ``images_failed`` or
``incomplete`` -- is not promotable without ``--allow-failed``. A run that
stopped in ``validation_failed`` never reads as ``passed``, whatever else the
report found.

The Markdown report opens with the overall status and the baseline selected for
each cfg/task, including its production date and repository commits. It then
covers what was tested (each repository's commit and environment), the unit
tests that gated the run, the job status-file sweep, the integration test
results, and the image checker: its job, links to its ``.o``/``.e`` output, the
severity breakdown, the complete ``test_images_summary.md`` table, and that
table again with only the checks needing attention, grouped by task. Paste it
into the `weekly testing log
<https://github.com/E3SM-Project/zppy/discussions/845>`_. Its closing
``Next steps`` gives the ``promote`` command for this run.

The grouped table can also be produced from any summary file:

.. code-block:: bash

    python -m tests.integration.image_summary_report \
        runs/<tag>/test_images_summary_<tag>.md e3sm_diags mpas_analysis

The severity table separates images that need review from ones that do not.
``IDENTICAL`` and ``NEGLIGIBLE`` do not fail the test; ``MINOR`` through
``MISSING`` do. See :ref:`image_checking` for how to read them.

Reviewing image differences
---------------------------

Start from the run's summary page, ``runs/<tag>/index.html``. It has two
tables. **By package** gives each package whose task ran, including ``zppy``
and ``e3sm_to_cmip``, the commit or environment it was tested at, its result,
and how many checks and images need review. Non-plotting tasks show ``n/a`` for
image counts and report their SLURM status.
**By check** has one row per cfg and task with the full severity breakdown and
a link to that task's page. A task that should have been image-checked but
recorded no comparison is listed as *not checked*, rather than being left out.


Each task's diff directory gets an ``index.html`` listing every image that needs
review, with the plot beside its baseline and their difference, ranked worst
first. It filters by severity, by likely cause, and by name, and reports how
many images were identical or looked cosmetic without listing them.

Above the images, each page reports **how this run's dependencies differed from
the baseline's**, because that decides how to read everything below it:

* **No dependency changed** -- an image difference is attributable to the code
  under test.
* **Dependencies changed** (a fresh solve) -- the listed packages moved, and an
  image difference may come from them rather than from zppy. Here the
  dependency list *is* the finding.
* **A reproduction that did not take** -- the run asked for
  ``--env-type <repo>=baseline`` but the environment still differs. The panel
  opens by default and is marked, because the image differences prove nothing
  about the code until it is resolved.

``climo``, ``ts``, ``tc_analysis``, ``ilamb`` and ``livvkit`` run in E3SM-Unified
whichever environments the repositories use, so they are compared against the
baseline's Unified, by package version where both runs have a listing for the
task (as ``livvkit`` does). Where they do not, the page says ``e3sm_unified``
could not be compared; it never says "No dependency changed" for something that
was not looked at. A repository is named once, however many cfgs and tasks used
it, and the mode a repository was made in is read from the run itself, so a run
resumed without ``--env-type`` is still judged by what it was.

Packages that most often move results (``numpy``, ``matplotlib``, ``xarray``,
``nco``, ``esmf``, the analysis packages themselves) are listed first and
marked. The comparison ignores the environment's name and prefix, which differ
on every run by design and would otherwise bury the real changes.

The same comparison appears in the report's ``## Environment`` section, ahead of
the results.

Because the run directory is served by the portal, that page has a URL. The
report links to one per task, so reviewing a run means opening a page rather
than browsing thousands of files over SSH.

Failures are for human review. **A cfg suite never promotes a baseline on its
own**; promotion is always a separate, explicit command.

If a run does not pass
----------------------

The report names what failed. If jobs were cancelled for an unsatisfiable
dependency, a ``SLURM jobs cancelled`` section near the top lists them; the
root cause is in the output of the upstream job that failed, not in the
cancelled one. To dig further:

.. code-block:: bash

    # Job output is on scratch; the report prints the exact path.
    cd /lcrc/group/e3sm/$USER/scratch/chrys/zppy_complete_run/<tag>/output/zppy_<cfg>_output/run/<case>/post/scripts
    grep -v "OK" *status                       # Which jobs failed.
    tail ${job_that_failed}.o${job_id}         # Why.
    grep -i error ${job_that_failed}.o${job_id}

Errors in the integration tests may be expected if the expected results have not
been updated to reflect a recently merged pull request, or if you ran only a
subset of the cfgs.

Worktrees and environments are retained after a failure. Once you have finished
with them:

.. code-block:: bash

    git worktree list          # In each repository.
    conda env list | grep test-

Running it every week on Perlmutter
===================================

NERSC limits a ``scrontab`` job to a day, and a run takes longer than that,
mostly waiting in the queue. ``perlmutter-controller.sh`` therefore runs for a
few minutes every hour: it starts a run when one is due (Fridays at 18:00
Pacific by default), or advances the current one and exits. Results are normally
ready by Monday morning.

1. Create a directory outside scratch, which is purged, and copy the two
   settings files into it. Set the wait limits the template suggests: the
   defaults are too short for Perlmutter's queues.

   .. code-block:: bash

       mkdir -p ~/zppy-schedule
       cp tests/cfg_suite/perlmutter-schedule.env.template ~/zppy-schedule/schedule.env
       cp tests/cfg_suite/cfg-suite.example.cfg ~/zppy-schedule/cfg-suite.cfg
       $EDITOR ~/zppy-schedule/schedule.env ~/zppy-schedule/cfg-suite.cfg

2. Install the schedule. Other ``scrontab`` entries are left alone.

   .. code-block:: bash

       tests/cfg_suite/perlmutter-controller.sh ~/zppy-schedule/schedule.env install

3. Check on it, from any login node:

   .. code-block:: bash

       ~/zppy-schedule/perlmutter-controller.sh ~/zppy-schedule/schedule.env status
       ~/zppy-schedule/perlmutter-controller.sh ~/zppy-schedule/schedule.env logs

``start`` begins a run now instead of waiting for the next one, and ``remove``
uninstalls the schedule without touching running jobs or results. Run
``install`` again after changing ``perlmutter-controller.sh`` or the account.

Runs that fail or have image differences can be posted to zppy's
`Main Branch Complete Run Reports (NERSC)
<https://github.com/E3SM-Project/zppy/discussions>`_ discussions; a clean run is
not posted. Log in with ``gh auth login``, set ``GH_COMMAND`` to the full path of
``gh`` and ``POST_REPORTS`` to ``true``. Posts appear under that login's name. To
see a post without sending it:

.. code-block:: bash

    ~/zppy-schedule/perlmutter-controller.sh ~/zppy-schedule/schedule.env preview <tag>

To advance a run by hand in the same way, without a schedule, pass
``--no-wait``. It never waits for SLURM; repeat it with ``--tag`` to continue
from the first unfinished stage:

.. code-block:: bash

    python -m tests.cfg_suite.automation --config <cfg> --no-wait --tag <tag>

Running it on a schedule on Chrysalis
=====================================

``tests/cfg_suite/`` carries a controller and a crontab template. Keep the
automation INI and controller environment file outside the repository. The
controller environment file contains controller-only settings and the path to
the INI; machine, account, paths, selections, and environment settings belong in
the INI. The controller holds a lock (``LOCK_FILE``,
``~/.zppy_cfg_suite.lock`` by default) for the length of a run, so a second
firing exits instead of overlapping.

The weekly scheduled main-branch run is one use of the cfg suite; operators can
also select configurations and tasks from the same framework.

Chrysalis has no ``scrontab`` -- that is NERSC-specific -- so this is an
ordinary login-node crontab.

1. Copy the automation INI and controller environment template outside the
   repository and edit them:

   .. code-block:: bash

       cp tests/cfg_suite/cfg-suite.example.cfg ~/.zppy-cfg-suite.cfg
       cp tests/cfg_suite/cfg-suite.config.env.template ~/.zppy-cfg-suite.env
       $EDITOR ~/.zppy-cfg-suite.cfg
       $EDITOR ~/.zppy-cfg-suite.env

2. Fill in the crontab template's placeholders and install it:

   .. code-block:: bash

       $EDITOR tests/cfg_suite/cfg-suite.crontab.template
       crontab tests/cfg_suite/cfg-suite.crontab.template
       crontab -l

3. Check on it:

   .. code-block:: bash

       tail -f <LOG_DIR>/cfg-suite-controller.log

.. warning::

   Login-node crontabs are **per node**. An entry installed on ``chrlogin1``
   does not exist on ``chrlogin2``. Install it on one node, record which one,
   and check there when a run does not appear.

Set ``WEEK_PARITY`` to ``even`` or ``odd`` in the controller environment file to
gate the weekly schedule down to biweekly; standard cron cannot express "every
second Monday" across month boundaries on its own.

Seeding the first baseline
==========================

On a machine with no promoted run, or when moving over from the expected results
the previous test framework kept in ``zppy_test_resources``, there is nothing
for ``baselines/latest-main`` to point at, so every cfg/task is ``not compared``
and the image check is skipped. ``seed_baseline`` builds a run directory from
those older expected results and points the baseline at it:

.. code-block:: bash

    python -m tests.cfg_suite.seed_baseline --machine chrysalis \
        --source /lcrc/group/e3sm/public_html/zppy_test_resources_previous/expected_results_for_unified_1.14.0 \
        --date 2026-11-17

``--date`` is when those expected results were produced; it names the run
``legacy_20261117`` and is recorded as its creation time. ``--shared-root``
defaults to the machine's, as for a run.

The previous framework froze each E3SM-Unified release's results in
``zppy_test_resources_previous/expected_results_for_unified_<version>``, next to
the machine's shared root, so ``--unified-version`` names them without a path:

.. code-block:: bash

    # Chrysalis
    python -m tests.cfg_suite.seed_baseline --machine chrysalis \
        --unified-version 1.14.0 --date 2026-11-17
    # Perlmutter
    python -m tests.cfg_suite.seed_baseline --machine perlmutter \
        --unified-version 1.14.0 --date 2026-12-09

Each machine seeds only what its source holds. Perlmutter's 1.14.0 results
cover ``weekly_bundles`` and ``weekly_comprehensive_v3``, so there the other
cfgs are ``not compared``; select just those two with ``cfg =
weekly_bundles,weekly_comprehensive_v3`` to avoid running cfgs that have nothing
to be compared against. An ``image_list_expected_<name>.txt`` with no entries is
still seeded, with a warning, since it means that cfg's images cannot be checked
until a run that produced some is promoted.

The seeded run is read by everyone who runs the suite, so check that the shared
root, the run and the source are readable by the group (``ls -l``), not only by
whoever created them.

Point ``--source`` at a frozen copy, not at a directory that is still being
overwritten. By default the seeded run *links* to ``--source``, so deleting
``--source`` deletes the baseline; ``--copy`` makes an independent copy
instead, at the cost of the disk space. It expects ``expected_<name>/``
directories, ``image_list_expected_<name>.txt`` files and the settings
baselines (``expected_bash_files``, ``expected_bundles``, ...). A cfg with no
expected results in ``--source`` is left out, and is then ``not compared``.

It never touches an existing baseline: if ``latest-main`` already exists, pass
``--replace-link`` to repoint it. As with a whole-run ``promote``, the previous
run is left in place and the channel's per-task overrides are cleared, since
they would otherwise keep pointing selected tasks at the runs being replaced.

Promoting a baseline
====================

A run *is* the baseline material -- its ``www`` tree holds the plots, and its
``image_lists`` and ``settings`` directories describe what it produced. Nothing
is copied at promotion time; ``baselines/latest-main`` is pointed at the run:

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis run 20260918_000001

That is atomic, takes no time regardless of how many images the run produced,
and leaves the previous baseline exactly where it was. Rolling back is promoting
the old run again:

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis show
    python -m tests.cfg_suite.promote --machine chrysalis run 20260911_000001

Promotion reads the run's own report and manifest, and refuses a run that did
not pass or that was built from a feature branch:

.. code-block:: bash

    # After reviewing the differences and deciding the new results are correct:
    python -m tests.cfg_suite.promote --machine chrysalis run 20260918_000001 \
        --allow-failed

Expected results legitimately change when a dependency improves a plot, so
``--allow-failed`` is a normal part of the workflow -- but it should follow
reviewing the diff viewer, not replace it.

Release snapshots are another channel rather than another copy:

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis run 20260918_000001 \
        --channel unified_1.13.0

Partial updates
---------------

Repeat ``--cfg`` and ``--task`` to promote only selected entries. The command
atomically records overrides from each cfg/task pair to the selected run while
leaving the default and other entries unchanged:

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis run 20260918_000001 \
        --cfg weekly_comprehensive_v3 --task pcmdi_diags

Partial promotion checks only the selected entries. A passing task can be
promoted even when another task in that run failed; ``--allow-failed`` and
``--allow-non-main`` remain available after review. Promote the older run with
the same selectors to roll back. Promoting without selectors moves the channel
default and clears its overrides. No files are copied into a baseline.

A newly added cfg/task pair with no baseline is recorded as ``not compared``;
it does not produce an image-comparison result until a baseline is available.
The same applies when the baseline run included the cfg but not the task --
for instance one promoted from a ``--task`` subset, or a task added to the cfg
since -- and the report gives that reason. The image checker still reports
these tasks: each gets a ``NO BASELINE`` row with its images listed as new, so
``ZPPY_REQUIRE_BASELINES`` can fail on them. If the image checker itself finds
no image list, or a list with no entries for a task, it reports that check as
``NO BASELINE`` in ``test_images_summary.md`` instead of failing, and the
other checks still run. Every image such a task produced is listed as new, the
same way a single new image in a task that has a baseline is. Set ``ZPPY_REQUIRE_BASELINES=1`` when running
``test_images.py`` to make a missing baseline a failure. A check that raises
is recorded and fails the image check only after every other check has
finished; its log is under ``images_logs/`` with the others.
After reviewing the run, its first expected results can be promoted normally.
The manual-test guide documents how to generate the machine-specific cfg output
for the new template before running it.

Comparing against a specific baseline
-------------------------------------

``--baseline-dir`` on cfg generation, or ``ZPPY_CFG_SUITE_BASELINE`` when
running the image checker directly, compares against a run other than
``latest-main``.

Automation accepts repeatable task-wide or cfg/task-specific ``--baseline``
selections. An exact cfg/task selection takes precedence over a task-wide
selection; otherwise the channel's resolved default or override is used. A
selection must name a run that has results for that cfg and task. If the named
run exists but never ran them, the run stops in ``prepare``: calling it ``not
compared`` would let a regression pass, and ``promote`` treats ``not compared``
as a first comparison.

.. code-block:: bash

    python -m tests.cfg_suite.automation --machine chrysalis \
        --baseline pcmdi_diags=20260911_000001 \
        --baseline weekly_comprehensive_v3:pcmdi_diags=20260918_000001

For ``--env-type <repo>=baseline``, all selected tasks using that repository's
environment must resolve to the same run; different selected runs cause a
clear error. ``prune`` protects runs referenced by any channel default or
override, and ``--older-than DAYS`` further limits pruning to old candidates.

Deleting old runs
-----------------

Runs a channel points at are kept forever. Other runs are ordered by their
manifest creation time, oldest first, before applying ``--keep``:

.. code-block:: bash

    python -m tests.cfg_suite.promote --machine chrysalis prune --keep 8
    # Reports what it would delete; add --delete to do it.

Generating cfgs by hand
=======================

The cfg suite generates cfgs through a command-line interface, so it never
edits ``tests/integration/utils.py``. The same interface is available directly:

.. code-block:: bash

    python -m tests.integration.utils \
        --unique-id my_test_id \
        --cfg weekly_comprehensive_v3 \
        --task e3sm_diags \
        --env-cmd "e3sm_diags=source ~/miniforge3/etc/profile.d/conda.sh; conda activate my_diags_env"

Anything not passed keeps its value from ``TEST_SPECIFICS``, so editing that
dict by hand and running ``python tests/integration/utils.py`` still works for a
one-off run.

Running the steps by hand
=========================

See :ref:`manually-testing-zppy` for the underlying manual procedure. It remains
the reference for what each stage does, and is worth following when debugging a
stage that keeps failing.
