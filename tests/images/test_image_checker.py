import io
from pathlib import Path
from typing import Any, List

from PIL import Image

from tests.cfg_suite import viewer
from tests.integration import image_checker
from tests.integration.image_checker import Results, _compare_actual_and_expected
from tests.integration.image_severity import MINOR, MISSING, Comparison


# Run this test with:
# cd zppy
# pytest tests/images/test_image_checker.py
def test_compare(tmp_path):
    missing_images: List[str] = []
    mismatched_images: List[str] = []

    directory: str = "tests/images/"
    # Copied from /lcrc/group/e3sm/public_html/diagnostic_output/ac.forsyth2/zppy_weekly_comprehensive_v3_www/test_zppy_20250401/v3.LR.historical_0051/image_check_failures_comprehensive_v3/e3sm_diags/atm_monthly_180x360_aave/model_vs_obs_1987-1988/lat_lon/CRU_IPCC/CRU-TREFHT-ANN-land_60S90N.png_*
    image_name: str = "CRU-TREFHT-ANN-land_60S90N"
    path_to_actual_png: str = f"{directory}CRU-TREFHT-ANN-land_60S90N_input_actual.png"
    path_to_expected_png: str = (
        f"{directory}CRU-TREFHT-ANN-land_60S90N_input_expected.png"
    )

    # The diff images are an artifact of the comparison, not what is under
    # test, so they go to a temporary directory. Deriving a real web portal
    # path would tie this test to an E3SM machine, where `mache` can discover
    # one, and leave the diffs behind on the shared filesystem.
    diff_dir: str = str(tmp_path / "test_image_checker_diffs")

    _compare_actual_and_expected(
        missing_images,
        mismatched_images,
        image_name,
        path_to_actual_png,
        path_to_expected_png,
        diff_dir,
    )
    assert missing_images == []
    assert mismatched_images == ["CRU-TREFHT-ANN-land_60S90N"]


def test_a_missing_image_keeps_the_baselines_picture_for_the_review_page(
    tmp_path: Path,
) -> None:
    # The page links <name>_expected.png, which only a comparison wrote.
    expected = tmp_path / "expected" / "task" / "plot.png"
    expected.parent.mkdir(parents=True)
    expected.write_bytes(_png())
    diff_dir = tmp_path / "diff"
    missing: List[str] = []

    image_checker._compare_actual_and_expected(
        missing,
        [],
        "task/plot.png",
        str(tmp_path / "actual" / "task" / "plot.png"),  # not produced
        str(expected),
        str(diff_dir),
    )

    assert missing == ["task/plot.png"]
    assert (diff_dir / "task" / "plot.png_expected.png").read_bytes() == _png()
    assert not (diff_dir / "task" / "plot.png_actual.png").exists()


def test_a_missing_image_with_no_baseline_file_writes_nothing(tmp_path: Path) -> None:
    image_checker._compare_actual_and_expected(
        [],
        [],
        "task/plot.png",
        str(tmp_path / "actual.png"),
        str(tmp_path / "expected.png"),
        str(tmp_path / "diff"),
    )
    assert not (tmp_path / "diff").exists()


