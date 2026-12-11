#!/bin/bash
# Render, and optionally install, the ADR-0051 user-operated Mac mini local capture launchd jobs.
#
# Default is a DRY RUN: the two plists are rendered into --render-dir and linted with plutil,
# and nothing is copied, loaded or scheduled. Pass --install (maintainer, after review) to copy
# the stdlib-only runtime, write the plists to ~/Library/LaunchAgents and bootstrap them.
#
# Usage:
#   scripts/install_local_capture_launchd.sh --store STORE_DIR [--python PY]
#                                            [--render-dir DIR] [--support-dir DIR] [--install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/local-capture-adr51"
python=""
store=""
render=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --store) [ $# -ge 2 ] || { echo "--store requires a value" >&2; exit 64; }; store="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --render-dir) [ $# -ge 2 ] || { echo "--render-dir requires a value" >&2; exit 64; }; render="$2"; shift 2 ;;
    --support-dir) [ $# -ge 2 ] || { echo "--support-dir requires a value" >&2; exit 64; }; support="$2"; shift 2 ;;
    --install) install=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

[ -n "$store" ] || { echo "--store is required (private, e.g. under data/raw/local-captures)" >&2; exit 64; }
case "$store" in /*) ;; *) echo "--store must be an absolute path" >&2; exit 64 ;; esac
if [ -z "$python" ]; then
  python="$(command -v python3 || true)"
fi
[ -n "$python" ] && [ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }
"$python" -c "import sys; assert sys.version_info >= (3, 11)" 2>/dev/null || {
  echo "python >= 3.11 is required (datetime.UTC): $python" >&2
  exit 66
}

labels=(capture-postgame-live capture-pregame-rosters capture-pregame-lineups)
runtime="$support/runtime"
[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"

for v in "$store" "$python" "$support"; do
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*'\'*) echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done

for name in "${labels[@]}"; do
  out="$render/com.basketball-intelligence-lab.$name.plist"
  sed -e "s|@PYTHON@|$python|g" \
      -e "s|@STORE@|$store|g" \
      -e "s|@RUNTIME@|$runtime|g" \
      -e "s|@HOME_RUNTIME@|$support|g" \
      "$here/launchd/com.basketball-intelligence-lab.$name.plist.in" > "$out"
  plutil -lint "$out" >/dev/null
  echo "rendered: $out"
done

if [ "$install" -ne 1 ]; then
  echo "dry run: nothing copied, installed or loaded. Re-run with --install after review."
  exit 0
fi

mkdir -p "$runtime/src/bil/data" "$HOME/Library/LaunchAgents" "$store"
cp "$repo/src/bil/__init__.py" "$runtime/src/bil/__init__.py"
cp "$repo/src/bil/data/__init__.py" "$runtime/src/bil/data/__init__.py"
cp "$repo/src/bil/data/local_capture.py" "$runtime/src/bil/data/local_capture.py"
cp "$repo/src/bil/data/market_eval.py" "$runtime/src/bil/data/market_eval.py"
for name in "${labels[@]}"; do
  label="com.basketball-intelligence-lab.$name"
  cp "$render/$label.plist" "$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"
  echo "loaded: $label"
done
