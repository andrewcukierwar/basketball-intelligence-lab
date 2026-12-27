#!/bin/bash
# Render, and optionally install, one of the operations jobs (#931, #932):
#
#   ops-watchdog      checks every live job, the live season and free space, and shows an alert
#   pit-archive       keeps each file the live runner downloaded before it is pruned
#   capture-movement  saves the NBA's transaction list every hour (contacts stats.nba.com)
#   tipoff            forecasts again with announced starting fives (contacts stats.nba.com)
#   injury-quarters   saves the injury reports of :15, :30 and :45 (contacts ak-static.cms.nba.com)
#
# By default this only writes the plist to --render-dir and checks it. --install needs the
# maintainer's written approval: it copies the committed code and loads the job. It refuses to
# replace an existing install. docs/operations.md says how to remove one.
#
# Usage:
#   scripts/install_ops_launchd.sh JOB [--live ABS] [--store ABS] [--runner ABS] [--python PY]
#       [--support-dir ABS] [--render-dir DIR] [--install]
set -Eeuo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
job="${1:-}"
case "$job" in
  ops-watchdog) files=(scripts/ops_watchdog.py) ;;
  pit-archive) files=(scripts/pit_archive.py) ;;
  capture-movement) files=(src/bil/__init__.py src/bil/data/__init__.py
                           src/bil/data/local_capture.py src/bil/data/market_eval.py) ;;
  tipoff) files=(scripts/tipoff_job.py) ;;
  injury-quarters) files=(scripts/injury_quarters.py) ;;
  *) echo "the job is ops-watchdog, pit-archive, capture-movement, tipoff or injury-quarters" >&2; exit 64 ;;
esac
shift
label="com.basketball-intelligence-lab.$job"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/$job"
if [ "$job" = capture-movement ]; then
  python="$(command -v python3 || true)"
else
  python="/usr/bin/python3"
fi
live=""
store=""
runner=""
render=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --install) install=1; shift; continue ;;
    --live|--store|--runner|--python|--support-dir|--render-dir) ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
  [ $# -ge 2 ] || { echo "$1 requires a value" >&2; exit 64; }
  case "$1" in
    --live) live="$2" ;;
    --store) store="$2" ;;
    --runner) runner="$2" ;;
    --python) python="$2" ;;
    --support-dir) support="$2" ;;
    --render-dir) render="$2" ;;
  esac
  shift 2
done

template="$here/launchd/$label.plist.in"
for need in live store runner; do
  token="@$(printf '%s' "$need" | tr '[:lower:]' '[:upper:]')@"
  if grep -q "$token" "$template" && [ -z "${!need}" ]; then
    echo "$job needs --$need" >&2; exit 64
  fi
done
for v in "$support" "$live" "$store" "$runner" "$python"; do
  case "$v" in ''|/*) ;; *) echo "path must be absolute: $v" >&2; exit 64 ;; esac
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*'\'*|*..*) echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done

[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"
plist="$render/$label.plist"
# Never write over a file, here or below: the target could be a live job's own plist.
set -C
if [ -e "$plist" ] || [ -L "$plist" ]; then
  echo "refusing to overwrite $plist" >&2; exit 73
fi
sed -e "s|@SUPPORT@|$support|g" -e "s|@LIVE@|$live|g" -e "s|@STORE@|$store|g" \
    -e "s|@RUNNER@|$runner|g" -e "s|@PYTHON@|$python|g" \
    "$template" > "$plist"
if grep -Eq '@[A-Z]+@' "$plist"; then
  echo "unfilled token in $plist" >&2; exit 65
fi
if command -v plutil >/dev/null; then plutil -lint "$plist" >/dev/null; fi
echo "rendered: $plist"

if [ "$install" -ne 1 ]; then
  echo "dry run: nothing copied or loaded. --install needs the maintainer's approval."
  exit 0
fi

installed="$HOME/Library/LaunchAgents/$label.plist"
for v in "$support/runtime" "$support/venv" "$installed"; do
  if [ -e "$v" ] || [ -L "$v" ]; then
    echo "already installed ($v exists); see docs/operations.md" >&2; exit 73
  fi
done
if launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
  echo "$label is already loaded" >&2; exit 73
fi
if [ "$job" != tipoff ]; then
  [ -x "$python" ] || { echo "python is not executable: $python" >&2; exit 66; }
fi
if [ "$job" = tipoff ]; then  # it must read the very config that the live runner uses
  used="$(plutil -extract ProgramArguments json -o - "$HOME/Library/LaunchAgents/com.basketball-intelligence-lab.live-865.plist" | tr -d '\\\\')"
  case "$used" in
    *"\"$runner/config.json\""*) ;;
    *) echo "the live runner does not use $runner/config.json" >&2; exit 66 ;;
  esac
fi
rev="$(git -C "$repo" rev-parse --verify 'HEAD^{commit}')"
mkdir -p "$support" "$HOME/Library/LaunchAgents"
mkdir "$support/runtime"  # fails if another install got here first
# From here on, a failure takes back what this run made, so that it can simply be run again.
wrote=0
trap 'rm -rf "$support/runtime" "$support/venv"; [ "$wrote" -eq 0 ] || rm -f "$installed"
      echo "not installed" >&2' ERR
chmod 700 "$support"
for file in "${files[@]}"; do
  to="$support/runtime/${file#scripts/}"
  mkdir -p "$(dirname "$to")"
  git -C "$repo" show "$rev:$file" > "$to"
done
printf '%s\n' "$rev" > "$support/runtime/REVISION"
# Try the copied code before launchd does. None of these makes a request.
if [ "$job" = capture-movement ]; then
  "$python" -c 'import sys; assert sys.version_info >= (3, 11), "python 3.11 or later is required"'
  "$python" -m venv --without-pip "$support/venv"
  PYTHONPATH="$support/runtime/src" "$support/venv/bin/python" -B -m bil.data.local_capture "$store" movement --help >/dev/null
elif [ "$job" = tipoff ]; then
  PYTHONPATH="$runner/runtime/src" "$runner/runtime/.venv/bin/python" -B "$support/runtime/tipoff_job.py" --config "$runner/config.json" --lineups "$support/lineups" --check
else
  "$python" -I -B "$support/runtime/$(basename "${files[0]}")" --help >/dev/null
fi
cat "$plist" > "$support/runtime/job.plist"
ln "$support/runtime/job.plist" "$installed"  # whole or not at all; refuses if it exists
wrote=1
launchctl bootstrap "gui/$(id -u)" "$installed"
trap - ERR
echo "loaded: $label (revision $rev)"
