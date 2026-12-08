import subprocess
from typing import List
from unittest import mock

import jinja2
import pytest
from configobj import ConfigObj

from tests.test_vertical_remap import BASE_PARAMETERS, TEMPLATE_DIR
from zppy.bundle import Bundle, handle_bundles, predefined_bundles
from zppy.ensemble import brace_expand, expand_ensemble, substitute
from zppy.ts import set_ncclimo_years

# Brace expansion ##############################################################


@pytest.mark.parametrize(
    "pattern",
    [
        "EN{00..09}",
        "EN{000..149}",
        "EN{00..149}",
        "EN{0..12}",
        "{1980..2019}{05,11}0100",
        "{1980..2015..5}{02,08}0100",
        "{a,b{1,2},c}x",
        "{10..1..3}",
        "plain",
        "no{group}",
    ],
)
def test_brace_expand_matches_bash(pattern):
    bash = subprocess.run(
        ["bash", "-c", f"printf '%s\\n' {pattern}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert brace_expand(pattern) == bash


# Placeholders #################################################################


def test_substitute_placeholders_and_offsets():
    values = {"init": "1980050100", "init_year": "1980", "init_month": "05"}
    assert substitute("{init_year}:{init_year+1}:2", values) == "1980:1981:2"
    assert substitute("{init_year+9}", values) == "1989"
    assert substitute("{init_year-1}", values) == "1979"
    assert substitute("{init_month}", values) == "05"
    assert substitute("case_{init}", values) == "case_1980050100"
    # Unrelated braces are left alone.
    assert substitute("${HOME}/{other}", values) == "${HOME}/{other}"


def test_substitute_rejects_offsets_other_than_init_year():
    with pytest.raises(ValueError, match="Only"):
        substitute("{init_month+1}", {"init_month": "05"})


def test_substitute_rejects_placeholder_without_ensemble_key():
    with pytest.raises(ValueError, match="ensemble_members"):
        substitute("{member}", {"init": "1980050100"})


# Expansion of the cfg #########################################################


def _config(**default):
    base = {
        "case": "S2D_{init}.{member}",
        "input": "/archive/S2D_{init}/{member}",
        "output": "/post/S2D_{init}/{member}",
        "ensemble_inits": ["{1980..1981}{05,11}0100"],
        "ensemble_members": ["EN{00..02}"],
    }
    base.update(default)
    return ConfigObj(
        {
            "default": base,
            "ts": {
                "start_month": "{init_month}",
                "years": ["{init_year}:{init_year+1}:2"],
                "atm_monthly_180x360_aave": {"input_subdir": "archive/atm/hist"},
            },
        }
    )


def test_expand_ensemble_runs_every_init_with_every_member():
    runs = expand_ensemble(_config())
    assert len(runs) == 4 * 3
    labels, run = runs[4]  # second init (1980110100), second member (EN01)
    assert labels == {"init": "1980110100", "member": "EN01"}
    assert run["default"]["case"] == "S2D_1980110100.EN01"
    assert run["default"]["input"] == "/archive/S2D_1980110100/EN01"
    assert run["default"]["output"] == "/post/S2D_1980110100/EN01"
    assert run["ts"]["start_month"] == "11"
    assert run["ts"]["years"] == ["1980:1981:2"]
    assert "ensemble_inits" not in run["default"]


def test_expand_ensemble_without_ensemble_keys_is_unchanged():
    config = ConfigObj({"default": {"case": "c", "input": "i", "output": "o"}})
    assert expand_ensemble(config) == [({}, config)]


def test_expand_ensemble_members_only():
    config = _config(
        case="LE.{member}", input="/a/LE.{member}", output="/p/LE.{member}"
    )
    config["default"].pop("ensemble_inits")
    config.pop("ts")
    runs = expand_ensemble(config)
    assert [labels for labels, _ in runs] == [
        {"member": "EN00"},
        {"member": "EN01"},
        {"member": "EN02"},
    ]


def test_expand_ensemble_rejects_init_placeholder_without_inits():
    config = _config(
        case="LE.{member}", input="/a/LE.{member}", output="/p/LE.{member}"
    )
    config["default"].pop("ensemble_inits")
    with pytest.raises(ValueError, match="needs ensemble_inits"):
        expand_ensemble(config)


def test_expand_ensemble_requires_placeholders_in_paths():
    with pytest.raises(ValueError, match=r"output must contain \{member\}"):
        expand_ensemble(_config(output="/post/S2D_{init}"))


def test_expand_ensemble_rejects_duplicates():
    with pytest.raises(ValueError, match="duplicate"):
        expand_ensemble(_config(ensemble_members=["EN00", "EN{00..01}"]))


@pytest.mark.parametrize("init", ["19800501", "1980130100", "1980023100"])
def test_expand_ensemble_rejects_invalid_init(init):
    with pytest.raises(ValueError, match="init"):
        expand_ensemble(_config(ensemble_inits=[init]))


def test_expand_ensemble_keys_only_in_default():
    config = _config()
    config["ts"]["ensemble_members"] = ["EN00"]
    with pytest.raises(ValueError, match="only be set in"):
        expand_ensemble(config)


# start_month in [ts] ##########################################################


def _render_ts(**overrides):
    c = dict(BASE_PARAMETERS, prc_typ="eam", vrt_remap_vars="", **overrides)
    set_ncclimo_years(c)
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(searchpath=TEMPLATE_DIR))
    return env.get_template("ts.bash").render(**c)


def test_ts_start_month_shifts_ncclimo_years():
    # May 1980 to April 1982: the layout of the S2D hindcasts.
    script = _render_ts(yr_start=1980, yr_end=1981, ypf=2, start_month=5)
    assert "--yr_srt=1980 \\\n--yr_end=1982 \\\n--mth_srt=5 \\\n--mth_end=4" in script
    assert "--ypf=3 \\" in script
    assert "year<=1982" in script
    assert "/ts/monthly/2yr" in script


def test_ts_default_start_month_is_unchanged():
    script = _render_ts(yr_start=1850, yr_end=1851, ypf=2)
    assert "--yr_end=1851 \\\n--ypf=2 \\" in script
    assert "mth_srt" not in script


# Bundles across members #######################################################


def _bundle_context(script_dir, name="ts_1980050100"):
    return {
        "bundle": name,
        "account": "my_account",
        "constraint": "",
        "dry_run": True,
        "debug": False,
        "environment_commands": "",
        "scriptDir": str(script_dir),
        "mail_type": "",
        "mail_user": "",
        "nodes": 1,
        "partition": "debug",
        "reservation": "",
        "qos": "regular",
        "walltime": "01:00:00",
        "fail_on_dependency_skip": False,
    }


def _render_bundle(bundle):
    config = ConfigObj(
        {
            "default": {
                "machine": "chrysalis",
                "account": "my_account",
                "templateDir": TEMPLATE_DIR,
            }
        }
    )
    bundle.render(config)
    with open(bundle.bundle_file) as f:
        return f.read()


def test_bundle_collects_members_of_one_init(tmp_path):
    dirs = {m: tmp_path / m / "post" / "scripts" for m in ("EN00", "EN01")}
    for d in dirs.values():
        d.mkdir(parents=True)
    bundles: List[Bundle] = []
    for member, d in dirs.items():
        c = _bundle_context(d)
        bundles = handle_bundles(c, f"{d}/ts_atm.bash", "ALL", existing_bundles=bundles)
    assert len(bundles) == 1
    bundle = bundles[0]
    assert bundle.script_dir == str(dirs["EN00"])
    assert bundle.job_ids_file == f"{dirs['EN00']}/jobids.txt"
    script = _render_bundle(bundle)
    # Tasks in the bundle's own directory keep the bare name used today;
    # another member's task is called by absolute path.
    assert "\n  ./ts_atm.bash\n" in script
    assert f"\n  {dirs['EN01']}/ts_atm.bash\n" in script
    assert f"\ntask={dirs['EN01']}/ts_atm.bash\n" in script


def test_bundle_per_init(tmp_path):
    bundles: List[Bundle] = []
    for init in ("1980050100", "1980110100"):
        for member in ("EN00", "EN01"):
            d = tmp_path / init / member / "post" / "scripts"
            d.mkdir(parents=True)
            c = _bundle_context(d, name=f"ts_{init}")
            bundles = handle_bundles(
                c, f"{d}/ts_atm.bash", "ALL", existing_bundles=bundles
            )
    assert [b.bundle_name for b in bundles] == ["ts_1980050100", "ts_1980110100"]
    assert all(len(b.tasks) == 2 for b in bundles)


def test_bundle_without_ensemble_is_unchanged(tmp_path):
    bundles: List[Bundle] = []
    for task in ("ts_a.bash", "climo_b.bash"):
        c = _bundle_context(tmp_path, name="bundle1")
        bundles = handle_bundles(
            c, f"{tmp_path}/{task}", "ALL", existing_bundles=bundles
        )
    script = _render_bundle(bundles[0])
    assert "task=ts_a.bash\n" in script
    assert "\n  ./ts_a.bash\n" in script
    assert "\n  ./climo_b.bash\n" in script
    assert str(tmp_path) + "/ts_a.bash" not in script


def test_predefined_bundle_is_created_once(tmp_path):
    config = ConfigObj(
        {"bundle": {"active": True, "ts_1980050100": {"walltime": "02:00:00"}}}
    )
    tasks = [dict(_bundle_context(tmp_path), subsection="ts_1980050100")]
    bundles: List[Bundle] = []
    for _ in range(2):
        with mock.patch("zppy.bundle.get_tasks", return_value=[dict(t) for t in tasks]):
            bundles = predefined_bundles(config, str(tmp_path), bundles)
    assert len(bundles) == 1
