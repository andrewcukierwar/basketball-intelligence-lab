#!/bin/bash
# Give a loaded launchd job its own Python environment instead of the main checkout's (#931).
#
# A partial `uv sync` in the main checkout removed numpy and stopped availability-170-daily for
# five days. This builds an environment from this checkout's uv.lock, with every extra and without
# the project itself, and points the job's plist at it. Nothing else in the plist changes.
#
# By default it builds nothing and prints the plan. --install needs the maintainer's written
# approval. --rollback puts the earlier plist back; the environment stays.
#
# Usage: scripts/isolate_launchd_venv.sh JOB [--install | --rollback]
#   JOB is the label after com.basketball-intelligence-lab., e.g. availability-170-daily
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
job="${1:-}"
mode="${2:-plan}"
case "$job" in ''|*[!a-z0-9-]*) echo "usage: $0 JOB [--install | --rollback]" >&2; exit 64 ;; esac
case "$mode" in plan|--install|--rollback) ;; *) echo "unknown argument: $mode" >&2; exit 64 ;; esac
label="com.basketball-intelligence-lab.$job"
plist="${LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}/$label.plist"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/$job"
venv="$support/venv"
backup="$support/$label.before-venv.plist"
[ -f "$plist" ] || { echo "no such job: $plist" >&2; exit 66; }
old="$(plutil -extract ProgramArguments.0 raw -o - "$plist")"

reload() {
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  # bootout returns before the job is gone.
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    launchctl bootstrap "gui/$(id -u)" "$plist" 2>/dev/null && return 0
    sleep 1
  done
  echo "launchd did not load $plist" >&2
  return 1
}

if [ "$mode" = --rollback ]; then
  [ -f "$backup" ] || { echo "nothing to roll back: $backup" >&2; exit 66; }
  cp "$backup" "$plist"
  reload
  echo "restored: $label"
  exit 0
fi

echo "job:         $label"
echo "python now:  $old"
echo "python then: $venv/bin/python"
if [ "$old" = "$venv/bin/python" ]; then echo "already isolated"; exit 0; fi
if [ "$mode" != --install ]; then
  echo "dry run: nothing built or changed. --install needs the maintainer's approval."
  exit 0
fi
if [ -e "$venv" ] || [ -e "$backup" ]; then
  echo "already there: $venv or $backup" >&2; exit 73
fi
mkdir -p "$support"
# The same Python version and the same locked packages as now.
version="$("$old" -c 'import platform; print(platform.python_version())')"
UV_PROJECT_ENVIRONMENT="$venv" uv sync --quiet --project "$repo" --python "$version" --locked --all-extras --no-install-project
"$venv/bin/python" -c 'import duckdb, numpy, pyarrow, scipy, sklearn'
cp "$plist" "$backup"
plutil -replace ProgramArguments.0 -string "$venv/bin/python" "$plist"
plutil -lint "$plist" >/dev/null
reload
echo "isolated: $label"
