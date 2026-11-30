#!/bin/bash
# Render, and optionally install, the #256 mirror-capture launchd jobs.
#
# Default is a DRY RUN: the two plists are rendered into --render-dir and linted, and nothing is
# copied, loaded or scheduled. Pass --install (maintainer, after review) to copy the runtime,
# write the plists to ~/Library/LaunchAgents and bootstrap them with launchctl.
#
# Usage:
#   scripts/install_mirror_capture_launchd.sh --store STORE_DIR [--python PY] [--render-dir DIR]
#                                             [--support-dir DIR] [--season-end-year YYYY] [--install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/mirror-capture-256"
python="$HOME/Library/Application Support/Basketball Intelligence Lab/box-shadow-44/.venv/bin/python"
store=""
season=""
render=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --store) store="$2"; shift 2 ;;
    --python) python="$2"; shift 2 ;;
    --render-dir) render="$2"; shift 2 ;;
    --support-dir) support="$2"; shift 2 ;;
    --season-end-year) season="$2"; shift 2 ;;
    --install) install=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

[ -n "$store" ] || { echo "--store is required (private, under data/raw/mirror-captures)" >&2; exit 64; }
case "$store" in /*) ;; *) echo "--store must be an absolute path" >&2; exit 64 ;; esac
[ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }
"$python" -c "import duckdb" 2>/dev/null || { echo "python lacks duckdb: $python" >&2; exit 66; }

# Without an explicit --season-end-year the plists omit the flag, so the capture CLI derives
# the season from the run date (October rollover) instead of pinning the install-time season.
if [ -n "$season" ]; then
  case "$season" in [0-9][0-9][0-9][0-9]) ;; *) echo "bad --season-end-year: $season" >&2; exit 64 ;; esac
  season_filter=(-e "s|@SEASON@|$season|g")
else
  season_filter=(-e '/<string>--season-end-year<\/string>/d' -e '/@SEASON@/d')
fi

labels=(mirror-roster mirror-tracking)
runtime="$support/runtime"
[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"

for name in "${labels[@]}"; do
  out="$render/com.basketball-intelligence-lab.$name.plist"
  # '|' cannot occur in the substituted paths; reject it rather than mis-render.
  for v in "$store" "$python" "$support"; do
    case "$v" in *'|'*|*'&'*|*'<'*) echo "unsupported character in path: $v" >&2; exit 65 ;; esac
  done
  sed -e "s|@PYTHON@|$python|g" \
      -e "s|@STORE@|$store|g" \
      -e "s|@RUNTIME@|$runtime|g" \
      -e "s|@HOME_RUNTIME@|$support|g" \
      "${season_filter[@]}" \
      "$here/launchd/com.basketball-intelligence-lab.$name.plist.in" > "$out"
  plutil -lint "$out" >/dev/null
  echo "rendered: $out"
done

if [ "$install" -ne 1 ]; then
  echo "dry run: nothing copied, installed or loaded. Re-run with --install after review."
  exit 0
fi

mkdir -p "$runtime/src/bil/data" "$HOME/Library/LaunchAgents"
cp "$repo/src/bil/__init__.py" "$runtime/src/bil/__init__.py"
cp "$repo/src/bil/data/__init__.py" "$runtime/src/bil/data/__init__.py"
cp "$repo/src/bil/data/mirror_capture.py" "$runtime/src/bil/data/mirror_capture.py"
for name in "${labels[@]}"; do
  label="com.basketball-intelligence-lab.$name"
  cp "$render/$label.plist" "$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"
  echo "loaded: $label"
done
