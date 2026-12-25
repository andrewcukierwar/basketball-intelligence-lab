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

# launchd must say that the job is idle; a failed inspection counts as no.
idle() {
  local printed state
  printed="$(launchctl print "$target" 2>/dev/null)" || printed=""
  state="$(sed -n 's/^[[:space:]]*state = //p' <<<"$printed" | head -1)"
  [ "$state" = "not running" ] && return 0
  echo "$label must be loaded and idle; it is: ${state:-unknown}. Try again later." >&2
  return 1
}

# Put plist $1 in place. Every step is checked, because a function called in a condition does not
# stop at an error. Returns 1 if the job is loaded as before, 2 if it is not loaded or not certain.
swap() {
  idle || return 1
  # Both files are ready beside the plist before the job stops, so each change is one rename.
  cp "$1" "$plist.new" && cmp -s "$1" "$plist.new" &&
    cp "$plist" "$plist.old" && cmp -s "$plist" "$plist.old" ||
    { echo "could not prepare the plist; nothing changed" >&2; rm -f "$plist.new" "$plist.old"; return 1; }
  idle || { rm -f "$plist.new" "$plist.old"; return 1; }  # it may have started meanwhile
  if ! launchctl bootout "$target"; then
    echo "launchd did not unload $label; its plist is unchanged" >&2
    rm -f "$plist.new" "$plist.old"; return 2
  fi
  if mv "$plist.new" "$plist" && load; then rm -f "$plist.old"; return 0; fi
  if mv "$plist.old" "$plist" && load; then
    echo "launchd refused the new plist; $label runs as before" >&2
    rm -f "$plist.new"; return 1
  fi
  echo "$label IS NOT LOADED. The earlier plist is $plist, $plist.old or $backup." >&2
  echo "Run: launchctl bootstrap gui/$(id -u) '$plist'" >&2
  return 2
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
done=0
swap "$staged" || done=$?
# The backup goes only when the job certainly runs as before.
if [ "$done" -eq 1 ] && cmp -s "$backup" "$plist"; then rm "$backup"; fi
[ "$done" -eq 0 ] || exit "$done"
echo "isolated: $label"
