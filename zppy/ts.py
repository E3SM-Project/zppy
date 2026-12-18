from typing import Any, Dict, List, Tuple

from configobj import ConfigObj

from zppy.bundle import handle_bundles
from zppy.utils import (
    ParameterInferenceType,
    check_status,
    get_file_names,
    get_tasks,
    get_value_from_parameter,
    get_years,
    initialize_template,
    make_executable,
    set_component_and_prc_typ,
    set_grid,
    set_mapping_file,
    set_value_of_parameter_if_undefined,
    submit_script,
    write_settings_file,
)


# -----------------------------------------------------------------------------
def ts(config: ConfigObj, script_dir: str, existing_bundles, job_ids_file):

    template, _ = initialize_template(config, "ts.bash")

    # --- List of tasks ---
    tasks: List[Dict[str, Any]] = get_tasks(config, "ts")
    if len(tasks) == 0:
        return existing_bundles

    # --- Generate and submit ts scripts ---
    for c in tasks:
        set_mapping_file(c)
        set_grid(c)
        set_component_and_prc_typ(c)
        # Defaults for vertical regrid params (only used when vrt_remap_vars is set)
        if c["vrt_remap_vars"] != "":
            default_vrt_remap_file = f"{c['diagnostics_base_path']}/e3sm_to_cmip_data/maps/vrt_remap_plev19.nc"
            set_value_of_parameter_if_undefined(
                c,
                "vrt_remap_file",
                default_vrt_remap_file,
                ParameterInferenceType.PATH_INFERENCE,
            )
        year_sets: List[Tuple[int, int]] = get_years(c["years"])
        # Loop over year sets
        for s in year_sets:
            c["yr_start"] = s[0]
            c["yr_end"] = s[1]
            if ("last_year" in c.keys()) and (c["yr_end"] > c["last_year"]):
                continue  # Skip this year set
            c["ypf"] = s[1] - s[0] + 1
            set_ncclimo_years(c)
            c["scriptDir"] = script_dir
            sub: str = get_value_from_parameter(
                c, "subsection", "grid", ParameterInferenceType.SECTION_INFERENCE
            )
            prefix = f"ts_{sub}_{c['yr_start']:04d}-{c['yr_end']:04d}-{c['ypf']:04d}"
            print(prefix)
            c["prefix"] = prefix
            bash_file, settings_file, status_file = get_file_names(script_dir, prefix)
            skip: bool = check_status(status_file)
            if skip:
                continue
            # Create script
            with open(bash_file, "w") as f:
                f.write(template.render(**c))
            make_executable(bash_file)
            write_settings_file(settings_file, c, s)
            export = "ALL"
            existing_bundles = handle_bundles(
                c, bash_file, export, existing_bundles=existing_bundles
            )
            if not c["dry_run"]:
                if c["bundle"] == "":
                    # Submit job
                    submit_script(
                        bash_file,
                        status_file,
                        export,
                        job_ids_file,
                        fail_on_dependency_skip=c["fail_on_dependency_skip"],
                    )
                else:
                    print(f"...adding to bundle {c['bundle']}")

            print(f"   environment_commands={c['environment_commands']}")

    return existing_bundles


# -----------------------------------------------------------------------------
def set_ncclimo_years(c: Dict[str, Any]) -> None:
    """Set the ncclimo year range for a chunk that starts in `start_month`.

    A chunk of `ypf` years starting in May ends in April of the calendar year
    after `yr_end`, so ncclimo needs `yr_end + 1` and one more year per file.
    The output directory and status files keep the chunk length (`ypf`).
    """
    start_month: int = c.get("start_month") or 1
    if start_month == 1:
        c["mth_srt"] = 0
        c["mth_end"] = 0
        c["yr_end_nco"] = c["yr_end"]
        c["ypf_nco"] = c["ypf"]
    else:
        c["mth_srt"] = start_month
        c["mth_end"] = start_month - 1
        c["yr_end_nco"] = c["yr_end"] + 1
        c["ypf_nco"] = c["ypf"] + 1
