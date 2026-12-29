import os
import pprint

import pytest
from configobj import ConfigObj, Section
from validate import Validator

from zppy.utils import get_tasks


def compare(actual, expected):
    if actual != expected:
        actual_keys = set(actual.keys())
        expected_keys = set(expected.keys())
        if actual_keys != expected_keys:
            only_in_actual = actual_keys - expected_keys
            print("only_in_actual={}".format(only_in_actual))
            assert only_in_actual == set()
            only_in_expected = expected_keys - actual_keys
            print("only_in_expected={}".format(only_in_expected))
            assert only_in_expected == set()
        incorrect_values = []
        for key in actual_keys:
            if isinstance(actual[key], Section):
                print("Calling `compare` again on {}".format(key))
                compare(actual[key], expected[key])
            elif actual[key] != expected[key]:
                incorrect_values.append((key, actual[key], expected[key]))
        print("incorrect_values=")
        for v in incorrect_values:
            print(v)
        assert incorrect_values == []


def get_config(config_file):
    # Subdirectory where templates are located
    defaults_dir = os.path.join("zppy", "defaults")

    # Read configuration file and validate it
    config = ConfigObj(
        config_file, configspec=os.path.join(defaults_dir, "default.ini")
    )
    validator = Validator()

    assert config.validate(validator)

    # Add templateDir to config
    config["default"]["templateDir"] = os.path.join("zppy", "templates")

    # For debugging
    DISPLAY_CONFIG = False
    if DISPLAY_CONFIG:
        with open("{}.txt".format(config_file), "w") as output:
            p = pprint.PrettyPrinter(indent=2, stream=output)
            p.pprint(config)
        pytest.maxdiff = None

    return config


def test_sections():
    config = get_config("tests/test_sections.cfg")

    # default
    actual_default = config["default"]
    expected_default = {
        "active": False,
        "account": "",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "constraint": "",
        "debug": False,
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "output": "OUTPUT",
        "nodes": 1,
        "parallel": "",
        "partition": "SHORT",
        "plugins": [],
        "reservation": "",
        "scheduler": "slurm",
        "qos": "regular",
        "templateDir": "zppy/templates",
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,TAUX,TAUY,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT,CLDTOT,CLDHGH,CLDMED,CLDLOW,U,PSL",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": [""],
    }
    compare(actual_default, expected_default)

    # simboard
    section_name = "simboard"
    actual_section = config[section_name]
    expected_section = {
        "enabled": False,
        "simulation_type": "development",
    }
    compare(actual_section, expected_section)

    # ts
    section_name = "ts"
    actual_section = config[section_name]
    expected_section = {
        "active": "True",
        "area_nm": "area",
        "dpf": 30,
        "extra_vars": "",
        "input_component": "",
        "job_nbr": 0,
        "mapping_file": "MAPPING_FILE_TS",
        "tpd": 1,
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT",
        "vrt_remap_vars": "",
        "vrt_in_file": "",
        "vrt_remap_file": "",
        "years": ["0001:0020:5"],
    }
    compare(actual_section, expected_section)
    actual_tasks = get_tasks(config, section_name)
    assert len(actual_tasks) == 1
    actual_task = actual_tasks[0]
    expected_task = {
        "active": "True",
        "account": "",
        "bundle": "",
        "area_nm": "area",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dpf": 30,
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "extra_vars": "",
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "job_nbr": 0,
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_TS",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 1,
        "output": "OUTPUT",
        "parallel": "",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "subsection": None,
        "templateDir": "zppy/templates",
        "tpd": 1,
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT",
        "vrt_remap_vars": "",
        "vrt_in_file": "",
        "vrt_remap_file": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0020:5"],
    }
    compare(actual_task, expected_task)

    # climo
    section_name = "climo"
    actual_section = config[section_name]
    expected_section = {
        "active": "True",
        "climo_jobs": 0,
        "exclude": False,
        "input_component": "",
        "mapping_file": "MAPPING_FILE_CLIMO",
        "nodes": 4,
        "parallel": "mpi",
        "vars": "",
        "years": ["0001:0050:50"],
    }
    compare(actual_section, expected_section)
    actual_tasks = get_tasks(config, section_name)
    compare(len(actual_tasks), 1)
    actual_task = actual_tasks[0]
    expected_task = {
        "active": "True",
        "account": "",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "climo_jobs": 0,
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "exclude": False,
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_CLIMO",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 4,
        "output": "OUTPUT",
        "parallel": "mpi",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "subsection": None,
        "templateDir": "zppy/templates",
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0050:50"],
    }
    compare(actual_task, expected_task)

    # tc_analysis: test an inactive task
    section_name = "tc_analysis"
    actual_section = config[section_name]
    assert actual_section["active"] == "False"
    actual_tasks = get_tasks(config, section_name)
    assert len(actual_tasks) == 0

    # e3sm_diags: test an excluded task
    section_name = "e3sm_diags"
    actual_section = config[section_name]
    assert "active" not in actual_section.keys()
    actual_tasks = get_tasks(config, section_name)
    assert len(actual_tasks) == 0


