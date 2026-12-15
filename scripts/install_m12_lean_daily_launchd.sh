#!/usr/bin/env bash
# Render, and optionally install, the #679 M12 lean daily launchd job.
#
# Default is a DRY RUN: the plist is rendered into --render-dir and linted
# with plutil, and nothing is copied, installed or loaded. Pass --install
# (maintainer/lead, after review) to snapshot a pinned runtime of src/bil +
# docs/research + scripts/m12_lean_daily.sh (git archive of HEAD, so later
# checkouts never change a running job) under the support dir, write the
# plist to ~/Library/LaunchAgents and bootstrap it. The job reads the data
# tree and capture store read-only for inputs; producer outputs go to the
# data-root processed dirs (exclusive-create) and evidence/logs to
# --output-root (outside the repo). The #44/#55 jobs, plists and data are
# never modified.
#
# Usage:
#   scripts/install_m12_lean_daily_launchd.sh \
#       --data-root ABS --store ABS --output-root ABS [--sealed-root ABS] \
#       [--python PY] [--render-dir DIR] [--support-dir DIR] [--install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/m12-lean-daily"
python="$repo/.venv/bin/python"
data_root=""
store=""
output_root=""
sealed_root=""
render=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --data-root) [ $# -ge 2 ] || { echo "--data-root requires a value" >&2; exit 64; }; data_root="$2"; shift 2 ;;
    --store) [ $# -ge 2 ] || { echo "--store requires a value" >&2; exit 64; }; store="$2"; shift 2 ;;
    --output-root) [ $# -ge 2 ] || { echo "--output-root requires a value" >&2; exit 64; }; output_root="$2"; shift 2 ;;
    --sealed-root) [ $# -ge 2 ] || { echo "--sealed-root requires a value" >&2; exit 64; }; sealed_root="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --render-dir) [ $# -ge 2 ] || { echo "--render-dir requires a value" >&2; exit 64; }; render="$2"; shift 2 ;;
    --support-dir) [ $# -ge 2 ] || { echo "--support-dir requires a value" >&2; exit 64; }; support="$2"; shift 2 ;;
    --install) install=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

[ -n "$data_root" ] || { echo "--data-root is required (ROOT data/ directory)" >&2; exit 64; }
[ -n "$store" ] || { echo "--store is required (local capture store)" >&2; exit 64; }
[ -n "$output_root" ] || { echo "--output-root is required (outside the repo)" >&2; exit 64; }
for v in "$data_root" "$store" "$output_root" "$python" "$support"; do
  case "$v" in
    /*) ;;
    *) echo "paths passed to the plist must be absolute: $v" >&2; exit 64 ;;
  esac
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*"'"*|*'\') echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done
[ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }
"$python" -c "import sys; assert sys.version_info >= (3, 11)" 2>/dev/null || {
  echo "python >= 3.11 is required: $python" >&2; exit 66; }
PYTHONPATH="$repo/src" "$python" -c "import duckdb, numpy" 2>/dev/null || {
  echo "python lacks duckdb/numpy: $python" >&2; exit 66; }
[ -d "$store/captures/postgame_github" ] || {
  echo "postgame_github captures not found under: $store" >&2; exit 66; }
ls "$data_root/processed/2026-27/schedule-denominator-v1"/*/schedule.parquet >/dev/null 2>&1 || {
  echo "no pinned schedule denominator under $data_root/processed/2026-27/schedule-denominator-v1" >&2; exit 66; }

# Without --sealed-root the plist omits the flag (matched variant pending).
if [ -n "$sealed_root" ]; then
  case "$sealed_root" in
    /*) ;;
    *) echo "--sealed-root must be an absolute path" >&2; exit 64 ;;
  esac
  case "$sealed_root" in *'|'*|*'&'*|*'<'*|*'>'*|*"'"*|*'\') echo "unsupported character in path: $sealed_root" >&2; exit 65 ;; esac
  sealed_filter=(-e "s|@SEALED_ROOT@|$sealed_root|g")
else
  sealed_filter=(-e '/<string>--sealed-root<\/string>/d' -e '/@SEALED_ROOT@/d')
fi

labels=(m12-lean-daily)
runtime="$support/runtime"
[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"

for name in "${labels[@]}"; do
  out="$render/com.basketball-intelligence-lab.$name.plist"
  sed -e "s|@PYTHON@|$python|g" \
      -e "s|@DATA_ROOT@|$data_root|g" \
      -e "s|@STORE@|$store|g" \
      -e "s|@OUTPUT_ROOT@|$output_root|g" \
      -e "s|@RUNTIME@|$runtime|g" \
      -e "s|@HOME_RUNTIME@|$support|g" \
      "${sealed_filter[@]}" \
      "$here/launchd/com.basketball-intelligence-lab.$name.plist.in" > "$out"
  if grep -Eq '@[A-Z_]+@' "$out"; then
    echo "unsubstituted token remains in rendered plist: $out" >&2; exit 65
  fi
  plutil -lint "$out" >/dev/null
  echo "rendered: $out"
done

if [ "$install" -ne 1 ]; then
  echo "dry run: nothing copied, installed or loaded. Re-run with --install after review."
  exit 0
fi

rev="$(git -C "$repo" rev-parse --verify HEAD^{commit})" || {
  echo "cannot resolve HEAD in $repo; commit the lean qualification before installing" >&2; exit 65; }
mkdir -p "$runtime" "$HOME/Library/LaunchAgents" "$output_root" "$support"
rm -rf "$runtime/src" "$runtime/scripts" "$runtime/docs"
git -C "$repo" archive "$rev" src docs/research scripts | tar -x -C "$runtime"
printf '%s\n' "$rev" > "$runtime/REVISION"
# The runtime copy is a snapshot: prove the committed frozen inputs and the
# lean module import/resolve before loading the job.
PYTHONPATH="$runtime/src" "$python" -B -c \
  "import bil.evaluation.m12_qualify_lean as m; m.verified_frozen_inputs()" || {
  echo "runtime import/frozen-input check failed; job not loaded" >&2; exit 70; }
for name in "${labels[@]}"; do
  label="com.basketball-intelligence-lab.$name"
  cp "$render/$label.plist" "$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"
  echo "loaded: $label (runtime revision $rev)"
done
