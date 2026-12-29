.. _rendered-scripts:

****************
Rendered scripts
****************

``tests/rendering/`` renders the scripts that ``zppy`` generates without an
HPC machine: it runs ``zppy``'s task functions in ``dry_run`` mode with made-up
machine information in place of ``mache``. ``tests/test_rendered_scripts.py``
checks the results along with the other unit tests, including in CI:

.. code-block:: bash

    pytest tests/test_rendered_scripts.py

What is checked
===============

Each scenario renders one configuration file from ``tests/rendering/`` as if
``zppy`` were run on a given machine:

* ``comprehensive_chrysalis``: ``comprehensive.cfg``, which exercises as many
  branches of the templates as practical.
* ``machines_compy``, ``machines_dane``, ``machines_pm-cpu``: ``machines.cfg``,
  one job per task, to cover the machine-specific parts of the templates.
* ``last_year_chrysalis``: ``last_year.cfg`` with ``last_year = 1986``.

For every scenario, the tests check that each rendered script passes
``bash -n``, that the Python files the scripts write (such as E3SM Diags'
``e3sm.py``) compile, and that the MPAS-Analysis config files they write can be
parsed.

To test specific behavior, write a test that says what should be true of the
scripts or of each job's dependencies. ``render_scenario`` renders each
scenario only once per test session:

.. code-block:: python

    from tests.rendering.scenarios import (
        SCENARIOS_BY_NAME,
        read_dependencies,
        render_scenario,
    )

    files = render_scenario(SCENARIOS_BY_NAME["comprehensive_chrysalis"])
    script = files["ilamb_1985-1986.bash"]
    dependencies = read_dependencies(files)["ilamb_1985-1986"]

Comparing two versions of zppy
==============================

To see how a change affects the generated scripts, or to show that a
reorganization does not affect them, write the scripts from ``main`` and from
your branch to two directories outside of the repository and compare them. Run
each command from the top of a checkout of the version to render:

.. code-block:: bash

    python -m tests.rendering /path/to/rendered_main    # with main checked out
    python -m tests.rendering /path/to/rendered_branch  # with your branch
    diff -r /path/to/rendered_main /path/to/rendered_branch

Each directory also has a ``dependencies.json`` for each scenario, which lists
the status files each job depends on. The temporary directory a scenario runs
in is written as ``/zppy_render``, so the results do not depend on where they
were rendered.

.. _no-rendered-script-snapshots:

Why there are no snapshots
==========================

Please do not add tests that compare the rendered scripts with copies checked
into the repository (snapshot or "golden file" tests). We tried this in
`#908 <https://github.com/E3SM-Project/zppy/pull/908>`_ and removed it before
merging:

* It was large: about 57,000 lines, mostly near-copies of the same 11
  templates, for a test of a few hundred lines.
* It needed constant upkeep. More than a third of the pull requests merged in
  2026 changed a template, and one that changed about 100 lines of the E3SM
  Diags template changed more than 600 lines of snapshots.
* It failed when nothing was wrong. A rebase that left the snapshots out of
  date broke CI, and separate bug fixes changed the same snapshot files.
* It did not say what was wrong. A snapshot test cannot tell an intended change
  from a bug, and the snapshots recorded existing bugs as the expected output.
  Once regenerating them is routine, a new bug is easily accepted too.

Keeping fewer snapshots makes the first problem smaller but not the others. A
test of specific behavior explains itself when it fails, and comparing two
versions as described above shows every change without storing anything.

``tests/integration/test_bash_generation.py`` does compare the scripts from one
configuration with expected files, but those are kept on the HPC machines, not
in the repository.

Adding a scenario
=================

Add a configuration file to ``tests/rendering/`` (or reuse one) and add a
``Scenario`` to ``SCENARIOS`` in ``tests/rendering/scenarios.py``. To render
for a machine that is not yet in ``MACHINES``, add its paths from ``mache``'s
machine config file.
