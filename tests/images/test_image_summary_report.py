import runpy
import sys
from pathlib import Path
from typing import List

import pytest

from tests.integration.image_summary_report import (
    main,
    render_failing_image_summary,
    render_failing_image_summary_text,
)

# The header construct_markdown_summary_table writes today.
HEADER: str = (
    "| Test name | Total images | Correct images | Identical | Cosmetic only |"
    " Missing | Needs review (excluding missing) | Total needing attention |"
    " Severity |"
)
SEPARATOR: str = "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"


def _summary(tmp_path: Path, rows: List[str], header: str = HEADER) -> Path:
    separator = "| " + " | ".join(["---"] * (header.count("|") - 1)) + " |"
    summary: Path = tmp_path / "test_images_summary.md"
    summary.write_text(
        "\n".join(["# Summary of test results", "", header, separator, *rows]) + "\n"
    )
    return summary


def test_only_rows_needing_attention_are_kept_and_grouped_by_task(
    tmp_path: Path,
) -> None:
    summary = _summary(
        tmp_path,
        [
            "| comprehensive_v3_e3sm_diags | 10 | 9 | 9 | 0 | 1 ([list](x)) | 0 | 1 | 1 missing |",
            "| comprehensive_v2_e3sm_diags | 10 | 10 | 10 | 0 | 0 | 0 | 0 | none |",
            "| bundles_global_time_series | 5 | 4 | 4 | 0 | 0 | 1 ([list](y)) | 1 | 1 minor |",
            "| comprehensive_v3_livvkit | 7 | n/a | n/a | n/a | n/a | n/a | n/a | **NO BASELINE** |",
        ],
    )

    report: str = render_failing_image_summary(
        str(summary), ["e3sm_diags", "global_time_series", "livvkit"]
    )

    assert "comprehensive_v3_e3sm_diags" in report
    assert "bundles_global_time_series" in report
    # Clean checks, and checks with nothing to compare, are not failures.
    assert "comprehensive_v2_e3sm_diags" not in report
    assert "livvkit" not in report
    assert report.index("`e3sm_diags`") < report.index("`global_time_series`")
    assert report.count(HEADER) == 2
    assert report.count(SEPARATOR) == 2


def test_cosmetic_only_differences_are_not_failures(tmp_path: Path) -> None:
    # Total needing attention, not the cosmetic count, decides.
    summary = _summary(
        tmp_path,
        ["| comprehensive_v3_ilamb | 10 | 6 | 6 | 4 | 0 | 0 | 0 | 4 negligible |"],
    )
    assert (
        render_failing_image_summary(str(summary), ["ilamb"])
        == "No failing image-check tests.\n"
    )


def test_older_summaries_without_a_total_still_work(tmp_path: Path) -> None:
    header = (
        "| Test name | Total images | Correct images | Identical | Cosmetic only |"
        " Missing images | Needs review | Severity |"
    )
    summary = _summary(
        tmp_path,
        [
            "| comprehensive_v2_e3sm_diags | 10 | 9 | 9 | 0 | 1 | 0 | medium |",
            "| comprehensive_v2_global_time_series | 10 | 9 | 9 | 0 | 0 | 1 | low |",
            "| comprehensive_v2_ilamb | 10 | 10 | 10 | 0 | 0 | 0 | none |",
        ],
        header=header,
    )

    report = render_failing_image_summary(
        str(summary), ["e3sm_diags", "global_time_series", "ilamb"]
    )

    assert "comprehensive_v2_e3sm_diags" in report
    assert "comprehensive_v2_global_time_series" in report
    assert "comprehensive_v2_ilamb" not in report


def test_tasks_match_exact_tokens_not_substrings(tmp_path: Path) -> None:
    summary = _summary(
        tmp_path,
        [
            "| /plots/global_time_series/case_a | 1 | 0 | 0 | 0 | 1 | 0 | 1 | x |",
            "| /plots/notglobal_time_seriesx/case_b | 1 | 0 | 0 | 0 | 0 | 1 | 1 | x |",
        ],
    )

    report = render_failing_image_summary(str(summary), ["global_time_series"])

    assert "`global_time_series`" in report
    assert "`other`" in report
    assert report.index("`global_time_series`") < report.index("`other`")


def test_unrecognized_columns_are_reported(tmp_path: Path) -> None:
    summary = _summary(
        tmp_path,
        ["| case | 10 | 9 | medium |"],
        header="| Test name | Total images | Correct images | Severity |",
    )
    assert (
        render_failing_image_summary(str(summary), ["e3sm_diags"])
        == "Unable to identify failing image-check columns.\n"
    )
    assert render_failing_image_summary_text("", []) == (
        "Unable to identify failing image-check columns.\n"
    )


def test_main_and_module_entry_point_write_to_stdout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = "| comprehensive_v3_ilamb | 10 | 9 | 9 | 0 | 1 | 0 | 1 | 1 missing |"
    summary = _summary(tmp_path, [row])
    expected = f"`ilamb`\n\n{HEADER}\n{SEPARATOR}\n{row}\n"

    assert main([str(summary), "ilamb"]) == 0
    assert capsys.readouterr().out == expected

    monkeypatch.setattr(sys, "argv", ["python", str(summary), "ilamb"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("tests.integration.image_summary_report", run_name="__main__")
    assert excinfo.value.code == 0
    assert capsys.readouterr().out == expected


def test_reads_the_summary_the_image_checker_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Guards against the two drifting apart when a summary column changes.
    from tests.integration import image_checker
    from tests.integration.image_checker import Results
    from tests.integration.image_severity import MINOR, Comparison

    class Config:
        def get(self, section: str, key: str) -> str:
            return "/unrelated" if key == "base_path" else "https://example.invalid"

    class FakeMachineInfo:
        config = Config()

    monkeypatch.setattr(image_checker, "MachineInfo", FakeMachineInfo)
    changed = Results(
        str(tmp_path / "diff"),
        "e3sm_diags",
        2,
        [],
        ["a.png"],
        [Comparison("a.png", MINOR, 0.01, 0.0, (1, 1), (1, 1), "changed")],
    )
    clean = Results(str(tmp_path / "diff"), "ilamb", 2, [], [])
    summary = tmp_path / "test_images_summary.md"
    image_checker.construct_markdown_summary_table(
        {"comprehensive_v3_e3sm_diags": changed, "comprehensive_v3_ilamb": clean},
        str(summary),
    )

    report = render_failing_image_summary(str(summary), ["e3sm_diags", "ilamb"])

    assert "`e3sm_diags`" in report
    assert "comprehensive_v3_e3sm_diags" in report
    assert "comprehensive_v3_ilamb" not in report


def test_new_images_never_make_a_check_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.integration import image_checker
    from tests.integration.image_checker import Results

    class Config:
        def get(self, section: str, key: str) -> str:
            return "/unrelated" if key == "base_path" else "https://example.invalid"

    class FakeMachineInfo:
        config = Config()

    monkeypatch.setattr(image_checker, "MachineInfo", FakeMachineInfo)
    clean_with_new_images = Results(
        str(tmp_path / "diff"),
        "ilamb",
        2,
        [],
        [],
        file_list_new=["ilamb/a.png", "ilamb/b.png"],
    )
    summary = tmp_path / "test_images_summary.md"
    image_checker.construct_markdown_summary_table(
        {"comprehensive_v3_ilamb": clean_with_new_images}, str(summary)
    )

    assert "| New |" in summary.read_text()
    assert (
        render_failing_image_summary(str(summary), ["ilamb"])
        == "No failing image-check tests.\n"
    )