def test_a_task_marked_not_compared_is_not_compared_but_is_reported(
    tmp_path: Path, monkeypatch: Any
) -> None:
    # It used to be skipped outright: no summary row, no list of its images, and
    # ZPPY_REQUIRE_BASELINES could not fail on it.
    def fail_comparison(*args: object, **kwargs: object) -> None:
        raise AssertionError("unexpected image comparison")

    monkeypatch.setattr(image_checker, "_check_mismatched_images", fail_comparison)
    case_dir = (
        tmp_path / "zppy_weekly_legacy_3.2.0_comprehensive_v3_www" / "run"
    ) / "v3.LR.historical_0051"
    _write_png_files(
        case_dir.parent,
        [
            "v3.LR.historical_0051/e3sm_diags/a.png",
            "v3.LR.historical_0051/e3sm_diags/b.png",
        ],
        side=".",
    )
    results: dict[str, Results] = {}

    image_checker.set_up_and_run_image_checker(
        "legacy_3.2.0_comprehensive_v3",
        "v3.LR.historical_0051",
        {
            "user_www": f"{tmp_path}/",
            "unique_id": "run",
            "baseline_by_cfg_task": {
                "weekly_legacy_3.2.0_comprehensive_v3:e3sm_diags": {
                    "state": "not-compared",
                    "reason": "new cfg",
                }
            },
        },
        "",
        ["e3sm_diags"],
        results,
    )

    result = results["legacy_3.2.0_comprehensive_v3_e3sm_diags"]
    assert result.baseline_missing
    assert result.file_list_new == [
        "e3sm_diags/a.png",
        "e3sm_diags/b.png",
    ]
    listing = (
        case_dir
        / "image_check_failures_legacy_3.2.0_comprehensive_v3"
        / "e3sm_diags"
        / "new_images.txt"
    )
    assert listing.read_text().splitlines() == result.file_list_new


def test_markdown_and_html_attention_counts_match(
    tmp_path: Path, monkeypatch: Any
) -> None:
    class Config:
        def get(self, section: str, key: str) -> str:
            return "/unrelated" if key == "base_path" else "https://example.invalid"

    class FakeMachineInfo:
        config = Config()

    monkeypatch.setattr(image_checker, "MachineInfo", FakeMachineInfo)
    comparisons = [
        Comparison("missing.png", MISSING, 1.0, 1.0, None, None, "missing"),
        Comparison("changed.png", MINOR, 0.01, 0.0, (1, 1), (1, 1), "changed"),
    ]
    result = Results(
        str(tmp_path / "diff"),
        "task",
        2,
        ["missing.png"],
        ["changed.png"],
        comparisons,
    )
    summary_path = tmp_path / "summary.md"

    image_checker.construct_markdown_summary_table({"cfg": result}, str(summary_path))
    markdown = summary_path.read_text()
    markdown_row = next(
        line for line in markdown.splitlines() if line.startswith("| cfg |")
    )
    markdown_cells = [cell.strip() for cell in markdown_row.strip("|").split("|")]
    html_page = viewer.render_summary(
        [
            viewer.SummaryRow(
                "package",
                "task",
                "cfg",
                {"MISSING": 1, "MINOR": 1},
            )
        ],
        "tag",
    )
    check_table = html_page[html_page.index("By check") :]

    expected_headers = (
        "Missing",
        "Needs review (excluding missing)",
        "Total needing attention",
    )
    assert all(
        header in markdown and header in html_page for header in expected_headers
    )
    assert markdown_cells[5:8] == ["1", "1", "2"]
    assert (
        "<td class='num'>1</td><td class='num'>1</td><td class='num'>2</td>"
        in check_table
    )


def _parameters(tmp_path: Path, image_list: Path) -> image_checker.Parameters:
    return image_checker.Parameters(
        {
            "actual_images_dir": str(tmp_path / "actual"),
            "expected_images_dir": str(tmp_path / "expected"),
            "diff_dir": str(tmp_path / "diff"),
            "expected_images_list": str(image_list),
        }
    )


def _write_actual_images(tmp_path: Path, task: str, count: int) -> None:
    task_dir = tmp_path / "actual" / task / "sub"
    task_dir.mkdir(parents=True)
    for index in range(count):
        (task_dir / f"plot_{index}.png").write_bytes(b"")


def test_a_missing_image_list_is_reported_as_no_baseline(tmp_path: Path) -> None:
    # A baseline that never produced this cfg's list must not crash the check.
    _write_actual_images(tmp_path, "livvkit", 3)
    parameters = _parameters(tmp_path, tmp_path / "image_list_missing.txt")

    result = image_checker.check_images(parameters, "livvkit")

    assert result.baseline_missing
    assert result.image_count_total == 3
    assert result.image_count_correct == 0
    # Nothing was compared, so there are no scores, reports or grids. What is
    # left is the list of images this run produced, all of which are new.
    task_diff = tmp_path / "diff" / "livvkit"
    assert sorted(path.name for path in task_diff.iterdir()) == ["new_images.txt"]
    assert result.image_count_new == 3
    assert (task_diff / "new_images.txt").read_text().splitlines() == [
        "livvkit/sub/plot_0.png",
        "livvkit/sub/plot_1.png",
        "livvkit/sub/plot_2.png",
    ]


