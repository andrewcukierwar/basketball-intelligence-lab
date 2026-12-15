#!/bin/bash
# Render, and optionally install, the #678 #170 daily sealed-forecast launchd job.
#
# Default is a DRY RUN: the plist is rendered into --render-dir and linted with plutil,
# and nothing is copied, loaded or scheduled. Pass --install (maintainer/lead, after
# review) to copy a pinned runtime of src/bil (git archive of HEAD, so later checkouts
# never change a running job), write the plist to ~/Library/LaunchAgents and bootstrap
# it. Re-running --install after a code update replaces the runtime snapshot. The job
# reads #55 availability data and the local capture store read-only; the #44 shadow
# runtime/plist/protocol are never modified.
#
# Usage:
#   scripts/install_availability_170_launchd.sh \
#       --availability-root ABS --store ABS --output-root ABS \
#       [--bill-mill-dir ABS] [--box-prev-dir ABS] [--box-dir ABS] [--ei-ratings ABS] \
#       [--live-feed-dir ABS] \
#       [--python PY] [--pdf-dependency DIR] [--render-dir DIR] [--support-dir DIR] [--install]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/.." && pwd)"
support="$HOME/Library/Application Support/Basketball Intelligence Lab/availability-170-daily"
python="$HOME/Library/Application Support/Basketball Intelligence Lab/box-shadow-44/.venv/bin/python"
pdf_dependency="$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55/pdf-dependency"
availability_root=""
store=""
output_root=""
bill_mill_dir="$repo/data/raw/bill-mill-roster-observations/alias-study-v1"
box_prev_dir="$repo/data/raw/2025-26/issue-133-r3-v1"
box_dir="$repo/data/processed/2026-27/issue-303-espn-box-crosswalk-v1"
ei_ratings="$repo/data/processed/2026-27/issue-304-ei-refresh-v1/rehearsal_origins/2026-11-15/b5283bb279152a15ec90f627947ab194734ac9687aca57e8d6ff592500cbe36b/ratings.csv"
live_feed_dir=""
render=""
install=0

while [ $# -gt 0 ]; do
  case "$1" in
    --availability-root) [ $# -ge 2 ] || { echo "--availability-root requires a value" >&2; exit 64; }; availability_root="$2"; shift 2 ;;
    --store) [ $# -ge 2 ] || { echo "--store requires a value" >&2; exit 64; }; store="$2"; shift 2 ;;
    --output-root) [ $# -ge 2 ] || { echo "--output-root requires a value" >&2; exit 64; }; output_root="$2"; shift 2 ;;
    --bill-mill-dir) [ $# -ge 2 ] || { echo "--bill-mill-dir requires a value" >&2; exit 64; }; bill_mill_dir="$2"; shift 2 ;;
    --box-prev-dir) [ $# -ge 2 ] || { echo "--box-prev-dir requires a value" >&2; exit 64; }; box_prev_dir="$2"; shift 2 ;;
    --box-dir) [ $# -ge 2 ] || { echo "--box-dir requires a value" >&2; exit 64; }; box_dir="$2"; shift 2 ;;
    --ei-ratings) [ $# -ge 2 ] || { echo "--ei-ratings requires a value" >&2; exit 64; }; ei_ratings="$2"; shift 2 ;;
    --live-feed-dir) [ $# -ge 2 ] || { echo "--live-feed-dir requires a value" >&2; exit 64; }; live_feed_dir="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --pdf-dependency) [ $# -ge 2 ] || { echo "--pdf-dependency requires a value" >&2; exit 64; }; pdf_dependency="$2"; shift 2 ;;
    --render-dir) [ $# -ge 2 ] || { echo "--render-dir requires a value" >&2; exit 64; }; render="$2"; shift 2 ;;
    --support-dir) [ $# -ge 2 ] || { echo "--support-dir requires a value" >&2; exit 64; }; support="$2"; shift 2 ;;
    --install) install=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

