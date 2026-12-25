#!/bin/bash
# Give a loaded launchd job its own Python environment instead of the main checkout's (#931).
#
# A partial `uv sync` in the main checkout removed numpy and stopped availability-170-daily for
# five days. This builds an environment from this checkout's uv.lock, with every extra and without
# the project itself, and points the job's plist at it. Nothing else in the plist changes.
#
# By default it builds nothing and prints the plan. --install needs the maintainer's written
# approval. It refuses while the job is running, and if launchd does not take the new plist it puts
# the earlier one back. --rollback puts the earlier plist back later; the environment stays.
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
target="gui/$(id -u)/$label"
plist="${LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}/$label.plist"
support="${SUPPORT_ROOT:-$HOME/Library/Application Support/Basketball Intelligence Lab}/$job"
venv="$support/venv"
backup="$support/$label.before-venv.plist"
[ -f "$plist" ] || { echo "no such job: $plist" >&2; exit 66; }
[ "$(plutil -extract Label raw -o - "$plist")" = "$label" ] || { echo "$plist has another label" >&2; exit 65; }
old="$(plutil -extract ProgramArguments.0 raw -o - "$plist")"

load() {  # launchd needs a moment after bootout
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    launchctl bootstrap "gui/$(id -u)" "$plist" 2>/dev/null && return 0
    sleep "${RETRY_S:-1}"
  done
  return 1
}

swap() {  # put plist $1 in place, or keep the job as it was
  local before
  if launchctl print "$target" | grep -q 'state = running'; then
    echo "$label is running now; try again when it has finished" >&2; return 75
  fi
  before="$(mktemp)"
  cp "$plist" "$before"
  launchctl bootout "$target" || { echo "launchd did not unload $label; nothing changed" >&2; return 1; }
  cp "$1" "$plist"
  if load; then return 0; fi
  cp "$before" "$plist"
  if load; then
    echo "launchd refused the new plist; $label runs as before" >&2
  else
    echo "$label IS NOT LOADED. Its plist is as before. Run: launchctl bootstrap gui/$(id -u) '$plist'" >&2
  fi
  return 1
}

if [ "$mode" = --rollback ]; then
  [ -f "$backup" ] || { echo "nothing to roll back: $backup" >&2; exit 66; }
  swap "$backup"
  echo "restored: $label"
  exit 0
fi

echo "job:         $label"
echo "python now:  $old"
echo "python then: $venv/bin/python"
if [ "$old" = "$venv/bin/python" ]; then echo "already isolated"; exit 0; fi
case "$old" in
  */basketball-intelligence-lab/.venv/bin/python) ;;
  *) echo "this job does not use the main checkout's environment" >&2; exit 65 ;;
esac
if [ "$mode" != --install ]; then
  echo "dry run: nothing built or changed. --install needs the maintainer's approval."
  exit 0
fi
if [ -e "$backup" ]; then echo "already there: $backup" >&2; exit 73; fi
mkdir -p "$support"
if [ ! -e "$venv" ]; then
  # The same Python version, and the packages of this checkout's lock.
  version="$("$old" -c 'import platform; print(platform.python_version())')"
  UV_PROJECT_ENVIRONMENT="$venv" uv sync --quiet --project "$repo" --python "$version" --locked --all-extras --no-install-project
fi
"$venv/bin/python" -c 'import duckdb, numpy, pyarrow, scipy, sklearn'
staged="$support/$label.staged.plist"
cp "$plist" "$staged"
# On a list item, plutil's -replace inserts, so the old one goes first.
plutil -remove ProgramArguments.0 "$staged"
plutil -insert ProgramArguments.0 -string "$venv/bin/python" "$staged"
plutil -lint "$staged" >/dev/null
cp "$plist" "$backup"
if ! swap "$staged"; then rm "$backup"; exit 1; fi
echo "isolated: $label"
