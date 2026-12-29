"""Seed a cfg-suite baseline from an older set of expected results.

The cfg suite compares against ``baselines/latest-<channel>``, which points at a
run directory. Before any run has been promoted -- on a new machine, or when
moving over from the ``zppy_test_resources`` expected results the previous test
framework used -- there is nothing to point at, so every cfg/task is "not
compared" and the image check is skipped.

This builds a run directory from those older expected results, so the first
real run has something to compare against::

    python -m tests.cfg_suite.seed_baseline --machine chrysalis \\
        --source /lcrc/group/e3sm/public_html/zppy_test_resources_previous/expected_results_for_unified_1.14.0 \\
        --date 2026-11-17

or, for the frozen results of a given E3SM-Unified release, which live in the
same place on each machine::

    python -m tests.cfg_suite.seed_baseline --machine perlmutter \\
        --unified-version 1.14.0 --date 2026-12-09

Use a frozen copy of the expected results as ``--source``, not a directory that
is still being overwritten. By default the run links to ``--source``, so
deleting ``--source`` deletes the baseline; ``--copy`` makes it independent.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from tests.cfg_suite.layout import (
    DEFAULT_SHARED_ROOTS,
    SETTINGS_BASELINE_NAMES,
    RunLayout,
    baseline_link,
    baseline_overrides,
    baselines_root,
    run_layout,
    shared_root,
    write_baseline_overrides,
)
from tests.cfg_suite.params import MACHINE_PROFILES, TASK_NAMES
from tests.integration.weekly_cfgs import WEEKLY_CFGS, checker_name

logger = logging.getLogger(__name__)

DEFAULT_CHANNEL: str = "main"
# Where the previous framework kept each task's environment description.
ENV_DESCRIPTION_CFG: str = "weekly_comprehensive_v3"
ENV_DESCRIPTION_NAME: str = "env_description.txt"


# Beside the shared root's parent on each machine, e.g.
# /global/cfs/cdirs/e3sm/www/zppy_test_resources_previous/.
FROZEN_RESULTS_DIRNAME: str = "zppy_test_resources_previous"


class SeedError(RuntimeError):
    """Raised when a baseline cannot be seeded."""


def frozen_results_dir(cfg_suffix: str, unified_version: str) -> str:
    """Return where the previous framework froze a Unified release's results.

    ``cfg_suffix`` is the machine's (``chrysalis``, ``pm-cpu``). The results sit
    in ``zppy_test_resources_previous`` next to the machine's shared root, in a
    directory named for the release.
    """
    root: Optional[str] = DEFAULT_SHARED_ROOTS.get(cfg_suffix)
    if root is None:
        raise SeedError(
            f"No default location is known for machine {cfg_suffix!r}; "
            "pass --source."
        )
    return os.path.join(
        os.path.dirname(root),
        FROZEN_RESULTS_DIRNAME,
        f"expected_results_for_unified_{unified_version}",
    )


def seed_tag(date: str) -> str:
    """Return the run tag for expected results produced on ``date`` (YYYY-MM-DD)."""
    try:
        parsed: datetime = datetime.strptime(date, "%Y-%m-%d")
    except ValueError as error:
        raise SeedError(f"--date must be YYYY-MM-DD, not {date!r}") from error
    return f"legacy_{parsed:%Y%m%d}"


def _place(source: str, destination: str, copy: bool) -> None:
    """Link or copy ``source`` to ``destination``, creating parents."""
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if not copy:
        os.symlink(os.path.abspath(source), destination)
    elif os.path.isdir(source):
        shutil.copytree(source, destination, symlinks=True)
    else:
        shutil.copy2(source, destination)


def seed_baseline(
    root: str,
    source: str,
    date: str,
    channel: str = DEFAULT_CHANNEL,
    replace_link: bool = False,
    copy: bool = False,
) -> RunLayout:
    """Create a run directory from older expected results and point a channel at it.

    Parameters
    ----------
    root
        The shared cfg-suite root, holding ``runs/`` and ``baselines/``.
    source
        Directory holding ``expected_<name>/`` image directories,
        ``image_list_expected_<name>.txt`` files and the settings baselines.
    date
        When those expected results were produced, as YYYY-MM-DD.
    channel
        Which ``baselines/latest-<channel>`` link to point at the new run.
    replace_link
        Allow replacing a link that already exists. Without it an existing
        baseline is never touched.
    copy
        Copy the results instead of linking to them.

    Raises
    ------
    SeedError
        If ``source`` has no image baselines, the run already exists, or the
        channel already has a baseline and ``replace_link`` is false.
    """
    if not os.path.isdir(source):
        raise SeedError(f"No such source directory: {source}")
    tag: str = seed_tag(date)
    layout: RunLayout = run_layout(root, tag)
    link: str = baseline_link(root, channel)
    if os.path.lexists(link) and not replace_link:
        raise SeedError(
            f"{link} already points at {os.path.realpath(link)}; "
            "pass --replace-link to repoint it."
        )
    if os.path.exists(layout.root):
        raise SeedError(f"Run {tag!r} already exists at {layout.root}")

    cfgs: List[str] = []
    skipped: List[str] = []
    try:
        os.makedirs(layout.root)
        for weekly in WEEKLY_CFGS:
            name: str = checker_name(weekly.name)
            images: str = os.path.join(source, f"expected_{name}")
            image_list: str = os.path.join(source, f"image_list_expected_{name}.txt")
            if not (os.path.isdir(images) and os.path.isfile(image_list)):
                skipped.append(weekly.name)
                continue
            _place(images, layout.www_case_dir(weekly.name, weekly.case), copy)
            _place(image_list, layout.image_list(weekly.name), copy)
            cfgs.append(weekly.name)
            if os.path.getsize(image_list) == 0:
                # Seeded, but with no images to compare against: every image a
                # later run produces for this cfg will be reported as new.
                logger.warning(
                    "%s lists no images, so there is nothing to compare %s "
                    "against. Check that the cfg produced images when these "
                    "results were made.",
                    image_list,
                    weekly.name,
                )
        if not cfgs:
            raise SeedError(
                f"{source} has no expected_<name>/ directory with a matching "
                "image_list_expected_<name>.txt, so there is nothing to compare "
                "images against."
            )

        for baseline in SETTINGS_BASELINE_NAMES:
            candidate: str = os.path.join(source, baseline)
            if os.path.exists(candidate):
                _place(candidate, layout.settings_baseline(baseline), copy)
            else:
                logger.warning("No settings baseline %s in %s", baseline, source)

        for task in TASK_NAMES:
            description: str = os.path.join(
                source,
                f"expected_{checker_name(ENV_DESCRIPTION_CFG)}",
                task,
                ENV_DESCRIPTION_NAME,
            )
            if os.path.isfile(description):
                _place(
                    description,
                    os.path.join(layout.env_descriptions, f"{task}.txt"),
                    copy,
                )

        timestamp: str = f"{date}T00:00:00"
        manifest: Dict[str, Any] = {
            "tag": tag,
            "generated": timestamp,
            "created_at": timestamp,
            "cfgs": cfgs,
            # Empty means "do not check which tasks this baseline covers": it
            # came from older expected results, not from a run of this suite.
            "tasks": [],
            "repos": {},
            "seeded_from": os.path.abspath(source),
        }
        with open(layout.manifest, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2)
            stream.write("\n")
    except BaseException:
        shutil.rmtree(layout.root, ignore_errors=True)
        raise

    _point_link(root, channel, layout.root)
    if baseline_overrides(root, channel):
        # A whole-run promote clears per-task overrides, and so does this: left
        # in place, they would keep pointing selected tasks at runs the new
        # baseline was meant to replace.
        write_baseline_overrides(root, {}, channel)
        logger.info("Cleared the per-task overrides of channel %s", channel)
    for cfg in skipped:
        logger.warning(
            "No expected results for %s in %s; it will be reported as not compared",
            cfg,
            source,
        )
    logger.info("Seeded %s from %s; latest-%s -> %s", tag, source, channel, tag)
    return layout


def _point_link(root: str, channel: str, target: str) -> None:
    """Atomically point ``baselines/latest-<channel>`` at ``target``."""
    link: str = baseline_link(root, channel)
    os.makedirs(baselines_root(root), exist_ok=True)
    temporary: str = os.path.join(
        baselines_root(root), f".latest-{channel}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    )
    try:
        os.symlink(os.path.relpath(target, baselines_root(root)), temporary)
        os.replace(temporary, link)
    finally:
        if os.path.islink(temporary):
            os.unlink(temporary)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tests.cfg_suite.seed_baseline",
        description=__doc__.split("\n\n")[0],
    )
    parser.add_argument("--machine", required=True, choices=sorted(MACHINE_PROFILES))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--source",
        help="Directory of older expected results; prefer a frozen copy.",
    )
    source.add_argument(
        "--unified-version",
        help="Use the frozen results of this E3SM-Unified release on the "
        "machine, e.g. 1.14.0.",
    )
    parser.add_argument(
        "--date",
        required=True,
        help="When the expected results were produced, as YYYY-MM-DD.",
    )
    parser.add_argument(
        "--shared-root",
        default="",
        help="Shared cfg-suite root. Defaults to the machine's, as for a run.",
    )
    parser.add_argument("--channel", default=DEFAULT_CHANNEL)
    parser.add_argument(
        "--replace-link",
        action="store_true",
        help="Repoint latest-<channel> even though it already has a baseline.",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Copy the results instead of linking to --source.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        suffix: str = MACHINE_PROFILES[args.machine].cfg_suffix
        root: str = shared_root(suffix, args.shared_root)
        source_dir: str = (
            frozen_results_dir(suffix, args.unified_version)
            if args.unified_version
            else os.path.expanduser(args.source)
        )
        seed_baseline(
            root,
            source_dir,
            args.date,
            channel=args.channel,
            replace_link=args.replace_link,
            copy=args.copy,
        )
    except (SeedError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    sys.exit(main())