def test_an_image_list_without_the_task_is_reported_as_no_baseline(
    tmp_path: Path,
) -> None:
    # Previously Results raised "No images found" here, which aborted the
    # whole image check.
    image_list = tmp_path / "image_list.txt"
    image_list.write_text("./e3sm_diags/a.png\n")
    parameters = _parameters(tmp_path, image_list)

    result = image_checker.check_images(parameters, "livvkit")

    assert result.baseline_missing
    assert result.image_count_total == 0


def test_results_still_reject_an_empty_comparison_with_a_baseline() -> None:
    try:
        Results("diff", "task", 0, [], [])
    except ValueError as error:
        assert "No images found" in str(error)
    else:
        raise AssertionError("an empty comparison should be an error")


def test_markdown_summary_marks_checks_without_a_baseline(
    tmp_path: Path, monkeypatch: Any
) -> None:
    class Config:
        def get(self, section: str, key: str) -> str:
            return "/unrelated" if key == "base_path" else "https://example.invalid"

    class FakeMachineInfo:
        config = Config()

    monkeypatch.setattr(image_checker, "MachineInfo", FakeMachineInfo)
    result = Results(
        str(tmp_path / "diff"), "livvkit", 7, [], [], baseline_missing=True
    )
    summary_path = tmp_path / "summary.md"

    image_checker.construct_markdown_summary_table(
        {"comprehensive_v3_livvkit": result}, str(summary_path)
    )

    lines = summary_path.read_text().splitlines()
    header = next(line for line in lines if line.startswith("| Test name"))
    row = next(line for line in lines if line.startswith("| comprehensive_v3_livvkit"))
    cells = [cell.strip() for cell in row.strip().strip("|").split("|")]
    assert len(cells) == len(header.strip().strip("|").split("|"))
    assert cells[1] == "7"
    assert cells[-1] == "**NO BASELINE**"


def test_evaluate_results_separates_failures_from_missing_baselines(
    tmp_path: Path,
) -> None:
    from tests.integration.test_images import evaluate_results

    results = {
        "passing": Results("d", "a", 2, [], []),
        "failing": Results("d", "b", 2, ["x.png"], []),
        "new": Results("d", "c", 0, [], [], baseline_missing=True),
    }

    assert evaluate_results(results) == (["failing"], ["new"])


def _fake_machine(monkeypatch: Any) -> None:
    """Stand in for mache, which can only identify E3SM machines."""

    class Config:
        def get(self, section: str, key: str) -> str:
            return "/unrelated" if key == "base_path" else "https://example.invalid"

    class FakeMachineInfo:
        config = Config()

    monkeypatch.setattr(image_checker, "MachineInfo", FakeMachineInfo)


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _write_png_files(root: Path, names: List[str], side: str = "actual") -> None:
    for name in names:
        path = root / side / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_png())


def _baseline_list(tmp_path: Path, names: List[str]) -> Path:
    image_list = tmp_path / "image_list.txt"
    image_list.write_text("".join(f"./{name}\n" for name in names))
    return image_list


def test_images_the_baseline_lacks_are_reported_as_new(tmp_path: Path) -> None:
    # Only the baseline's own entries used to be looked at, so a new diagnostic
    # in a task that already had a baseline was never mentioned anywhere.
    baseline = ["task/old.png"]
    _write_png_files(tmp_path, [*baseline, "task/sub/brand_new.png", "other/x.png"])
    _write_png_files(tmp_path, baseline, side="expected")
    parameters = _parameters(tmp_path, _baseline_list(tmp_path, baseline))

    result = image_checker._check_mismatched_images(parameters, "task")

    # Another task's images are not this task's.
    assert result.file_list_new == ["task/sub/brand_new.png"]
    assert result.image_count_new == 1
    # Informational: nothing about the comparison itself changes.
    assert result.image_count_total == 1
    assert not result.baseline_missing


