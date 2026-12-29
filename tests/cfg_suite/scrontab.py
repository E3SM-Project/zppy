"""Install and remove the cfg suite's entry in the operator's NERSC scrontab."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess

HERE: str = os.path.dirname(os.path.abspath(__file__))
CONTROLLER_NAME: str = "perlmutter-controller.sh"
LOG_NAME: str = "schedule.log"
BEGIN: str = "# BEGIN ZPPY_CFG_SUITE"
END: str = "# END ZPPY_CFG_SUITE"


def render(config_path: str, account: str, log_dir: str) -> str:
    """Fill in the scrontab template.

    Raises
    ------
    ValueError
        If the log directory cannot be written in a ``#SCRON`` directive, which
        SLURM parses without a shell's quoting.
    """
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", log_dir):
        raise ValueError(f"LOG_DIR must be a plain absolute path: {log_dir!r}")
    template: str = os.path.join(HERE, "perlmutter.scrontab.template")
    with open(template, encoding="utf-8") as stream:
        text: str = stream.read()
    controller: str = os.path.join(os.path.dirname(config_path), CONTROLLER_NAME)
    for name, value in (
        ("ACCOUNT", account),
        ("LOG_FILE", os.path.join(log_dir, LOG_NAME)),
        ("CONTROLLER", shlex.quote(controller)),
        ("CONFIG_FILE", shlex.quote(config_path)),
    ):
        text = text.replace("{{" + name + "}}", value)
    return text


def replace_block(existing: str, block: str) -> str:
    """Replace this schedule's block, leaving every other entry as it was.

    An empty ``block`` removes it.

    Raises
    ------
    ValueError
        If the markers in the existing table do not form one block.
    """
    begins, ends = existing.count(BEGIN), existing.count(END)
    if (
        begins != ends
        or begins > 1
        or (begins and existing.index(END) < existing.index(BEGIN))
    ):
        raise ValueError("The scrontab's ZPPY_CFG_SUITE markers are damaged; fix them")
    if begins:
        before, rest = existing.split(BEGIN)
        after: str = rest.split(END)[1]
        existing = before.rstrip("\n") + "\n" + after.lstrip("\n")
    parts = [existing.strip("\n")]
    if block:
        parts.append(f"{BEGIN}\n{block.strip()}\n{END}")
    return "\n\n".join(part for part in parts if part) + "\n"


def install(config_path: str, account: str, log_dir: str) -> None:
    """Install the hourly entry, and the controller next to its settings.

    The controller is copied because the clones are in scratch, which is purged;
    the copy can restore them.
    """
    table: str = replace_block(_read(), render(config_path, account, log_dir))
    destination: str = os.path.join(os.path.dirname(config_path), CONTROLLER_NAME)
    source: str = os.path.join(HERE, CONTROLLER_NAME)
    if os.path.realpath(source) != os.path.realpath(destination):
        shutil.copy(source, destination)
    os.chmod(destination, 0o755)
    _write(table)


def remove() -> None:
    """Remove only this schedule's block."""
    existing: str = _read()
    if BEGIN in existing or END in existing:
        _write(replace_block(existing, ""))


def is_installed() -> bool:
    return BEGIN in _read()


def _write(table: str) -> None:
    subprocess.run(["scrontab"], input=table, text=True, check=True)


def _read() -> str:
    """Return the installed table, empty if there is none.

    Raises
    ------
    RuntimeError
        If it cannot be read. Treating that as empty would erase it on install.
    """
    result = subprocess.run(["scrontab", "-l"], capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout
    # NERSC's scrontab prints this message to stdout.
    message: str = (result.stdout + result.stderr).strip()
    if "no crontab" in message.lower():
        return ""
    raise RuntimeError(f"Could not read the scrontab: {message}")
