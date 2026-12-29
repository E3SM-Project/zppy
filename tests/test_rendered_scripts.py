"""Check the scripts that zppy renders from its templates.

The scenarios in `tests/rendering/scenarios.py` render every task's scripts
without an HPC machine, so these checks run locally and in CI.

These tests check properties of the scripts. They deliberately do not compare
the scripts with expected output checked into the repository. See "Why there
are no snapshots" in docs/source/dev_guide/tests/rendered_scripts.rst.
"""

import configparser
import re
import shutil
import subprocess
from pathlib import Path
from typing import List

import pytest

from tests.rendering.scenarios import (
    SCENARIOS,
    SCENARIOS_BY_NAME,
    Scenario,
    bash_scripts,
    read_dependencies,
    render_scenario,
    write_scenarios,
)

# Python files written by a heredoc in a rendered script, e.g. `e3sm.py`.
PYTHON_HEREDOC = re.compile(
    r"^cat > (?P<name>\S+\.py) << EOF\n(?P<body>.*?)^EOF$", re.MULTILINE | re.DOTALL
)
# MPAS-Analysis config files written by a heredoc in a rendered script.
MPAS_ANALYSIS_CFG_HEREDOC = re.compile(
    r"^cat > (?P<name>\S*mpas_analysis_\S+\.cfg) << EOF\n(?P<body>.*?)^EOF$",
    re.MULTILINE | re.DOTALL,
)


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not available")
@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_rendered_scripts_are_valid_bash(scenario: Scenario) -> None:
    failures: List[str] = []
    for name, text in bash_scripts(render_scenario(scenario)).items():
        result = subprocess.run(
            ["bash", "-n"], input=text, capture_output=True, text=True
        )
        if result.returncode != 0:
            failures.append(f"{name}:\n{result.stderr}")
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_embedded_python_compiles(scenario: Scenario) -> None:
    # Bash expands `${...}` in these heredocs when the job runs, but zppy only
    # places such expansions inside Python string literals, so the rendered
    # text must already be valid Python.
    failures: List[str] = []
    for name, text in bash_scripts(render_scenario(scenario)).items():
        for match in PYTHON_HEREDOC.finditer(text):
            try:
                compile(match.group("body"), f"{name}:{match.group('name')}", "exec")
            except SyntaxError as error:
                failures.append(f"{name}: {match.group('name')}: {error}")
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_mpas_analysis_config_parses(scenario: Scenario) -> None:
    failures: List[str] = []
    for name, text in bash_scripts(render_scenario(scenario)).items():
        for match in MPAS_ANALYSIS_CFG_HEREDOC.finditer(text):
            parser = configparser.ConfigParser(interpolation=None, strict=True)
            try:
                parser.read_string(match.group("body"))
            except configparser.Error as error:
                failures.append(f"{name}: {match.group('name')}: {error}")
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_dependencies_are_listed_for_every_script(scenario: Scenario) -> None:
    files = render_scenario(scenario)
    scripts = {Path(name).stem for name in bash_scripts(files)}
    assert set(read_dependencies(files)) == scripts


def test_bundle_depends_only_on_jobs_outside_the_bundle() -> None:
    # bundle_ilamb holds the ilamb jobs and the e3sm_to_cmip land jobs they
    # depend on.
    files = render_scenario(SCENARIOS_BY_NAME["comprehensive_chrysalis"])
    assert read_dependencies(files)["bundle_ilamb"] == [
        "e3sm_to_cmip_atm_monthly_180x360_aave_1985-1986-0002.status",
        "e3sm_to_cmip_atm_monthly_180x360_aave_1987-1988-0002.status",
        "ts_atm_monthly_180x360_aave_1985-1986-0002.status",
        "ts_atm_monthly_180x360_aave_1987-1988-0002.status",
        "ts_land_monthly_1985-1986-0002.status",
        "ts_land_monthly_1987-1988-0002.status",
    ]


def test_write_scenarios(tmp_path: Path) -> None:
    output_dir = tmp_path / "rendered"
    write_scenarios(output_dir)
    for scenario in SCENARIOS:
        written = {
            path.name: path.read_text()
            for path in (output_dir / scenario.name).iterdir()
        }
        assert written == render_scenario(scenario)
    with pytest.raises(FileExistsError):
        write_scenarios(output_dir)
