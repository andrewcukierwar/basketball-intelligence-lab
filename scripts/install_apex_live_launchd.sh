#!/bin/bash
# Render, and optionally install, the launchd job that seals APEX (#1004, #1008).
#
# By default this only writes the plist to --render-dir and checks it. Nothing is copied or
# loaded. --install needs the maintainer's written approval: it makes a git worktree pinned to
# --revision, gives it its own Python environment and loads the job. It refuses to replace an
# existing install.
#
# Usage:
#   scripts/install_apex_live_launchd.sh --config ABS [--support-dir ABS] [--render-dir DIR] \
#       [--revision REV --install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
label="com.basketball-intelligence-lab.apex-live"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/apex-live"
config=""
render=""
revision=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --install) install=1; shift; continue ;;
    --config|--support-dir|--render-dir|--revision) ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
  [ $# -ge 2 ] || { echo "$1 requires a value" >&2; exit 64; }
  case "$1" in
    --config) config="$2" ;;
    --support-dir) support="$2" ;;
    --render-dir) render="$2" ;;
    --revision) revision="$2" ;;
  esac
  shift 2
done

[ -f "$config" ] || { echo "--config must name a file" >&2; exit 66; }
for v in "$support" "$config"; do
  case "$v" in /*) ;; *) echo "path must be absolute: $v" >&2; exit 64 ;; esac
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*'\'*|*..*) echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done

[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"
plist="$render/$label.plist"
# Never write over a file, here or below: the target could be the live job's own plist.
set -C
if [ -e "$plist" ] || [ -L "$plist" ]; then
  echo "refusing to overwrite $plist" >&2; exit 73
fi
sed -e "s|@RUNTIME@|$support/runtime|g" -e "s|@LOGS@|$support|g" -e "s|@CONFIG@|$config|g" \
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

[ -n "$revision" ] || { echo "--install needs --revision" >&2; exit 64; }
rev="$(git -C "$repo" rev-parse --verify "$revision^{commit}")"
installed="$HOME/Library/LaunchAgents/$label.plist"
for v in "$support/runtime" "$installed"; do
  if [ -e "$v" ] || [ -L "$v" ]; then
    echo "already installed ($v exists); see docs/research/apex-upstream-daily.md" >&2; exit 73
  fi
done
mkdir -p "$support" "$HOME/Library/LaunchAgents"
chmod 700 "$support"
git -C "$repo" worktree add --detach "$support/runtime" "$rev"
# Its own environment, so a sync in the main checkout cannot break this job, or the reverse.
(cd "$support/runtime" && uv sync --locked --all-extras)
(cd "$support/runtime" && PYTHONPATH=src .venv/bin/python -m bil.models.apex_upstream.live --help >/dev/null)
cat "$plist" > "$installed"
launchctl bootstrap "gui/$(id -u)" "$installed"
echo "loaded: $label (revision $rev)"
