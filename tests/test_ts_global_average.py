import os
import subprocess
from typing import Any, Dict, Tuple

import jinja2
import pytest

# Test the template in this working tree, not that of an installed zppy.
TEMPLATE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "zppy", "templates"
)

BASE_PARAMETERS: Dict[str, Any] = {
    "area_nm": "area",
    "case": "case_name",
    "component": "atm",
    "debug": "False",
    "environment_commands": "",
    "extra_vars": "",
    "frequency": "monthly",
    "grid": "glb",
    "input_files": "eam.h0",
    "input_subdir": "hist",
    "job_nbr": 0,
    "nco_path": "",
    "parallel": "",
    "prc_typ": "eam",
    "prefix": "ts_atm_monthly_glb_1850-1850-0001",
    "vars": "",
    "vrt_remap_vars": "",
    "ypf": 1,
    "yr_end": 1850,
    "yr_start": 1850,
}

# Stands in for ncks on a file with these variables. U and V are 3D.
NCKS = """#!/bin/bash
if [[ "$1" == "--lst_hrz" ]]; then
  if [[ -n "${OLD_NCO}" ]]; then
    # NCO without this option prints its help text.
    echo "ncks Command line options cheatsheet"
    exit 1
  fi
  echo "OMEGA500,U10,TREFHT,U_at_10m_above_surface"
  exit 0
fi
[[ ",OMEGA500,U10,TREFHT,U_at_10m_above_surface,U,V," == *",$3,"* ]]
"""

NCCLIMO = """#!/bin/bash
echo "$@" > "${NCCLIMO_LOG}"
touch output/result.nc
"""


def run_ts(
    tmp_path, variables: str, mapping_file: str = "glb", old_nco: bool = False
) -> Tuple[str, str, str]:
    """Run the rendered script. Return its status, its output and the variables
    given to ncclimo."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, content in [
        ("ncks", NCKS),
        ("ncclimo", NCCLIMO),
        ("conda", "#!/bin/bash\n"),
    ]:
        (bin_dir / name).write_text(content)
        (bin_dir / name).chmod(0o755)
    (tmp_path / "hist").mkdir()
    (tmp_path / "hist" / "case_name.eam.h0.1850-01.nc").touch()
    script_dir = tmp_path / "scripts"
    script_dir.mkdir()

    parameters = dict(
        BASE_PARAMETERS,
        input=str(tmp_path),
        mapping_file=mapping_file,
        output=str(tmp_path),
        scriptDir=str(script_dir),
        vars=variables,
    )
    template_env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(searchpath=TEMPLATE_DIR)
    )
    script = template_env.get_template("ts.bash").render(**parameters)
    # ncclimo creates the output directory itself.
    script = script.replace("cat input.txt |", "mkdir -p output; cat input.txt |")
    log = tmp_path / "ncclimo.log"
    result = subprocess.run(
        ["bash", "-c", script],
        env=dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            SLURM_JOBID="1",
            NCCLIMO_LOG=str(log),
            OLD_NCO="1" if old_nco else "",
        ),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
    )
    status = (script_dir / f"{parameters['prefix']}.status").read_text().strip()
    arguments = log.read_text().split() if log.exists() else []
    used = arguments[arguments.index("-v") + 1] if "-v" in arguments else ""
    return status, result.stdout, used


@pytest.mark.parametrize(
    "variables, expected",
    [
        # https://github.com/E3SM-Project/zppy/issues/756
        ("OMEGA500,U,U10,V,TREFHT", "OMEGA500,U10,TREFHT"),
        # https://github.com/E3SM-Project/zppy/issues/824
        ("TREFHT,U_at_10m_above_surface", "TREFHT,U_at_10m_above_surface"),
        ("U,TREFHT", "TREFHT"),
        ("TREFHT", "TREFHT"),
    ],
)
def test_only_horizontal_variables_are_averaged(tmp_path, variables, expected):
    status, output, used = run_ts(tmp_path, variables)
    assert (status, used) == ("OK", expected)
    assert ("skipping U:" in output) == ("U" in variables.split(","))


def test_missing_variable_is_left_for_ncclimo_to_report(tmp_path):
    _, output, used = run_ts(tmp_path, "TREFHT,NOT_A_VARIABLE")
    assert used == "TREFHT,NOT_A_VARIABLE"
    assert "skipping" not in output


def test_no_horizontal_variables_is_an_error(tmp_path):
    status, output, used = run_ts(tmp_path, "U,V")
    assert (status, used) == ("ERROR (8)", "")
    assert "None of the requested vars can be averaged globally: U,V" in output


def test_old_nco_skips_only_u(tmp_path):
    status, output, used = run_ts(tmp_path, "OMEGA500,U,U10,V", old_nco=True)
    assert (status, used) == ("OK", "OMEGA500,U10,V")
    assert "WARNING" in output


def test_empty_vars_is_left_to_ncclimo(tmp_path):
    status, _, used = run_ts(tmp_path, "")
    assert (status, used) == ("OK", "")


def test_other_mappings_keep_all_variables(tmp_path):
    status, output, used = run_ts(tmp_path, "OMEGA500,U,U10,V", mapping_file="")
    assert (status, used) == ("OK", "OMEGA500,U,U10,V")
    assert "skipping" not in output
