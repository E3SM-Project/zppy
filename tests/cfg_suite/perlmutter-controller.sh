#!/bin/bash
# Run one command of the weekly cfg suite schedule on Perlmutter.
#
#   perlmutter-controller.sh /absolute/path/to/schedule.env [command [tag]]
#
# Without a command it makes one visit, which is what the scrontab does. The
# others are: status, start, logs, preview, install, remove.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 3 ]]; then
    printf '%s\n' 'Usage: perlmutter-controller.sh /absolute/path/to/schedule.env [status|start|logs|preview [tag]|install|remove]' >&2
    exit 2
fi
CONTROLLER_CONFIG="$(realpath "$1")"

# The scheduled job's own settings must not reach the jobs it submits.
for variable in "${!SLURM_@}"; do
    unset "$variable"
done

set -a
# shellcheck source=/dev/null
source "$CONTROLLER_CONFIG"
set +a
export CONTROLLER_CONFIG
: "${REPO_ROOT:?}" "${CONDA_PROFILE:?}" "${CONTROLLER_ENV:?}"
: "${STATE_DIR:?}" "${LOG_DIR:?}"

umask 002
mkdir -p "$REPO_ROOT" "$STATE_DIR" "$LOG_DIR"
# The clones are in scratch, which is purged. This one holds the code run below.
if [[ ! -d "$REPO_ROOT/zppy/.git" ]]; then
    git clone https://github.com/E3SM-Project/zppy.git "$REPO_ROOT/zppy"
fi

# conda's own scripts reference unset variables.
set +u
# shellcheck source=/dev/null
source "$CONDA_PROFILE"
conda activate "$CONTROLLER_ENV"
set -u

cd "$REPO_ROOT/zppy"
exec python -m tests.cfg_suite.schedule "${2:-advance}" ${3:+"$3"}
