import argparse
import configparser
import errno
import importlib
import io
import os
import pprint
import shutil
from datetime import datetime, timezone
from typing import Any, List, Tuple

from configobj import ConfigObj
from mache import MachineInfo
from validate import Validator

from zppy.bundle import Bundle, predefined_bundles
from zppy.climo import climo
from zppy.e3sm_diags import e3sm_diags
from zppy.e3sm_to_cmip import e3sm_to_cmip
from zppy.global_time_series import global_time_series
from zppy.ilamb import ilamb
from zppy.livvkit import livvkit
from zppy.logger import _setup_custom_logger
from zppy.mpas_analysis import mpas_analysis
from zppy.pcmdi_diags import pcmdi_diags
from zppy.provenance import (
    build_provenance_extras,
    copy_config_for_provenance,
    parse_env_case_xml,
    resolve_case_group,
    write_provenance_settings,
)
from zppy.simboard import (
    infer_simboard_www,
    simboard,
    simboard_enabled,
    validate_simboard_config,
    validate_www_access,
)
from zppy.tc_analysis import tc_analysis
from zppy.ts import ts
from zppy.utils import check_status, submit_script

logger = _setup_custom_logger(__name__)


def main():
    args = _get_args()
    logger.info(
        "For help, please see https://e3sm-project.github.io/zppy. Ask questions at https://github.com/E3SM-Project/zppy/discussions/categories/q-a."
    )
    # Subdirectory where templates are located
    template_dir: str = os.path.join(os.path.dirname(__file__), "templates")
    # Subdirectory where defaults are located
    defaults_dir: str = os.path.join(os.path.dirname(__file__), "defaults")
    # Warn if templateDir is outside the active conda environment. This can
    # happen when PYTHONPATH points to a local zppy clone and takes precedence
    # over the conda env's site-packages.
    conda_prefix: str = os.environ.get("CONDA_PREFIX", "")
    if conda_prefix and not template_dir.startswith(conda_prefix):
        logger.warning(
            f"templateDir '{template_dir}' is outside the active conda environment "
            f"'{conda_prefix}'. This is likely caused by PYTHONPATH including a local "
            f"zppy clone. Consider running 'unset PYTHONPATH' before activating the "
            f"conda environment."
        )
    # Read configuration file and validate it
    default_config: str = os.path.join(defaults_dir, "default.ini")
    user_config: ConfigObj = ConfigObj(args.config, configspec=default_config)
    user_config, plugins = _handle_plugins(user_config, default_config, args)
    config: ConfigObj = _handle_campaigns(user_config, default_config, defaults_dir)
    # Validate
    _validate_config(config)
    # Add templateDir to config
    config["default"]["templateDir"] = template_dir
    # Resolve machine info up-front so provenance can include machine-aware
    # diagnostics URLs (see issue #831).
    machine_info = _get_machine_info(config)
    config = _determine_parameters(machine_info, config)
    # Build provenance metadata (case_name, machine, hpc_username,
    # diagnostics_url) from env_case.xml + mache web_portal config.
    provenance_extras = build_provenance_extras(config["default"], machine_info)
    # Get timestamp for provenance
    # Provenance cfg/settings will be placed in both `output` and `www`
    ts_utc = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    # Output script directory
    output = config["default"]["output"]
    username = os.environ.get("USER")
    output = output.replace("$USER", username)
    script_dir = os.path.join(output, "post/scripts")
    job_ids_file = os.path.join(script_dir, "jobids.txt")
    provenance = os.path.join(script_dir, f"provenance.{ts_utc}.cfg")
    provenance_settings = os.path.join(script_dir, f"provenance.{ts_utc}.settings")
    try:
        os.makedirs(script_dir)
    except OSError as exc:
        if exc.errno != errno.EEXIST:
            raise OSError("Cannot create script directory")
    copy_config_for_provenance(args.config, provenance)
    write_provenance_settings(provenance_settings, provenance_extras)
    # Web output directory
    # A dry run must not touch `www`. It is a shared, published location --
    # with `[simboard] enabled = True` it is inferred to the machine-wide
    # diagnostics_archive -- so creating directories and copying provenance
    # there would publish artifacts for a run that never happens.
    www = config["default"]["www"]
    username = os.environ.get("USER")
    www = www.replace("$USER", username)
    validate_www_access(config, www, config["default"]["case"])
    if not config["default"]["dry_run"]:
        www_case_dir = os.path.join(www, config["default"]["case"])
        www_provenance = os.path.join(www_case_dir, f"provenance.{ts_utc}.cfg")
        www_provenance_settings = os.path.join(
            www_case_dir, f"provenance.{ts_utc}.settings"
        )
        try:
            os.makedirs(www_case_dir)
        except OSError as exc:
            if exc.errno != errno.EEXIST:
                raise OSError(
                    f"Cannot create www case directory {www_case_dir}"
                ) from exc
        copy_config_for_provenance(args.config, www_provenance)
        if os.path.isfile(provenance_settings):
            shutil.copy(provenance_settings, www_provenance_settings)
    if args.last_year:
        config["default"]["last_year"] = args.last_year
    _launch_scripts(config, script_dir, job_ids_file, plugins)