[ -n "$availability_root" ] || { echo "--availability-root is required (private #55 root)" >&2; exit 64; }
[ -n "$store" ] || { echo "--store is required (local capture store)" >&2; exit 64; }
[ -n "$output_root" ] || { echo "--output-root is required (outside the repo)" >&2; exit 64; }
for v in "$availability_root" "$store" "$output_root" "$bill_mill_dir" "$box_prev_dir" "$box_dir" "$ei_ratings" "$python" "$support" "$pdf_dependency"; do
  case "$v" in
    /*) ;;
    *) echo "paths passed to the plist must be absolute: $v" >&2; exit 64 ;;
  esac
  case "$v" in *'|'*|*'&'*|*'<'*|*'>'*|*"'"*|*'\') echo "unsupported character in path: $v" >&2; exit 65 ;; esac
done
[ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }
"$python" -c "import sys; assert sys.version_info >= (3, 11)" 2>/dev/null || {
  echo "python >= 3.11 is required: $python" >&2; exit 66; }
PYTHONPATH="$repo/src:$pdf_dependency" "$python" -c "import duckdb, numpy, pypdf" 2>/dev/null || {
  echo "python lacks duckdb/numpy/pypdf (pypdf via --pdf-dependency): $python" >&2; exit 66; }
# OpenSSL >= 3 is required for `openssl ts` (a LibreSSL fallback silently breaks
# receipt verification assumptions); prefer the Homebrew binary the sealer resolves.
openssl_bin="/opt/homebrew/bin/openssl"
[ -x "$openssl_bin" ] || openssl_bin="$(command -v openssl || true)"
[ -n "$openssl_bin" ] || { echo "openssl not found (needed for RFC 3161 receipts)" >&2; exit 66; }
openssl_ver="$("$openssl_bin" version 2>/dev/null || true)"
case "$openssl_ver" in
  "OpenSSL "*) ;;
  *) echo "openssl >= 3 required for RFC 3161 receipts (found: ${openssl_ver:-none} at $openssl_bin)" >&2; exit 66 ;;
esac
openssl_major="$(printf '%s' "$openssl_ver" | sed -E 's/^OpenSSL ([0-9]+).*/\1/')"
[ "$openssl_major" -ge 3 ] 2>/dev/null || {
  echo "openssl >= 3 required for RFC 3161 receipts (found: $openssl_ver)" >&2; exit 66; }
# Fail fast on missing inputs the sealer cannot run without (defaults point into
# the maintainer checkout; a bare worktree lacks data/ and must pass absolutes).
[ -f "$ei_ratings" ] || { echo "EI ratings not found: $ei_ratings" >&2; exit 66; }
[ -f "$box_prev_dir/player_game_logs.parquet" ] || { echo "previous-season box logs not found under: $box_prev_dir" >&2; exit 66; }
[ -f "$box_dir/player_game_logs.parquet" ] || { echo "box logs not found under: $box_dir" >&2; exit 66; }
[ -d "$bill_mill_dir" ] || echo "warning: bill-mill dir absent ($bill_mill_dir); SDV roster fallback will be used" >&2

# Without --live-feed-dir the plists omit the flag (frozen box-dir logs are used).
if [ -n "$live_feed_dir" ]; then
  case "$live_feed_dir" in
    /*) ;;
    *) echo "--live-feed-dir must be an absolute path" >&2; exit 64 ;;
  esac
  case "$live_feed_dir" in *'|'*|*'&'*|*'<'*|*'>'*|*"'"*|*'\') echo "unsupported character in path: $live_feed_dir" >&2; exit 65 ;; esac
  [ -d "$live_feed_dir" ] || { echo "live-feed dir not found: $live_feed_dir" >&2; exit 66; }
  feed_filter=(-e "s|@LIVE_FEED_DIR@|$live_feed_dir|g")
else
  feed_filter=(-e '/<string>--live-feed-dir<\/string>/d' -e '/@LIVE_FEED_DIR@/d')
fi

labels=(availability-170-daily)
runtime="$support/runtime"
[ -n "$render" ] || render="$(mktemp -d)"
mkdir -p "$render"

for name in "${labels[@]}"; do
  out="$render/com.basketball-intelligence-lab.$name.plist"
  sed -e "s|@PYTHON@|$python|g" \
      -e "s|@AVAILABILITY_ROOT@|$availability_root|g" \
      -e "s|@STORE@|$store|g" \
      -e "s|@OUTPUT_ROOT@|$output_root|g" \
      -e "s|@BILL_MILL_DIR@|$bill_mill_dir|g" \
      -e "s|@BOX_PREV_DIR@|$box_prev_dir|g" \
      -e "s|@BOX_DIR@|$box_dir|g" \
      -e "s|@EI_RATINGS@|$ei_ratings|g" \
      -e "s|@RUNTIME@|$runtime|g" \
      -e "s|@HOME_RUNTIME@|$support|g" \
      -e "s|@PDF_DEPENDENCY@|$pdf_dependency|g" \
      "${feed_filter[@]}" \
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
  echo "cannot resolve HEAD in $repo; commit the sealer before installing" >&2; exit 65; }
mkdir -p "$runtime" "$HOME/Library/LaunchAgents" "$output_root"
rm -rf "$runtime/src"
git -C "$repo" archive "$rev" src/bil | tar -x -C "$runtime"
printf '%s\n' "$rev" > "$runtime/REVISION"
# The runtime copy is a snapshot: prove it imports before loading the job.
PYTHONPATH="$runtime/src:$pdf_dependency" "$python" -B -c \
  "import bil.models.availability_170_daily, bil.evaluation.rfc3161_receipts" || {
  echo "runtime import check failed; job not loaded" >&2; exit 70; }
for name in "${labels[@]}"; do
  label="com.basketball-intelligence-lab.$name"
  cp "$render/$label.plist" "$HOME/Library/LaunchAgents/$label.plist"
  launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/$label.plist"
  echo "loaded: $label (runtime revision $rev)"
done
