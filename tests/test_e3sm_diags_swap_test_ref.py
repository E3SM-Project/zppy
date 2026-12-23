import os
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import jinja2
import pytest

# Test the template in this working tree, not that of an installed zppy.
TEMPLATE_DIR: str = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "zppy", "templates"
)

PARAMETERS: Dict[str, Any] = {
    "cfg": "",
    "multiprocessing": False,
    "num_workers": 1,
    "output": "/path/to/output",
    "output_format": ["png"],
    "output_format_subplot": [],
    "ref_final_yr": 2004,
    "ref_start_yr": 1985,
    "ref_year1": 1985,
    "ref_year2": 2004,
    "reference_data_path_tc": "/path/to/ref/tc",
    "run_type": "model_vs_model",
    "short_ref_name": "short_ref",
    "ts_num_years": 20,
    "ts_num_years_ref": 20,
    "year1": 2005,
    "year2": 2024,
}
# Bash variables are not expanded here, since only the rendered Python is executed.
PATHS: Dict[str, Tuple[str, str]] = {
    "param": ("${climo_dir_primary}", "${climo_dir_ref}"),
    "land_param": ("${climo_dir_primary_land}", "${climo_dir_ref_land}"),
    "dc_param": ("${climo_diurnal_dir_primary}", "${climo_diurnal_dir_ref}"),
    "tc_param": (
        "/path/to/output/post/atm/tc-analysis_${Y1}_${Y2}",
        "/path/to/ref/tc",
    ),
}


def new_parameter() -> SimpleNamespace:
    # e3sm_diags uses "" for names that are not set.
    return SimpleNamespace(test_name="", short_test_name="", ref_name="")


def run_parameter_code(sets: List[str], swap_test_ref: bool) -> Dict[str, Any]:
    template_env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(searchpath=TEMPLATE_DIR)
    )
    script: str = template_env.get_template("e3sm_diags.bash").render(
        **PARAMETERS, sets=sets, swap_test_ref=swap_test_ref
    )
    start: int = script.index("param = CoreParameter()")
    code: str = script[start : script.index("# Run\nrunner.sets_to_run", start)]
    namespace: Dict[str, Any] = {
        "CoreParameter": new_parameter,
        "DiurnalCycleParameter": new_parameter,
        "EnsoDiagsParameter": new_parameter,
        "LatLonLandParameter": new_parameter,
        "MPpartitionParameter": new_parameter,
        "PrecipPDFParameter": new_parameter,
        "QboParameter": new_parameter,
        "StreamflowParameter": new_parameter,
        "TCAnalysisParameter": new_parameter,
        "TropicalSubseasonalParameter": new_parameter,
        "short_name": "short_test",
        # Set in the script before the parameters are created.
        "end_yr": 2024,
        "num_years": 20,
        "ref_start_yr": 1985,
        "start_yr": 2005,
        "test_ts": "/path/to/test/ts",
    }
    exec(code, namespace)
    return namespace


@pytest.mark.parametrize("swap_test_ref", [False, True])
@pytest.mark.parametrize(
    "sets, names",
    [
        (["lat_lon"], ["param"]),
        (["lat_lon_land"], ["land_param"]),
        (["lat_lon", "lat_lon_land"], ["param", "land_param"]),
        (["diurnal_cycle"], ["dc_param"]),
        (["tc_analysis"], ["tc_param"]),
    ],
)
def test_swap_test_ref(sets: List[str], names: List[str], swap_test_ref: bool) -> None:
    namespace: Dict[str, Any] = run_parameter_code(sets, swap_test_ref)
    for name in names:
        param: SimpleNamespace = namespace[name]
        test: Tuple[str, ...] = (
            param.test_data_path,
            param.test_name,
            param.short_test_name,
        )
        ref: Tuple[str, ...] = (
            param.reference_data_path,
            param.ref_name,
            param.short_ref_name,
        )
        if swap_test_ref:
            test, ref = ref, test
        assert test == (PATHS[name][0], "${case}", "short_test")
        assert ref == (PATHS[name][1], "${ref_name}", "short_ref")


@pytest.mark.parametrize("swap_test_ref", [False, True])
@pytest.mark.parametrize(
    "set_name, name, test_years",
    [
        ("enso_diags", "enso_param", ("2005", "2024")),
        ("tropical_subseasonal", "trop_param", ("2005", "2024")),
        ("qbo", "qbo_param", ("2005", "2024")),
        ("mp_partition", "mp_param", ("2005", "2024")),
        ("precip_pdf", "precip_pdf_param", ("2005", "2024")),
        ("streamflow", "streamflow_param", ("2005", "2024")),
        ("tc_analysis", "tc_param", ("${Y1}", "${Y2}")),
    ],
)
def test_swap_test_ref_years(
    set_name: str, name: str, test_years: Tuple[str, str], swap_test_ref: bool
) -> None:
    # e3sm_diags selects the data with these years, so they must follow the paths.
    param: SimpleNamespace = run_parameter_code([set_name], swap_test_ref)[name]
    test: Tuple[str, str] = (str(param.test_start_yr), str(param.test_end_yr))
    ref: Tuple[str, str] = (str(param.ref_start_yr), str(param.ref_end_yr))
    if swap_test_ref:
        test, ref = ref, test
    assert test == test_years
    assert ref == ("1985", "2004")
