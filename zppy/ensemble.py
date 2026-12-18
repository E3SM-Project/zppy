"""Expand one cfg into one run per ensemble init date and member.

`[default] ensemble_inits` and `[default] ensemble_members` list the init
dates and members (bash-style brace patterns are expanded). Every init is
paired with every member, and each pair becomes its own run: the placeholders
below are replaced in every string value of the cfg.

    {init}         init tag, YYYYMMDDHH (e.g. 1980050100)
    {init_year}    year of the init tag; accepts an offset, e.g. {init_year+1}
    {init_month}   two-digit month of the init tag (e.g. 05)
    {member}       member name (e.g. EN00)
"""

import copy
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from configobj import ConfigObj

from zppy.logger import _setup_custom_logger

logger = _setup_custom_logger(__name__)

ENSEMBLE_KEYS = ("ensemble_inits", "ensemble_members")

_PLACEHOLDER = re.compile(r"\{(init_year|init_month|init|member)(?:([+-])(\d+))?\}")
_RANGE = re.compile(r"^(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?$")


# Brace expansion ##############################################################


def brace_expand(pattern: str) -> List[str]:
    """Expand bash-style braces: `{a,b}`, `{1..5}`, `{00..10}`, `{1980..2015..5}`.

    Follows bash rules: groups multiply out left to right, groups may nest,
    and a numeric range is zero-padded to a common width when either end has
    a leading zero. Text without a valid group is returned unchanged.
    """
    start = _find_group(pattern)
    if start is None:
        return [pattern]
    open_idx, close_idx = start
    prefix = pattern[:open_idx]
    body = pattern[open_idx + 1 : close_idx]
    suffix = pattern[close_idx + 1 :]
    items = _expand_group_body(body)
    if items is None:
        # Not a valid group (e.g. `{x}`): keep the braces literally and
        # continue expanding the rest of the pattern.
        return [prefix + "{" + body + "}" + rest for rest in brace_expand(suffix)]
    results: List[str] = []
    for item in items:
        for expanded_item in brace_expand(item):
            for rest in brace_expand(suffix):
                results.append(prefix + expanded_item + rest)
    return results


def _find_group(pattern: str):
    """Return (open, close) indices of the first top-level brace group."""
    depth = 0
    open_idx = None
    for i, char in enumerate(pattern):
        if char == "{":
            if depth == 0:
                open_idx = i
            depth += 1
        elif char == "}" and depth > 0:
            depth -= 1
            if depth == 0:
                return open_idx, i
    return None


def _split_top_level_commas(body: str) -> List[str]:
    parts: List[str] = []
    depth = 0
    current = ""
    for char in body:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return parts


def _expand_group_body(body: str):
    match = _RANGE.match(body)
    if match:
        first_str, last_str, step_str = match.groups()
        first, last = int(first_str), int(last_str)
        step = abs(int(step_str)) if step_str else 1
        if step == 0:
            step = 1
        pad = _has_leading_zero(first_str) or _has_leading_zero(last_str)
        width = max(len(first_str), len(last_str)) if pad else 0
        direction = 1 if last >= first else -1
        values = range(first, last + direction, step * direction)
        return [f"{v:0{width}d}" if pad else str(v) for v in values]
    parts = _split_top_level_commas(body)
    if len(parts) > 1:
        return parts
    return None


def _has_leading_zero(number: str) -> bool:
    digits = number.lstrip("-")
    return len(digits) > 1 and digits.startswith("0")


def expand_list(values: Any) -> List[str]:
    """Brace-expand every entry of a cfg list value, keeping order."""
    if isinstance(values, str):
        values = [values]
    expanded: List[str] = []
    for value in values:
        value = value.strip()
        if value:
            expanded.extend(brace_expand(value))
    return expanded


# Expansion of the cfg #########################################################


def parse_init(init: str) -> datetime:
    """Validate a YYYYMMDDHH init tag and return it as a datetime."""
    if not re.fullmatch(r"\d{10}", init):
        raise ValueError(
            f"Ensemble init '{init}' must be a YYYYMMDDHH tag, e.g. 1980050100"
        )
    try:
        return datetime.strptime(init, "%Y%m%d%H")
    except ValueError as exc:
        raise ValueError(f"Ensemble init '{init}' is not a valid date") from exc


