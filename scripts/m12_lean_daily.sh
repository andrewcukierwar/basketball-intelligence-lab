#!/usr/bin/env bash
# M12 v2 lean daily pipeline (#679): feed rebuild -> EI -> darko -> EPM -> qualify.
#
# For one origin date (default: today, local/ET on this Mac) this script
#   1. rebuilds the #675 live feed from the latest postgame_github capture
#      (skipped when the feed root already holds that capture date),
#   2. produces the strict-rolling EI origin (#675, exclusive-create),
#   3. produces the darko_dpm origin (#676, exclusive-create),
#   4. produces the epm_v2 origin (#677 producer, exclusive-create, into
#      epm-v2-live-v4; origins are validated against the pinned schedule
#      denominator, so a same-morning origin fits on games strictly before
#      it and records feed staleness / zero scored rows as conditions),
#   5. qualifies the lean set for the date and seals evidence JSON
#      (exclusive-create, outside the repo).
# Each step is wall-timed on stdout/stderr; producer steps that already
# produced their origin are skipped (idempotent re-runs), and a producer
# failure is logged and carried into the qualification evidence as a
# blocked_* reason instead of aborting the remaining arms. The #678 sealer
# (separate launchd job, 120 s cadence, T-30 origins) is NOT run here; pass
# --sealed-root to consume its sealed #170 minutes vectors for the
# matched-minutes variant. A morning run therefore qualifies the projected
# control and records matched-minutes conditions; re-run next day with
# --run-tag final to finalize the variant once the vectors are sealed.
#
# Usage:
#   scripts/m12_lean_daily.sh [--date YYYY-MM-DD] [--data-root DIR] \
#       [--store DIR] [--feed-root DIR] [--ei-root DIR] [--darko-root DIR] \
#       [--epm-root DIR] [--schedule FILE] [--schedule-pin FILE] \
#       [--sealed-root DIR] [--output-root DIR] [--run-tag TAG] \
#       [--python PY] [--worktree DIR] [--rehearsal] [--burnin-out DIR]
#
# Step 6 (#704): after qualification, write the burn-in day report for the
# PREVIOUS ET date (its games are final and its sealed forecasts complete) to
# --burnin-out (default /Volumes/Mini SSD/bil-m12v2-out/burnin). Non-fatal and
# idempotent: an existing day file is skipped (the module is exclusive-create).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
worktree="$(cd "$here/.." && pwd)"
date_arg=""
data_root=""
store=""
feed_root=""
ei_root=""
darko_root=""
epm_root=""
schedule=""
schedule_pin=""
sealed_root=""
output_root="/Volumes/Mini SSD/bil-m12v2-out/lean-daily"
burnin_out="/Volumes/Mini SSD/bil-m12v2-out/burnin"
run_tag=""
python=""
rehearsal=0

while [ $# -gt 0 ]; do
  case "$1" in
    --date) [ $# -ge 2 ] || { echo "--date requires a value" >&2; exit 64; }; date_arg="$2"; shift 2 ;;
    --data-root) [ $# -ge 2 ] || { echo "--data-root requires a value" >&2; exit 64; }; data_root="$2"; shift 2 ;;
    --store) [ $# -ge 2 ] || { echo "--store requires a value" >&2; exit 64; }; store="$2"; shift 2 ;;
    --feed-root) [ $# -ge 2 ] || { echo "--feed-root requires a value" >&2; exit 64; }; feed_root="$2"; shift 2 ;;
    --ei-root) [ $# -ge 2 ] || { echo "--ei-root requires a value" >&2; exit 64; }; ei_root="$2"; shift 2 ;;
    --darko-root) [ $# -ge 2 ] || { echo "--darko-root requires a value" >&2; exit 64; }; darko_root="$2"; shift 2 ;;
    --epm-root) [ $# -ge 2 ] || { echo "--epm-root requires a value" >&2; exit 64; }; epm_root="$2"; shift 2 ;;
    --schedule) [ $# -ge 2 ] || { echo "--schedule requires a value" >&2; exit 64; }; schedule="$2"; shift 2 ;;
    --schedule-pin) [ $# -ge 2 ] || { echo "--schedule-pin requires a value" >&2; exit 64; }; schedule_pin="$2"; shift 2 ;;
    --sealed-root) [ $# -ge 2 ] || { echo "--sealed-root requires a value" >&2; exit 64; }; sealed_root="$2"; shift 2 ;;
    --burnin-out) [ $# -ge 2 ] || { echo "--burnin-out requires a value" >&2; exit 64; }; burnin_out="$2"; shift 2 ;;
    --output-root) [ $# -ge 2 ] || { echo "--output-root requires a value" >&2; exit 64; }; output_root="$2"; shift 2 ;;
    --run-tag) [ $# -ge 2 ] || { echo "--run-tag requires a value" >&2; exit 64; }; run_tag="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --worktree) [ $# -ge 2 ] || { echo "--worktree requires a value" >&2; exit 64; }; worktree="$2"; shift 2 ;;
    --rehearsal) rehearsal=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