def _get_args():
    # Command line parser
    parser = argparse.ArgumentParser(
        description="Launch E3SM post-processing tasks", usage="zppy -c <config>"
    )
    parser.add_argument(
        "-c", "--config", type=str, help="configuration file", required=True
    )
    parser.add_argument(
        "-l", "--last-year", type=int, help="last year to process", required=False
    )
    args = parser.parse_args()
    return args


def _handle_plugins(
    user_config: ConfigObj, default_config: str, args
) -> Tuple[ConfigObj, List[Any]]:
    # Load all external plugins. Build a list.
    plugins = []
    if "plugins" in user_config["default"].keys():
        for plugin_name in user_config["default"]["plugins"]:
            # Load plugin module
            try:
                plugin_module = importlib.import_module(plugin_name)
            except BaseException:
                raise ValueError(
                    f"Could not load external zppy plugin module {plugin_name}"
                )
            # Path
            plugin_path = plugin_module.__path__[0]
            # Add to list
            plugins.append(
                {"name": plugin_name, "module": plugin_module, "path": plugin_path}
            )
    # Read configuration files again, this time including all plugins
    with open(default_config) as f:
        default = f.read()
    for plugin in plugins:
        # Read plugin 'default.ini' if it exists
        plugin_default_file = os.path.join(plugin["path"], "defaults/default.ini")
        logger.info(plugin_default_file)
        if os.path.isfile(plugin_default_file):
            with open(plugin_default_file) as f:
                default += "\n" + f.read()
    user_config = ConfigObj(args.config, configspec=io.StringIO(default))
    return user_config, plugins


def _handle_campaigns(
    user_config: ConfigObj, default_config: str, defaults_dir: str
) -> ConfigObj:
    # Handle 'campaign' option
    if "campaign" in user_config["default"]:
        campaign = user_config["default"]["campaign"]
    else:
        campaign = "none"
    if campaign != "none":
        campaign_file = os.path.join(defaults_dir, f"{campaign}.cfg")
        if not os.path.exists(campaign_file):
            raise ValueError(f"{campaign} does not appear to be a known campaign")
        campaign_config = ConfigObj(campaign_file, configspec=default_config)
        # merge such that user_config takes priority over campaign_config
        campaign_config.merge(user_config)
        config = campaign_config
    else:
        config = user_config
    return config


def _validate_config(config):
    validator = Validator()

    result = config.validate(validator)
    if result is not True:
        pp = pprint.PrettyPrinter(indent=2, width=10)
        pp.pprint(result)
        logger.critical("Validation results={}".format(result))
        raise ValueError(
            "Configuration file validation failed. Parameters listed as false in the validation results have invalid values."
        )
    else:
        logger.info("Configuration file validation passed.")


