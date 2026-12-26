"""Post a finished run that needs attention to GitHub Discussions.

The full report can exceed what GitHub accepts in one post, so this posts a
summary that links to it. It goes through the ``gh`` command, so no token is read
or stored here.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any, Dict, List

from tests.cfg_suite import report as report_module
from tests.cfg_suite.layout import RunLayout, read_json_object

WEB_ROOT: str = "/global/cfs/cdirs/e3sm/www/"
WEB_URL: str = "https://portal.nersc.gov/cfs/e3sm/"

GITHUB_URLS: Dict[str, str] = {
    "e3sm_to_cmip": "https://github.com/E3SM-Project/e3sm_to_cmip",
    "e3sm_diags": "https://github.com/E3SM-Project/e3sm_diags",
    "mpas_analysis": "https://github.com/MPAS-Dev/MPAS-Analysis",
    "zppy_interfaces": "https://github.com/E3SM-Project/zppy-interfaces",
    "zppy": "https://github.com/E3SM-Project/zppy",
}

_HEADLINES: Dict[str, str] = {
    "jobs_failed": "jobs failed",
    "tests_failed": "tests failed",
    "images_failed": "image differences",
    "setup_failed": "setup failed",
}

# How many of the newest posts to search for one about the same run.
_RECENT_POSTS: int = 50


class PostError(RuntimeError):
    """The run could not be posted; it can be tried again."""


@dataclass(frozen=True)
class Post:
    title: str
    body: str
    # Hidden in the body, so a run already posted can be recognized.
    marker: str


def needs_attention(result: str) -> bool:
    """Whether a run's result is worth a post. A clean run gets none."""
    return result != "passed"


def compose(layout: RunLayout, tag: str, result: str) -> Post:
    """Write the post for one run from whatever its report holds."""
    path: str = os.path.join(layout.root, report_module.JSON_FILENAME)
    report: Dict[str, Any] = read_json_object(path) if os.path.isfile(path) else {}
    status: str = result if result == "setup_failed" else str(report.get("status"))
    headline: str = _HEADLINES.get(status, "did not finish")
    images: Dict[str, Any] = report.get("image_check") or {}
    if status in ("jobs_failed", "tests_failed") and images.get("reviewable_count"):
        headline += " and image differences"
    date: str = f"{tag[:4]}-{tag[4:6]}-{tag[6:8]}"
    marker: str = f"<!-- zppy-cfg-suite-run: {tag} -->"

    lines: List[str] = [marker]
    lines.append(
        "Weekly complete run of the latest main branches on Perlmutter "
        "(not E3SM-Unified release testing)."
    )
    lines.append("")
    # A failed validation's error only points to the results listed below.
    if report.get("error") and report.get("stage") != "validation_failed":
        lines.extend([f"> {str(report['error']).splitlines()[0][:300]}", ""])
    lines.extend(["| Check | Result |", "| --- | --- |"])
    lines.extend(f"| {name} | {value} |" for name, value in _results(report))
    lines.extend(["", *_versions(report), *_links(layout)])
    # A run with failed jobs is incomplete, so it should not become a baseline.
    if status in ("tests_failed", "images_failed") and images.get("reviewable_count"):
        lines.extend(
            [
                "",
                "If these differences are expected, make this run the new baseline:",
                "",
                "```bash",
                "python -m tests.cfg_suite.promote "
                f"--machine {report.get('machine') or 'perlmutter'} "
                f"run {tag} --allow-failed",
                "```",
            ]
        )
    return Post(
        title=f"zppy main-branch complete run, {date}: {headline}",
        body="\n".join(lines).rstrip() + "\n",
        marker=marker,
    )


def _results(report: Dict[str, Any]) -> List[tuple[str, str]]:
    unit_tests: List[Dict[str, Any]] = report.get("unit_tests") or []
    if not unit_tests:
        unit_result = "not run"
    elif all(test.get("passed") for test in unit_tests):
        unit_result = "passed"
    else:
        unit_result = "**failed**"

    sweep: Dict[str, Any] = report.get("status_sweep") or {}
    if not sweep.get("ran"):
        job_result = "not checked"
    elif sweep.get("passed") and not report.get("cancelled_jobs"):
        job_result = "all succeeded"
    else:
        problems: List[str] = []
        if sweep.get("failure_count"):
            problems.append(f"{sweep['failure_count']} did not succeed")
        for cfg, tasks in (sweep.get("tasks_without_jobs") or {}).items():
            problems.append(f"no jobs for {', '.join(tasks)} in {cfg}")
        if sweep.get("missing_dirs"):
            problems.append(f"no output from {', '.join(sweep['missing_dirs'])}")
        cancelled = report.get("cancelled_jobs") or []
        if cancelled:
            count = sum(len(entry.get("job_ids") or []) for entry in cancelled)
            problems.append(f"{count} cancelled after an earlier job failed")
        job_result = f"**{'; '.join(problems) or 'failed'}**"

    tests: List[Dict[str, Any]] = report.get("pytest_results") or []
    failed = [
        os.path.basename(str(test.get("path"))) for test in tests if not test["passed"]
    ]
    if failed:
        names = ", ".join(f"`{name}`" for name in failed)
        test_result = f"**{names} failed** ({len(tests) - len(failed)} passed)"
    else:
        test_result = f"{len(tests)} passed" if tests else "not run"

    return [
        ("Unit tests", unit_result),
        ("Jobs", job_result),
        ("Integration tests", test_result),
        ("Images", _image_result(report.get("image_check") or {})),
    ]