[ -n "$date_arg" ] || date_arg="$(date +%F)"
data_root="${data_root:-$worktree/data}"
store="${store:-$data_root/raw/local-captures}"
feed_root="${feed_root:-$data_root/processed/2026-27/live-feed-v1}"
ei_root="${ei_root:-$data_root/processed/2026-27/ei-live-v1}"
darko_root="${darko_root:-$data_root/processed/2026-27/darko-live-v1}"
epm_root="${epm_root:-$data_root/processed/2026-27/epm-v2-live-v4}"
if [ -z "$python" ]; then
  if [ -x "$worktree/.venv/bin/python" ]; then python="$worktree/.venv/bin/python";
  elif [ -x "$data_root/../.venv/bin/python" ]; then python="$data_root/../.venv/bin/python";
  else python="$(command -v python3)"; fi
fi
[ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }

export PYTHONPATH="$worktree/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-2}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-2}"

log_dir="$output_root/$date_arg/logs"
mkdir -p "$log_dir"
total_start=$(date +%s)
failures=0

step_line() { echo "[m12-lean-daily] $*"; }

run_step() {
  # run_step NAME LOGFILE -- CMD... ; returns the command exit code.
  local name="$1" logfile="$2"; shift 2; [ "$1" = "--" ] && shift
  local start rc
  start=$(date +%s)
  step_line "start $name"
  if "$@" >"$logfile" 2>&1; then rc=0; else rc=$?; fi
  step_line "done  $name rc=$rc wall=$(( $(date +%s) - start ))s log=$logfile"
  return $rc
}

latest_capture_dir="$(ls -1 "$store/captures/postgame_github" 2>/dev/null | sort | tail -1 || true)"
latest_capture_date="$(printf '%s' "$latest_capture_dir" | cut -c1-8)"
latest_capture_date="${latest_capture_date:0:4}-${latest_capture_date:4:2}-${latest_capture_date:6:2}"
feed_dir="$(ls -1d "$feed_root"/*/ 2>/dev/null | sort | tail -1 || true)"
feed_dir="${feed_dir%/}"
if [ -n "$feed_dir" ] && [ "$(basename "$feed_dir")" = "$latest_capture_date" ]; then
  step_line "skip  feed-rebuild (feed $feed_dir already at latest capture $latest_capture_date)"
else
  run_step feed-rebuild "$log_dir/feed.log" -- \
    "$python" -m bil.data.live_2027_feed rebuild --store "$store" --output-root "$feed_root" || {
      step_line "fatal feed-rebuild failed (see $log_dir/feed.log)"; exit 1; }
  feed_dir="$(ls -1d "$feed_root"/*/ 2>/dev/null | sort | tail -1 || true)"
  feed_dir="${feed_dir%/}"
fi
[ -n "$feed_dir" ] && [ -d "$feed_dir/crosswalk" ] || {
  step_line "fatal no usable feed dir under $feed_root"; exit 1; }