def test_subsections():
    config = get_config("tests/test_subsections.cfg")

    # default
    actual_default = config["default"]
    expected_default = {
        "active": False,
        "account": "",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "constraint": "",
        "debug": False,
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 1,
        "output": "OUTPUT",
        "parallel": "",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "templateDir": "zppy/templates",
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,TAUX,TAUY,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT,CLDTOT,CLDHGH,CLDMED,CLDLOW,U,PSL",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": [""],
    }
    compare(actual_default, expected_default)

    # ts
    section_name = "ts"
    actual_section = config[section_name]
    expected_section = {
        "active": "True",
        "area_nm": "area",
        "dpf": 30,
        "extra_vars": "",
        "input_component": "",
        "job_nbr": 0,
        "tpd": 1,
        "ts_grid1": {
            "area_nm": None,
            "dpf": None,
            "extra_vars": None,
            "input_component": None,
            "job_nbr": None,
            "mapping_file": "MAPPING_FILE_TS_GRID1",
            "tpd": None,
            "vrt_remap_vars": None,
            "vrt_in_file": None,
            "vrt_remap_file": None,
            "years": ["0001:0020:5"],
        },
        "ts_grid2": {
            "area_nm": None,
            "dpf": None,
            "extra_vars": None,
            "input_component": None,
            "job_nbr": None,
            "mapping_file": "MAPPING_FILE_TS_GRID2",
            "tpd": None,
            "vrt_remap_vars": None,
            "vrt_in_file": None,
            "vrt_remap_file": None,
            "years": ["0001:0020:10"],
        },
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT",
        "vrt_remap_vars": "",
        "vrt_in_file": "",
        "vrt_remap_file": "",
    }
    compare(actual_section, expected_section)
    actual_tasks = get_tasks(config, section_name)
    assert len(actual_tasks) == 2
    actual_task = actual_tasks[0]
    expected_task = {
        "active": "True",
        "account": "",
        "area_nm": "area",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dpf": 30,
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "extra_vars": "",
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "job_nbr": 0,
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_TS_GRID1",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 1,
        "output": "OUTPUT",
        "parallel": "",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "subsection": "ts_grid1",
        "templateDir": "zppy/templates",
        "tpd": 1,
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT",
        "vrt_remap_vars": "",
        "vrt_in_file": "",
        "vrt_remap_file": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0020:5"],
    }
    compare(actual_task, expected_task)
    actual_task = actual_tasks[1]
    expected_task = {
        "active": "True",
        "account": "",
        "area_nm": "area",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dpf": 30,
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "extra_vars": "",
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "job_nbr": 0,
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_TS_GRID2",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 1,
        "output": "OUTPUT",
        "parallel": "",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "subsection": "ts_grid2",
        "templateDir": "zppy/templates",
        "tpd": 1,
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "FSNTOA,FLUT,FSNT,FLNT,FSNS,FLNS,SHFLX,QFLX,PRECC,PRECL,PRECSC,PRECSL,TS,TREFHT",
        "vrt_remap_vars": "",
        "vrt_in_file": "",
        "vrt_remap_file": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0020:10"],
    }
    compare(actual_task, expected_task)

    # climo
    section_name = "climo"
    actual_section = config[section_name]
    expected_section = {
        "active": "True",
        "climo_grid1": {
            "input_component": None,
            "mapping_file": "MAPPING_FILE_CLIMO_GRID1",
            "nodes": None,
            "climo_jobs": None,
            "exclude": None,
            "vars": None,
        },
        "climo_grid2": {
            "input_component": None,
            "mapping_file": "MAPPING_FILE_CLIMO_GRID2",
            "years": ["0001:0100:50"],
            "partition": "LONG",
            "climo_jobs": None,
            "nodes": None,
            "exclude": None,
            "vars": None,
        },
        "exclude": False,
        "input_component": "",
        "mapping_file": "MAPPING_FILE_CLIMO",
        "climo_jobs": 0,
        "nodes": 4,
        "parallel": "mpi",
        "vars": "",
        "years": ["0001:0050:50"],
    }
    compare(actual_section, expected_section)
    actual_tasks = get_tasks(config, section_name)
    assert len(actual_tasks) == 2
    actual_task = actual_tasks[0]
    expected_task = {
        "active": "True",
        "account": "",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "climo_jobs": 0,
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "exclude": False,
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_CLIMO_GRID1",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 4,
        "output": "OUTPUT",
        "parallel": "mpi",
        "partition": "SHORT",
        "plugins": [],
        "qos": "regular",
        "reservation": "",
        "scheduler": "slurm",
        "subsection": "climo_grid1",
        "templateDir": "zppy/templates",
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0050:50"],
    }
    compare(actual_task, expected_task)
    actual_task = actual_tasks[1]
    expected_task = {
        "active": "True",
        "account": "",
        "bundle": "",
        "campaign": "none",
        "case": "CASE",
        "case_group": "",
        "climo_jobs": 0,
        "constraint": "",
        "debug": False,
        "default_case": "CASE",
        "dry_run": False,
        "environment_commands": "",
        "environment_commands_secondary": "",
        "exclude": False,
        "fail_on_dependency_skip": False,
        "frequency": "monthly",
        "grid": "",
        "infer_section_parameters": True,
        "infer_path_parameters": True,
        "input": "INPUT",
        "input_component": "",
        "input_files": "eam.h0",
        "input_subdir": "INPUT_SUBDIR",
        "mail_type": "",
        "mail_user": "",
        "mapping_file": "MAPPING_FILE_CLIMO_GRID2",
        "ncclimo_cmd": "ncclimo",
        "nco_path": "",
        "nodes": 4,
        "output": "OUTPUT",
        "parallel": "mpi",
        "partition": "LONG",
        "plugins": [],
        "reservation": "",
        "scheduler": "slurm",
        "qos": "regular",
        "subsection": "climo_grid2",
        "templateDir": "zppy/templates",
        "ts_atm_grid": "180x360_aave",
        "ts_atm_subsection": "",
        "ts_grid": "180x360_aave",
        "ts_land_grid": "180x360_aave",
        "ts_land_subsection": "",
        "ts_rof_subsection": "",
        "ts_num_years": 5,
        "ts_subsection": "",
        "vars": "",
        "walltime": "02:00:00",
        "www": "WWWW",
        "years": ["0001:0100:50"],
    }
    compare(actual_task, expected_task)


