import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import jinja2
import pytest

# Test the template in this working tree, not that of an installed zppy.
TEMPLATE_DIR: str = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "zppy", "templates"
)

BASE_PARAMETERS: Dict[str, Any] = {
    "case": "case_name",
    "cfg": "",
    "climo_diurnal_frequency": "diurnal_8xdaily",
    "grid": "180x360_aave",
    "machine": "chrysalis",
    "output": "/path/to/output",
    "prefix": "e3sm_diags_atm_model_vs_obs_1985-2004",
    "ref_name": "ref_case",
    "ref_year1": 1985,
    "ref_year2": 2004,
    "reference_data_path": "/path/to/ref/clim",
    "reference_data_path_climo_diurnal": "/path/to/ref/clim_diurnal_8xdaily",
    "reference_data_path_land": "/path/to/ref/land",
    "scriptDir": "/path/to/scripts",
    "sets": ["lat_lon", "lat_lon_land", "diurnal_cycle"],
    "year1": 1985,
    "year2": 2004,
}
ATM: str = "/path/to/output/post/atm/180x360_aave"
LND: str = "/path/to/output/post/lnd/180x360_aave"
TEST_LINKS: str = "${case}_${Y1}-${Y2}"
REF_LINKS: str = "ref_case_${ref_Y1}-${ref_Y2}_ref"


def render(run_type: str, **parameters: Any) -> str:
    template_env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(searchpath=TEMPLATE_DIR)
    )
    return template_env.get_template("e3sm_diags.bash").render(
        **{**BASE_PARAMETERS, "run_type": run_type, **parameters}
    )


TEST_DIRS: Dict[str, str] = {
    "climo_dir_primary": f"{ATM}/clim_links/{TEST_LINKS}",
    "climo_dir_primary_land": f"{LND}/clim_links/{TEST_LINKS}",
    "climo_diurnal_dir_primary": f"{ATM}/clim_diurnal_8xdaily_links/{TEST_LINKS}",
}
REF_DIRS: Dict[str, str] = {
    "climo_dir_ref": f"{ATM}/clim_links/{REF_LINKS}",
    "climo_dir_ref_land": f"{LND}/clim_links/{REF_LINKS}",
    "climo_diurnal_dir_ref": f"{ATM}/clim_diurnal_8xdaily_links/{REF_LINKS}",
}


@pytest.mark.parametrize(
    "run_type, expected",
    [("model_vs_obs", TEST_DIRS), ("model_vs_model", {**TEST_DIRS, **REF_DIRS})],
)
def test_climo_links_are_outside_the_temporary_workdir(
    run_type: str, expected: Dict[str, str]
) -> None:
    lines: List[str] = render(run_type).splitlines()
    for variable, directory in expected.items():
        assert f"{variable}={directory}" in lines


def test_same_case_and_years_have_separate_test_and_ref_links() -> None:
    script: str = render("model_vs_model", ref_name=BASE_PARAMETERS["case"])
    names: List[str] = [*TEST_DIRS, *REF_DIRS]
    # Expand the paths, since the years are in different bash variables.
    assignments: List[str] = re.findall(
        rf"^(?:(?:case|Y1|Y2|ref_Y1|ref_Y2)|(?:{'|'.join(names)}))=.*$",
        script,
        re.MULTILINE,
    )
    echo: str = "\n".join(f'echo "${name}"' for name in names)
    result = subprocess.run(
        ["bash", "-c", "\n".join(assignments) + "\n" + echo],
        capture_output=True,
        check=True,
        text=True,
    )

    directories: List[str] = result.stdout.splitlines()
    assert f"{ATM}/clim_links/case_name_1985-2004" in directories
    assert len(set(directories)) == len(names)


def get_function(name: str) -> str:
    match = re.search(
        rf"^{name}\(\)\n{{.*?^}}", render("model_vs_obs"), re.DOTALL | re.MULTILINE
    )
    assert match is not None
    return match.group(0)


@pytest.mark.parametrize(
    "function, file_name",
    [
        ("create_links_climo", "case_name_ANN_{years}_climo.nc"),
        (
            "create_links_climo_diurnal",
            "case_name.eam.h3_ANN_{years}_climo.nc",
        ),
    ],
)
def test_links_select_years_and_can_be_shared(
    tmp_path: Path, function: str, file_name: str
) -> None:
    source: Path = tmp_path / "source"
    source.mkdir()
    wanted: Path = source / file_name.format(years="198501_200412")
    wanted.touch()
    (source / file_name.format(years="200501_202412")).touch()
    links: Path = tmp_path / "output" / "links"
    links.mkdir(parents=True)
    # A link from an earlier run, to a file that has since been renamed.
    (links / file_name.format(years="198501_200412_old")).symlink_to(source / "gone")

    functions: str = f"{get_function('link_climo_file')}\n{get_function(function)}"
    call: str = f"{function} {source} {links} case_name 1985 2004 1"
    # The second call stands for a rerun, or another job that shares the directory.
    subprocess.run(
        ["bash", "-c", f"{functions}\n{call}\n{call}"], cwd=tmp_path, check=True
    )

    assert [link.name for link in links.iterdir()] == [wanted.name]
    assert os.readlink(links / wanted.name) == str(wanted)


def test_warn_when_a_link_changes_to_another_file(tmp_path: Path) -> None:
    files: List[Path] = [tmp_path / name / "ANN_climo.nc" for name in ("a", "b")]
    for file in files:
        file.parent.mkdir()
        file.touch()
    links: Path = tmp_path / "links"
    links.mkdir()
    calls: str = "\n".join(f"link_climo_file {file} {links}" for file in files)
    result = subprocess.run(
        ["bash", "-c", f"{get_function('link_climo_file')}\n{calls}"],
        capture_output=True,
        check=True,
        text=True,
    )

    assert result.stdout.count("WARNING") == 1
    assert os.readlink(links / "ANN_climo.nc") == str(files[1])


def test_missing_climo_files_are_an_error(tmp_path: Path) -> None:
    source: Path = tmp_path / "source"
    source.mkdir()
    functions: str = (
        f"{get_function('link_climo_file')}\n{get_function('create_links_climo')}"
    )
    # Write the status file in tmp_path rather than the configured scriptDir.
    functions = functions.replace(BASE_PARAMETERS["scriptDir"], str(tmp_path))
    links: Path = tmp_path / "links"
    call: str = f"create_links_climo {source} {links} case_name 1985 2004 3"
    result = subprocess.run(
        ["bash", "-c", f"{functions}\n{call}"],
        capture_output=True,
        cwd=tmp_path,
        text=True,
    )

    assert result.returncode == 3
    assert f"ERROR: climo file not found: {source}/case_name" in result.stdout
    status: Path = tmp_path / f"{BASE_PARAMETERS['prefix']}.status"
    assert status.read_text() == "ERROR (3)\n"