if ls "$ei_root/$date_arg/$date_arg"/*/ratings.csv >/dev/null 2>&1; then
  step_line "skip  ei-produce (origin $date_arg already published)"
else
  ei_args=(produce --origin "$date_arg" --raw "$data_root/raw" --processed "$data_root/processed"
    --feed-dir "$feed_dir" --output-dir "$ei_root/$date_arg")
  [ "$rehearsal" = 1 ] && ei_args+=(--rehearsal)
  run_step ei-produce "$log_dir/ei.log" -- "$python" -m bil.models.ei_2027_live "${ei_args[@]}" \
    || { step_line "warn  ei-produce failed (evidence will record it)"; failures=$((failures+1)); }
fi

if [ -f "$darko_root/$date_arg/ratings.parquet" ]; then
  step_line "skip  darko-produce (origin $date_arg already published)"
else
  run_step darko-produce "$log_dir/darko.log" -- \
    "$python" -m bil.models.darko.live_2027 --raw "$data_root/raw" \
    --processed "$data_root/processed" --feed-dir "$feed_dir" \
    --output-root "$darko_root" --origins "$date_arg" \
    || { step_line "warn  darko-produce failed (evidence will record it)"; failures=$((failures+1)); }
fi

if [ -f "$epm_root/$date_arg/epm_v2.parquet" ]; then
  step_line "skip  epm-produce (origin $date_arg already published)"
else
  run_step epm-produce "$log_dir/epm.log" -- \
    "$python" -m bil.models.epm.v2_live_2027 --data "$data_root" --season 2026 \
    --origin "$date_arg" --reconciled-dir "$feed_dir/reconciled" \
    --box-dir "$feed_dir/crosswalk" --output-root "$epm_root" \
    || { step_line "warn  epm-produce failed (evidence will record it)"; failures=$((failures+1)); }
fi

if [ -z "$schedule" ]; then
  schedule_dir="$(ls -1d "$data_root/processed/2026-27/schedule-denominator-v1"/*/ 2>/dev/null | sort | tail -1 || true)"
  schedule_dir="${schedule_dir%/}"
  [ -n "$schedule_dir" ] && schedule="$schedule_dir/schedule.parquet"
  [ -z "$schedule_pin" ] && [ -n "$schedule_dir" ] && schedule_pin="$schedule_dir/pin.json"
fi
[ -n "$schedule" ] && [ -f "$schedule" ] || {
  step_line "fatal no schedule denominator parquet (pass --schedule)"; exit 1; }

evidence_name="evidence.json"
[ -n "$run_tag" ] && evidence_name="evidence-$run_tag.json"
evidence="$output_root/$date_arg/$evidence_name"
qualify_args=(qualify --data-root "$data_root" --ei-root "$ei_root" --darko-root "$darko_root"
  --epm-root "$epm_root" --crosswalk-dir "$feed_dir/crosswalk" --schedule "$schedule"
  --dates "$date_arg" --output "$evidence")
[ -n "$schedule_pin" ] && [ -f "$schedule_pin" ] && qualify_args+=(--schedule-pin "$schedule_pin")
[ -n "$sealed_root" ] && [ -d "$sealed_root" ] && qualify_args+=(--sealed-root "$sealed_root")
if ! run_step qualify "$log_dir/qualify.log" -- "$python" -m bil.evaluation.m12_qualify_lean "${qualify_args[@]}"; then
  step_line "fatal qualify failed (see $log_dir/qualify.log)"; exit 1
fi

# 6. Burn-in day report (#704) for the previous ET date; never fails the run.
prev_date="$(date -j -v-1d -f '%Y-%m-%d' "$date_arg" '+%Y-%m-%d' 2>/dev/null || date -d "$date_arg -1 day" '+%Y-%m-%d' 2>/dev/null || true)"
if [ -z "$prev_date" ]; then
  step_line "warn  burnin-day skipped (could not compute the previous date for $date_arg)"
elif [ -f "$burnin_out/day/$prev_date.json" ]; then
  step_line "skip  burnin-day (report for $prev_date already exists)"
else
  burnin_args=(day --out-root "$burnin_out" --data-root "$data_root" --schedule "$schedule"
    --capture-store "$store" --lean-root "$output_root" --date "$prev_date")
  [ -n "$sealed_root" ] && burnin_args+=(--sealer-root "$sealed_root")
  run_step burnin-day "$log_dir/burnin-day.log" -- "$python" -m bil.evaluation.m12_live_burnin "${burnin_args[@]}" \
    || step_line "warn  burnin-day failed for $prev_date (see $log_dir/burnin-day.log)"
fi

step_line "done  m12-lean-daily date=$date_arg producer_failures=$failures total_wall=$(( $(date +%s) - total_start ))s evidence=$evidence"
cat "$log_dir/qualify.log"