def test_new_images_are_not_failures() -> None:
    from tests.integration.test_images import evaluate_results

    clean_with_new = Results("d", "a", 2, [], [], file_list_new=["a/new.png"])
    assert clean_with_new.image_count_correct == 2
    assert evaluate_results({"clean_with_new": clean_with_new}) == ([], [])


def test_a_moved_image_is_both_missing_and_new(tmp_path: Path) -> None:
    _write_png_files(tmp_path, ["task/new_name.png"])
    parameters = _parameters(tmp_path, _baseline_list(tmp_path, ["task/old_name.png"]))

    result = image_checker._check_mismatched_images(parameters, "task")

    assert result.file_list_missing == ["task/old_name.png"]
    assert result.file_list_new == ["task/new_name.png"]


def test_a_previous_checks_output_is_not_a_new_image(tmp_path: Path) -> None:
    _write_png_files(
        tmp_path, ["task/a.png", "task/image_check_failures_x/task/a_actual.png"]
    )
    _write_png_files(tmp_path, ["task/a.png"], side="expected")
    parameters = _parameters(tmp_path, _baseline_list(tmp_path, ["task/a.png"]))

    assert (
        image_checker._check_mismatched_images(parameters, "task").file_list_new == []
    )


def test_new_images_are_written_beside_the_missing_list(
    tmp_path: Path, monkeypatch: Any
) -> None:
    _fake_machine(monkeypatch)
    _write_png_files(tmp_path, ["task/old.png", "task/new_b.png", "task/new_a.png"])
    _write_png_files(tmp_path, ["task/old.png"], side="expected")
    parameters = _parameters(tmp_path, _baseline_list(tmp_path, ["task/old.png"]))

    image_checker.check_images(parameters, "task")

    listing = tmp_path / "diff" / "task" / "new_images.txt"
    assert listing.read_text().splitlines() == ["task/new_a.png", "task/new_b.png"]

    # A rerun that has nothing new must not leave the earlier list behind.
    (tmp_path / "actual" / "task" / "new_a.png").unlink()
    (tmp_path / "actual" / "task" / "new_b.png").unlink()
    image_checker.check_images(parameters, "task")
    assert not listing.exists()


def test_every_image_is_new_when_the_whole_task_has_no_baseline(
    tmp_path: Path,
) -> None:
    # "Whole task is new" reads the same as "some images are new".
    _write_png_files(tmp_path, ["livvkit/a.png", "livvkit/b.png"])
    parameters = _parameters(tmp_path, _baseline_list(tmp_path, ["e3sm_diags/x.png"]))

    result = image_checker.check_images(parameters, "livvkit")

    assert result.baseline_missing
    assert result.file_list_new == ["livvkit/a.png", "livvkit/b.png"]
    assert result.image_count_total == result.image_count_new == 2


def test_markdown_summary_has_a_new_column(tmp_path: Path, monkeypatch: Any) -> None:
    _fake_machine(monkeypatch)
    results = {
        "cfg_task": Results("d", "task", 2, [], [], file_list_new=["task/n1.png"]),
        "cfg_none": Results("d", "none", 3, [], [], baseline_missing=True),
    }
    summary_path = tmp_path / "summary.md"

    image_checker.construct_markdown_summary_table(results, str(summary_path))

    lines = summary_path.read_text().splitlines()
    header = next(line for line in lines if line.startswith("| Test name"))
    columns = [cell.strip() for cell in header.strip("|").split("|")]
    new_index = columns.index("New")
    # New sits after the attention columns, and is not one of them.
    assert new_index == columns.index("Total needing attention") + 1
    for name, new in (("cfg_task", "1"), ("cfg_none", "0")):
        row = next(line for line in lines if line.startswith(f"| {name} "))
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        assert len(cells) == len(columns)
        assert cells[new_index] == new
