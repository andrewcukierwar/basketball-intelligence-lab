#!/bin/bash
# Render, and optionally install, the #783 line-logger launchd job.
#
# By default this only writes the plist to --render-dir and checks it. Nothing is copied or
# loaded. --install needs the maintainer's written approval: it copies the committed logger,
# makes the job its own Python environment (standard library only) and loads the job.
# It refuses to replace an existing install, so a running log is never changed by accident.
#
# Usage:
#   scripts/install_line_logger_783_launchd.sh --start YYYY-MM-DD --end YYYY-MM-DD \
#       [--python PY] [--store ABS] [--support-dir ABS] [--render-dir DIR] [--install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
label="com.basketball-intelligence-lab.line-logger-783"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/line-logger-783"
python="$(command -v python3 || true)"
store=""
render=""
start=""
end=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --install) install=1; shift; continue ;;
    --start|--end|--python|--store|--support-dir|--render-dir) ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
  [ $# -ge 2 ] || { echo "$1 requires a value" >&2; exit 64; }
  case "$1" in
    --start) start="$2" ;;
    --end) end="$2" ;;
    --python) python="$2" ;;
    --store) store="$2" ;;
    --support-dir) support="$2" ;;
    --render-dir) render="$2" ;;
  esac
  shift 2
done
[ -n "$store" ] || store="$support/store"

for v in "$support" "$store"; do
  case "$v" in /*) ;; *) echo "path must be absolute: $v" >&2; exit 64 ;; esac
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*'\'*|*..*) echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done
# The import guard looks for this name, so the store's path must carry it.
case "$store" in *line-logger*) ;; *) echo "the store path must contain line-logger" >&2; exit 65 ;; esac
[ -x "$python" ] || { echo "python not found: $python" >&2; exit 66; }
"$python" -I -c '
import sys
from datetime import date
from pathlib import Path
assert sys.version_info >= (3, 11), "python 3.11 or later is required"
start, end = map(date.fromisoformat, sys.argv[1:3])
assert start <= end, "--end is before --start"
store, repo = (Path(p).resolve() for p in sys.argv[3:])
assert not store.is_relative_to(repo), "the store must be outside the repository"
' "$start" "$end" "$store" "$repo" || { echo "bad --start, --end, --store or --python" >&2; exit 64; }

[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"
plist="$render/$label.plist"
# Never write over a file, here or below: the target could be the live job's own plist.
set -C
if [ -e "$plist" ] || [ -L "$plist" ]; then
  echo "refusing to overwrite $plist" >&2; exit 73
fi
sed -e "s|@SUPPORT@|$support|g" -e "s|@STORE@|$store|g" \
    -e "s|@START@|$start|g" -e "s|@END@|$end|g" \
    "$here/launchd/$label.plist.in" > "$plist"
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
    echo "already installed ($v exists); see docs/research/m12-line-logger.md" >&2; exit 73
  fi
done
rev="$(git -C "$repo" rev-parse --verify 'HEAD^{commit}')"
mkdir -p "$support" "$HOME/Library/LaunchAgents"
mkdir "$support/runtime"  # fails if another install got here first
chmod 700 "$support"
git -C "$repo" show "$rev:src/bil/data/line_logger.py" > "$support/runtime/line_logger.py"
printf '%s\n' "$rev" > "$support/runtime/REVISION"
"$python" -m venv --without-pip "$support/venv"
"$support/venv/bin/python" -I -B "$support/runtime/line_logger.py" --help >/dev/null
cat "$plist" > "$installed"
launchctl bootstrap "gui/$(id -u)" "$installed"
echo "loaded: $label (revision $rev)"