def _image_result(image_check: Dict[str, Any]) -> str:
    counts: Dict[str, int] = image_check.get("severity_counts") or {}
    total: int = sum(counts.values())
    if not total:
        state: str = str(image_check.get("state") or "NOT_RUN")
        return "not run" if state == "NOT_RUN" else f"not compared ({state})"
    review: int = int(image_check.get("reviewable_count") or 0)
    if not review:
        return f"{total:,} compared, none need review"
    details: List[str] = [
        f"{count:,} {name.lower()}"
        for name, count in counts.items()
        if count and name not in ("IDENTICAL", "NEGLIGIBLE")
    ]
    where: List[str] = _tasks_needing_review(str(image_check.get("summary_path") or ""))
    text = f"**{review:,} of {total:,} need review** ({', '.join(details)})"
    return text + (f" in {', '.join(where)}" if where else "")


def _tasks_needing_review(summary_path: str) -> List[str]:
    """Name the checks in the image summary table that need attention."""
    if not os.path.isfile(summary_path):
        return []
    with open(summary_path, encoding="utf-8") as stream:
        rows = [
            [cell.strip() for cell in line.strip().strip("|").split("|")]
            for line in stream
            if line.startswith("|")
        ]
    heading: str = "Total needing attention"
    if not rows or heading not in rows[0]:
        return []
    column: int = rows[0].index(heading)
    return [
        f"`{row[0]}`"
        for row in rows[1:]
        if len(row) > column and row[column].isdigit() and int(row[column])
    ]


def _versions(report: Dict[str, Any]) -> List[str]:
    lines: List[str] = []
    commits: List[str] = []
    for name, entry in sorted((report.get("repos") or {}).items()):
        sha: str = str(entry.get("sha") or "")
        if sha:
            url = f"{GITHUB_URLS[name]}/commit/{sha}" if name in GITHUB_URLS else ""
            commits.append(f"{name} [`{sha[:8]}`]({url})" if url else f"{name} {sha}")
    if commits:
        lines.append(f"* Tested: {', '.join(commits)}")
    version = (report.get("unified") or {}).get("version")
    if version:
        lines.append(f"* E3SM-Unified: {version} (climo, ts, ilamb and livvkit)")
    baseline = (report.get("baseline") or {}).get("tag")
    if baseline:
        lines.append(f"* Compared with: `{baseline}`")
    return lines


def _links(layout: RunLayout) -> List[str]:
    links: List[str] = []
    for label, name in (
        ("Image review page", "index.html"),
        ("Full report", report_module.MARKDOWN_FILENAME),
    ):
        path: str = os.path.join(layout.root, name)
        if os.path.isfile(path) and path.startswith(WEB_ROOT):
            links.append(f"[{label}]({WEB_URL}{path[len(WEB_ROOT):]})")
    lines = [f"* {' | '.join(links)}"] if links else []
    return [*lines, f"* On Perlmutter: `{layout.root}`"]


def publish(post: Post, repository_id: str, category_id: str, gh: str = "gh") -> str:
    """Post a run unless it is already posted, and return the post's address.

    Raises
    ------
    PostError
        If GitHub cannot be reached or refuses the request.
    """
    recent = _graphql(
        gh,
        "query($repository: ID!, $category: ID!, $count: Int!) {"
        " node(id: $repository) { ... on Repository {"
        " discussions(first: $count, categoryId: $category,"
        " orderBy: {field: CREATED_AT, direction: DESC})"
        " { nodes { url body } } } } }",
        {
            "repository": repository_id,
            "category": category_id,
            "count": _RECENT_POSTS,
        },
    )
    try:
        for existing in recent["node"]["discussions"]["nodes"]:
            if post.marker in existing["body"]:
                return str(existing["url"])
        created = _graphql(
            gh,
            "mutation($input: CreateDiscussionInput!) {"
            " createDiscussion(input: $input) { discussion { url } } }",
            {
                "input": {
                    "repositoryId": repository_id,
                    "categoryId": category_id,
                    "title": post.title,
                    "body": post.body,
                }
            },
        )
        return str(created["createDiscussion"]["discussion"]["url"])
    except (KeyError, TypeError) as error:
        raise PostError(f"Unexpected answer from GitHub: {error!r}") from error


def _graphql(gh: str, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
    try:
        result = subprocess.run(
            [gh, "api", "graphql", "--input", "-"],
            input=json.dumps({"query": query, "variables": variables}),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise PostError(f"Could not run {gh}: {error}") from error
    if result.returncode != 0:
        raise PostError(f"GitHub refused the request: {result.stderr.strip()}")
    try:
        return json.loads(result.stdout)["data"]
    except (ValueError, KeyError, TypeError) as error:
        raise PostError(f"Unexpected answer from GitHub: {error!r}") from error