def _get_machine_info(config: ConfigObj) -> MachineInfo:
    if ("machine" not in config["default"]) or (config["default"]["machine"] == ""):
        if "E3SMU_MACHINE" in os.environ:
            # Use the machine identified by E3SM-Unified
            machine = os.environ["E3SMU_MACHINE"]
        else:
            # MachineInfo below will then call `discover_machine()`,
            # which only works on log-in nodes.
            machine = None
    else:
        # If `machine` is set, then MachineInfo can bypass the
        # `discover_machine()` function.
        machine = config["default"]["machine"]
    return MachineInfo(machine=machine)


def _determine_parameters(machine_info: MachineInfo, config: ConfigObj) -> ConfigObj:
    default_machine = machine_info.machine
    (
        default_account,
        default_partition,
        default_constraint,
        _,
    ) = machine_info.get_account_defaults()
    unified_base = machine_info.config.get("e3sm_unified", "base_path")
    config["default"]["diagnostics_base_path"] = machine_info.config.get(
        "diagnostics", "base_path"
    )
    try:
        config["default"]["web_portal_base_path"] = machine_info.config.get(
            "web_portal", "base_path"
        )
    except (configparser.NoSectionError, configparser.NoOptionError):
        config["default"]["web_portal_base_path"] = ""
    try:
        config["default"]["web_portal_base_url"] = machine_info.config.get(
            "web_portal", "base_url"
        )
    except (configparser.NoSectionError, configparser.NoOptionError):
        config["default"]["web_portal_base_url"] = ""

    # Determine machine to decide which header files to use
    if ("machine" not in config["default"]) or (config["default"]["machine"] == ""):
        config["default"]["machine"] = default_machine
    # Determine account
    if config["default"]["account"] == "":
        if default_account:
            config["default"]["account"] = default_account
        elif config["default"]["machine"] in ["compy", "pm-cpu", "pm-gpu", "chrysalis"]:
            config["default"]["account"] = "e3sm"
        elif config["default"]["machine"] == "anvil":
            config["default"]["account"] = "condo"
        else:
            raise ValueError(f"Invalid machine {config['default']['machine']}")
    # Determine partition
    if ("partition" not in config["default"]) or (config["default"]["partition"] == ""):
        config["default"]["partition"] = default_partition
    _set_scheduler(machine_info, config)
    if ("constraint" not in config["default"]) or (
        config["default"]["constraint"] == ""
    ):
        config["default"]["constraint"] = default_constraint
    if config["default"]["machine"] in ["pm-cpu", "pm-gpu"]:
        constraint = config["default"]["constraint"]
        if constraint not in ["cpu", "gpu"]:
            raise ValueError(
                f'Expected Perlmutter constraint to be "cpu" or '
                f'"gpu" but got: {constraint}'
            )
    # Determine environment_commands
    if config["default"]["environment_commands"] == "":
        machine = config["default"]["machine"]
        config["default"][
            "environment_commands"
        ] = f"source {unified_base}/load_latest_e3sm_unified_{machine}.sh"
    _set_default_www(machine_info, config)
    return config


def _set_scheduler(machine_info: MachineInfo, config: ConfigObj) -> None:
    """
    Choose the batch scheduler, and the scheduler-specific defaults.

    An empty ``scheduler`` means the one mache lists for the machine. Only
    Flux is taken from mache: zppy does not support PBS, so machines mache
    lists with it keep using Slurm, as they did before ``scheduler`` existed.
    """
    system = machine_info.config.get("parallel", "system", fallback="slurm")
    if config["default"].get("scheduler", "") == "":
        config["default"]["scheduler"] = "flux" if system == "flux" else "slurm"
    if config["default"]["scheduler"] != "flux":
        return

    # Flux schedules by queue, which zppy takes from `partition`. mache lists
    # Flux queues under `queues` rather than `partitions`, so default to the
    # first of those.
    if not config["default"]["partition"]:
        queues = machine_info.config.get("parallel", "queues", fallback="")
        config["default"]["partition"] = queues.split(",")[0].strip()
    for parameter in ("mail_type", "mail_user", "reservation", "constraint"):
        if config["default"].get(parameter):
            logger.warning(
                f"{parameter} is not supported with the Flux scheduler and "
                f"will be ignored."
            )