def test_subsection_defaults_do_not_override_section_values():
    # `get_tasks` lets a subsection inherit a section's value only when the
    # subsection's value is None, so every parameter of a `[[__many__]]` block
    # in the configspec must default to None.
    configspec = ConfigObj(
        [], configspec=os.path.join("zppy", "defaults", "default.ini")
    )
    non_none_defaults = []
    for section_name in configspec.configspec.sections:
        section = configspec.configspec[section_name]
        if "__many__" not in section.sections:
            continue
        for parameter, spec in section["__many__"].items():
            if "default=None" not in spec:
                non_none_defaults.append(f"[{section_name}] {parameter} = {spec}")
    assert non_none_defaults == []


def test_subsections_inherit_section_climo_jobs():
    config = ConfigObj(
        [
            "[default]",
            "case = CASE",
            "input = INPUT",
            "output = OUTPUT",
            "www = WWW",
            "[climo]",
            "active = True",
            "climo_jobs = 4",
            "  [[ inherits ]]",
            "  [[ overrides ]]",
            "  climo_jobs = 12",
        ],
        configspec=os.path.join("zppy", "defaults", "default.ini"),
    )
    assert config.validate(Validator())
    climo_jobs = {
        task["subsection"]: task["climo_jobs"] for task in get_tasks(config, "climo")
    }
    assert climo_jobs == {"inherits": 4, "overrides": 12}