def substitute(value: str, values: Dict[str, str]) -> str:
    """Replace ensemble placeholders in one string."""

    def replace(match: "re.Match[str]") -> str:
        name, sign, offset = match.groups()
        if name not in values:
            raise ValueError(
                f"Placeholder {match.group(0)} needs "
                f"{'ensemble_members' if name == 'member' else 'ensemble_inits'}"
                " to be set in [default]"
            )
        if sign is None:
            return values[name]
        if name != "init_year":
            raise ValueError(
                f"Only {{init_year}} accepts an offset; got {match.group(0)}"
            )
        year = int(values[name])
        return str(year + int(offset) if sign == "+" else year - int(offset))

    return _PLACEHOLDER.sub(replace, value)


def _substitute_section(section: Any, values: Dict[str, str]) -> None:
    for key in list(section.keys()):
        item = section[key]
        if isinstance(item, str):
            section[key] = substitute(item, values)
        elif isinstance(item, list):
            section[key] = [
                substitute(v, values) if isinstance(v, str) else v for v in item
            ]
        elif isinstance(item, dict):
            _substitute_section(item, values)


def _check_keys_only_in_default(config: ConfigObj) -> None:
    def walk(section: Any, path: str) -> None:
        for key, item in section.items():
            if isinstance(item, dict):
                walk(item, f"{path}[{key}]")
            elif key in ENSEMBLE_KEYS and path != "[default]":
                raise ValueError(f"{key} may only be set in [default], not {path}")

    walk(config, "")


def _check_placeholders(config: ConfigObj, inits: List[str], members: List[str]):
    required = []
    if inits:
        required.append("{init}")
    if members:
        required.append("{member}")
    for key in ("case", "input", "output"):
        value = str(config["default"].get(key, ""))
        missing = [p for p in required if p not in value]
        if missing:
            raise ValueError(
                f"[default] {key} must contain {' and '.join(missing)} so each "
                "ensemble run gets its own case and paths"
            )


def _check_member_widths(members: List[str]) -> None:
    widths = {len(m) for m in members}
    if len(widths) > 1:
        logger.warning(
            "ensemble_members have different lengths (e.g. EN99 and EN100), so "
            "they will not sort consistently. Use one width, e.g. EN{000..149}."
        )


def get_ensemble(config: ConfigObj) -> Tuple[List[str], List[str]]:
    """Return the expanded (inits, members) of the cfg; empty when unset."""
    default = config["default"]
    inits = expand_list(default.get("ensemble_inits", []))
    members = expand_list(default.get("ensemble_members", []))
    for name, values in (("ensemble_inits", inits), ("ensemble_members", members)):
        duplicates = sorted({v for v in values if values.count(v) > 1})
        if duplicates:
            raise ValueError(f"{name} has duplicate entries: {duplicates}")
    for init in inits:
        parse_init(init)
    return inits, members


def expand_ensemble(config: ConfigObj) -> List[Tuple[Dict[str, str], ConfigObj]]:
    """Return one (labels, cfg) pair per ensemble run.

    Without ensemble keys, the cfg is returned unchanged as the single run.
    """
    _check_keys_only_in_default(config)
    inits, members = get_ensemble(config)
    if not inits and not members:
        return [({}, config)]
    _check_placeholders(config, inits, members)
    _check_member_widths(members)

    runs: List[Tuple[Dict[str, str], ConfigObj]] = []
    init_list: List[Optional[str]] = list(inits) or [None]
    member_list: List[Optional[str]] = list(members) or [None]
    for init in init_list:
        for member in member_list:
            values: Dict[str, str] = {}
            if init is not None:
                date = parse_init(init)
                values.update(
                    init=init,
                    init_year=f"{date.year:04d}",
                    init_month=f"{date.month:02d}",
                )
            if member is not None:
                values["member"] = member
            run_config: ConfigObj = copy.deepcopy(config)
            _substitute_section(run_config, values)
            for key in ENSEMBLE_KEYS:
                run_config["default"].pop(key, None)
            labels: Dict[str, str] = {
                k: values[k] for k in ("init", "member") if k in values
            }
            runs.append((labels, run_config))

    logger.info(
        f"Ensemble: {len(inits) or 1} init(s) x {len(members) or 1} member(s) = "
        f"{len(runs)} runs"
    )
    return runs