def _set_default_www(machine_info: MachineInfo, config: ConfigObj) -> None:
    # Keep SimBoard-specific validation active even when `www` is already set,
    # because `[simboard] enabled = True` still requires validating
    # `simulation_type`.
    validate_simboard_config(config)
    if config["default"]["www"] != "":
        return

    if not simboard_enabled(config):
        raise ValueError(
            "www is empty. Provide [default] www or set `enabled = True` in "
            "the [simboard] section to infer a SimBoard-compatible "
            "diagnostics_archive path. Note: inference requires "
            "web_portal.base_path in Mache configuration."
        )

    # The case group adds a grouping level to the inferred path. It comes from
    # env_case.xml, falling back to cfg `case_group`; `resolve_case_group`
    # warns when neither is set.
    config_default = config["default"]
    input_dir = config_default.get("input", "")
    xml_case_group = (
        parse_env_case_xml(input_dir).get("case_group", "") if input_dir else ""
    )
    case_group = resolve_case_group(config_default, xml_case_group)
    config["default"]["www"] = infer_simboard_www(machine_info, config, case_group)


def _launch_scripts(config: ConfigObj, script_dir, job_ids_file, plugins) -> None:
    existing_bundles: List[Bundle] = []

    # predefined bundles
    existing_bundles = predefined_bundles(config, script_dir, existing_bundles)

    # simboard configuration task
    existing_bundles = simboard(config, script_dir, existing_bundles, job_ids_file)

    # climo tasks
    existing_bundles = climo(config, script_dir, existing_bundles, job_ids_file)

    # time series tasks
    existing_bundles = ts(config, script_dir, existing_bundles, job_ids_file)

    # e3sm_to_cmip tasks
    existing_bundles = e3sm_to_cmip(config, script_dir, existing_bundles, job_ids_file)

    # tc_analysis tasks
    existing_bundles = tc_analysis(config, script_dir, existing_bundles, job_ids_file)

    # e3sm_diags tasks
    existing_bundles = e3sm_diags(config, script_dir, existing_bundles, job_ids_file)

    # mpas_analysis tasks
    existing_bundles = mpas_analysis(config, script_dir, existing_bundles, job_ids_file)

    # global time series tasks
    existing_bundles = global_time_series(
        config, script_dir, existing_bundles, job_ids_file
    )

    # ilamb tasks
    existing_bundles = ilamb(config, script_dir, existing_bundles, job_ids_file)

    # livvkit tasks
    existing_bundles = livvkit(config, script_dir, existing_bundles, job_ids_file)

    # pcmdi_diags tasks
    existing_bundles = pcmdi_diags(config, script_dir, existing_bundles, job_ids_file)

    # zppy external plugins
    for plugin in plugins:
        # Get plugin module function
        plugin_func = getattr(plugin["module"], plugin["name"])
        # Call plugin
        existing_bundles = plugin_func(
            plugin["path"], config, script_dir, existing_bundles, job_ids_file
        )

    # Submit bundle jobs
    for b in existing_bundles:
        skip = check_status(b.bundle_status)
        if skip:
            continue
        b.display_dependencies()
        b.render(config)
        if not b.dry_run:
            submit_script(
                b.bundle_file,
                b.bundle_status,
                b.export,
                job_ids_file,
                dependFiles=list(b.dependencies_external),
                fail_on_dependency_skip=config["default"]["fail_on_dependency_skip"],
                scheduler=config["default"]["scheduler"],
            )
