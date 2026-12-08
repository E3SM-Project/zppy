import json
import os
from pathlib import Path
from typing import List

import pytest

from tests.cfg_suite import seed_baseline
from tests.cfg_suite.layout import baseline_link, resolve_baseline
from tests.cfg_suite.seed_baseline import SeedError
from tests.cfg_suite.seed_baseline import seed_baseline as seed


def _write(path: Path, text: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def source(tmp_path: Path) -> Path:
    """A frozen set of expected results in the previous framework's layout."""
    root = tmp_path / "frozen"
    _write(root / "expected_comprehensive_v3" / "e3sm_diags" / "plot.png")
    _write(root / "image_list_expected_comprehensive_v3.txt", "./e3sm_diags/plot.png\n")
    _write(root / "expected_comprehensive_v3" / "ilamb" / "env_description.txt", "env")
    _write(root / "expected_comprehensive_v2" / "e3sm_diags" / "plot.png")
    _write(root / "image_list_expected_comprehensive_v2.txt")
    _write(root / "expected_bash_files" / "a.bash")
    _write(root / "expected_bundles" / "b.bash")
    return root


def test_seeding_creates_a_run_the_suite_can_resolve_as_a_baseline(
    tmp_path: Path, source: Path
) -> None:
    shared = tmp_path / "shared"
    layout = seed(str(shared), str(source), "2026-11-17")

    assert layout.root == str(shared / "runs" / "legacy_20261117")
    resolved = resolve_baseline(str(shared))
    assert os.path.realpath(resolved.root) == os.path.realpath(layout.root)
    assert os.path.isfile(layout.image_list("weekly_comprehensive_v3"))
    assert os.path.isfile(
        os.path.join(
            layout.www_case_dir("weekly_comprehensive_v3", "v3.LR.historical_0051"),
            "e3sm_diags",
            "plot.png",
        )
    )
    assert os.path.isfile(layout.settings_baseline("expected_bash_files") + "/a.bash")
    assert Path(layout.env_descriptions, "ilamb.txt").read_text() == "env"


def test_manifest_records_only_the_cfgs_that_had_results(
    tmp_path: Path, source: Path
) -> None:
    layout = seed(str(tmp_path / "shared"), str(source), "2026-11-17")
    manifest = json.loads(Path(layout.manifest).read_text())

    assert manifest["tag"] == "legacy_20261117"
    assert manifest["created_at"] == "2026-11-17T00:00:00"
    assert manifest["cfgs"] == ["weekly_comprehensive_v2", "weekly_comprehensive_v3"]
    # Not checked per task: the older results did not record which tasks ran.
    assert manifest["tasks"] == []
    assert manifest["seeded_from"] == str(source)


def test_the_run_links_to_the_source_unless_asked_to_copy(
    tmp_path: Path, source: Path
) -> None:
    linked = seed(str(tmp_path / "linked"), str(source), "2026-11-17")
    copied = seed(str(tmp_path / "copied"), str(source), "2026-11-17", copy=True)

    assert os.path.islink(linked.image_list("weekly_comprehensive_v3"))
    assert not os.path.islink(copied.image_list("weekly_comprehensive_v3"))
    assert os.path.isfile(copied.image_list("weekly_comprehensive_v3"))


def test_an_existing_baseline_is_not_replaced_without_asking(
    tmp_path: Path, source: Path
) -> None:
    shared = tmp_path / "shared"
    seed(str(shared), str(source), "2026-11-17")

    with pytest.raises(SeedError, match="--replace-link"):
        seed(str(shared), str(source), "2026-11-24")
    assert not (shared / "runs" / "legacy_20261124").exists()

    seed(str(shared), str(source), "2026-11-24", replace_link=True)
    assert os.readlink(baseline_link(str(shared))).endswith("legacy_20261124")


def test_seeding_the_same_date_twice_is_refused(tmp_path: Path, source: Path) -> None:
    shared = tmp_path / "shared"
    seed(str(shared), str(source), "2026-11-17", channel="other")
    with pytest.raises(SeedError, match="already exists"):
        seed(str(shared), str(source), "2026-11-17", channel="main")


def test_a_source_without_image_baselines_leaves_nothing_behind(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    shared = tmp_path / "shared"

    with pytest.raises(SeedError, match="nothing to compare"):
        seed(str(shared), str(empty), "2026-11-17")
    assert not (shared / "runs" / "legacy_20261117").exists()
    assert not os.path.lexists(baseline_link(str(shared)))


@pytest.mark.parametrize("date", ["11/17/2026", "2026-13-01", "20261117", ""])
def test_the_date_must_be_iso(tmp_path: Path, source: Path, date: str) -> None:
    with pytest.raises(SeedError, match="YYYY-MM-DD"):
        seed(str(tmp_path / "shared"), str(source), date)


def test_a_missing_source_is_reported(tmp_path: Path) -> None:
    with pytest.raises(SeedError, match="No such source"):
        seed(str(tmp_path / "shared"), str(tmp_path / "nope"), "2026-11-17")


def test_the_command_line_seeds_the_machines_shared_root(
    tmp_path: Path, source: Path
) -> None:
    shared = tmp_path / "shared"
    argv: List[str] = [
        "--machine",
        "chrysalis",
        "--source",
        str(source),
        "--date",
        "2026-11-17",
        "--shared-root",
        str(shared),
    ]
    assert seed_baseline.main(argv) == 0
    assert os.path.islink(baseline_link(str(shared)))

    with pytest.raises(SystemExit):
        seed_baseline.main(argv)  # latest-main now exists
