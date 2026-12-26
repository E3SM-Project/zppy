"""Tests for posting runs to GitHub Discussions. None of them contacts GitHub."""

import json
import subprocess
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.cfg_suite import discussion, schedule
from tests.cfg_suite.layout import RunLayout

TAG = "20270122_180000_weekly"


def _report(**changes: Any) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "status": "images_failed",
        "unit_tests": [{"passed": True}],
        "status_sweep": {"ran": True, "passed": True},
        "pytest_results": [{"path": "tests/integration/test_a.py", "passed": True}],
        "image_check": {
            "state": "FAILED",
            "severity_counts": {"IDENTICAL": 1000, "MINOR": 149, "MISSING": 1},
            "reviewable_count": 150,
        },
        "repos": {"zppy": {"sha": "ef13286a0d3bb8f9"}, "e3sm_diags": {}},
        "unified": {"version": "1.14.0"},
        "baseline": {"tag": "legacy"},
    }
    report.update(changes)
    return report


def _write(tmp_path: Path, report: Dict[str, Any]) -> RunLayout:
    root = tmp_path / TAG
    root.mkdir(exist_ok=True)
    (root / "cfg-suite-report.json").write_text(json.dumps(report))
    return RunLayout(str(root))


def test_a_post_summarizes_the_run(tmp_path: Path) -> None:
    summary = tmp_path / "summary.md"
    summary.write_text(
        "| Test name | Total images | Total needing attention |\n| --- | --- | --- |\n"
        "| v3_e3sm_diags | 9 | 0 |\n| v3_mpas_analysis | 9 | 150 |\n| b | 3 | n/a |\n"
    )
    report = _report()
    report["image_check"]["summary_path"] = str(summary)
    post = discussion.compose(_write(tmp_path, report), TAG, "validation_failed")
    assert post.title == (
        "zppy main-branch complete run, 2027-01-22: image differences"
    )
    assert "@" not in post.body
    assert "**150 of 1,150 need review** (149 minor, 1 missing)" in post.body
    assert "in `v3_mpas_analysis` |" in post.body
    assert "v3_e3sm_diags" not in post.body
    assert "zppy/commit/ef13286a0d3bb8f9" in post.body
    assert "1.14.0" in post.body
    assert f"promote --machine perlmutter run {TAG} --allow-failed" in post.body


def test_failures_are_named(tmp_path: Path) -> None:
    report = _report(
        status="jobs_failed",
        status_sweep={
            "ran": True,
            "passed": False,
            "failure_count": 2,
            "tasks_without_jobs": {"weekly_bundles": ["ilamb"]},
        },
        cancelled_jobs=[{"job_ids": ["1", "2", "3"]}],
        pytest_results=[{"path": "tests/integration/test_b.py", "passed": False}],
    )
    post = discussion.compose(_write(tmp_path, report), TAG, "validation_failed")
    assert post.title.endswith("jobs failed and image differences")
    assert "2 did not succeed; no jobs for ilamb in weekly_bundles; 3 cancel" in (
        post.body
    )
    assert "**`test_b.py` failed** (0 passed)" in post.body
    assert "promote" not in post.body


def test_a_run_without_a_report_still_gets_a_post(tmp_path: Path) -> None:
    post = discussion.compose(RunLayout(str(tmp_path / TAG)), TAG, "setup_failed")
    assert post.title.endswith("setup failed")
    assert "| Images | not run |" in post.body


def test_an_unfinished_run_says_so(tmp_path: Path) -> None:
    layout = _write(tmp_path, _report(status="incomplete", error="Too slow\nmore"))
    post = discussion.compose(layout, TAG, "timed_out")
    assert post.title.endswith("did not finish")
    assert "> Too slow\n" in post.body


class _GitHub:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.posts: List[Dict[str, str]] = []
        self.down = False
        monkeypatch.setattr(discussion.subprocess, "run", self._run)

    def _run(self, args: List[str], input: str, **kwargs: Any) -> Any:
        if self.down:
            return subprocess.CompletedProcess(args, 1, "", "no network")
        variables = json.loads(input)["variables"]
        if "input" in variables:
            url = f"https://github.test/{len(self.posts) + 1}"
            self.posts.append({"url": url, **variables["input"]})
            data: Dict[str, Any] = {"createDiscussion": {"discussion": {"url": url}}}
        else:
            data = {"node": {"discussions": {"nodes": self.posts}}}
        return subprocess.CompletedProcess(args, 0, json.dumps({"data": data}), "")


def test_a_run_is_posted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _GitHub(monkeypatch)
    post = discussion.Post("title", "<!-- run 1 --> text", "<!-- run 1 -->")
    first = discussion.publish(post, "repo", "category")
    assert discussion.publish(post, "repo", "category") == first
    assert len(github.posts) == 1
    assert github.posts[0]["categoryId"] == "category"


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> schedule.Settings:
    config = tmp_path / "suite.cfg"
    config.write_text(
        f"[cfg_suite]\nmachine = perlmutter\nshared_root = {tmp_path / 'shared'}\n"
    )
    (tmp_path / "state").mkdir()
    monkeypatch.setattr(schedule, "_remove_old_environments", lambda *a: None)
    return schedule.Settings(
        repo_root=str(tmp_path),
        suite_config=str(config),
        conda_profile="x",
        controller_env="x",
        account="x",
        state_dir=str(tmp_path / "state"),
        log_dir=str(tmp_path),
        post_reports=True,
        discussion_category="category",
        discussion_repository="repo",
    )


def _finish(settings: schedule.Settings, result: str, **options: bool) -> dict:
    state: Dict[str, Any] = {"current": {"tag": TAG}}
    now = datetime(2027, 1, 24, tzinfo=schedule.PACIFIC)
    schedule._finish(settings, state, result, now, **options)
    return state


def test_only_runs_that_need_attention_are_posted(
    settings: schedule.Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = _GitHub(monkeypatch)
    schedule._post_reports(settings, _finish(settings, "passed"))
    schedule._post_reports(settings, _finish(settings, "setup_failed", post=False))
    off = replace(settings, post_reports=False)
    schedule._post_reports(off, _finish(off, "timed_out"))
    assert github.posts == []

    schedule._post_reports(settings, _finish(settings, "validation_failed"))
    assert len(github.posts) == 1


def test_a_failed_post_is_retried_at_the_next_visit(
    settings: schedule.Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = _GitHub(monkeypatch)
    github.down = True
    state = _finish(settings, "timed_out")
    schedule._post_reports(settings, state)
    assert state["history"][0]["post"] == "pending"
    github.down = False
    schedule._post_reports(settings, state)
    schedule._post_reports(settings, state)
    assert state["history"][0]["post"] == "https://github.test/1"
    assert len(github.posts) == 1
    assert "github.test/1" in Path(settings.state_path).read_text()


def test_previewing_never_contacts_github(
    settings: schedule.Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = _GitHub(monkeypatch)
    _finish(settings, "timed_out")
    assert "Title: zppy main-branch" in schedule.preview(settings, "")
    assert "was found" in schedule.preview(settings, "missing")
    assert github.posts == []


def test_posting_needs_a_category() -> None:
    names = (
        "REPO_ROOT CFG_SUITE_CONFIG CONDA_PROFILE CONTROLLER_ENV CHARGE_ACCOUNT "
        "STATE_DIR LOG_DIR"
    )
    environ = {name: "x" for name in names.split()} | {"POST_REPORTS": "true"}
    with pytest.raises(ValueError, match="DISCUSSION_CATEGORY_ID"):
        schedule.Settings.from_environment(environ)
