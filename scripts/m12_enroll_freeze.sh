#!/usr/bin/env bash
# M12 v2 enrollment-eve freeze (#704, parent #668; ADR-0080 as amended):
# burn-in gate -> repin -> check-denominator -> freeze -> verify.
#
# Deterministic sequence, fail-fast (any step failure refuses and exits
# nonzero; nothing is enrolled partially). All outputs land under
#   /Volumes/Mini SSD/bil-m12v2-out/680/enroll/<run stamp>/
# (exclusive run dir; subdirs burnin/ repin/ freeze/, status.txt).
#
# Run this on 2026-12-31 ET (window [2026-12-29 ET, first tip
# 2027-01-01 17:00 ET)); non-dry runs outside that window are refused
# before any step executes. IMPORTANT: run NON-DRY from the
# data-bearing main checkout (this script under ROOT/scripts). The
# module's own freeze/verify EPM recompute derives its root from the
# module location, so a non-dry run from a dataless worktree would
# refuse at freeze (fail-closed, after a wasted re-pin) even though
# this script's explicit --repo-root digest succeeds. Dry runs from a
# worktree are fine (--allow-missing-repin bypasses that check).
# --dry-run rehearses the identical sequence
# without enrolling: the burn-in gate result is recorded but does not
# abort, and freeze passes --allow-missing-repin (status
# dry_run_not_enrollable) even though a re-pin was taken and verified.
# Dry-run deliberately does NOT pass --no-tsa: a --no-tsa freeze writes
# no manifest.tsr and the module verify CLI refuses it outright, so a
# no-TSA rehearsal could never demonstrate the verify step. Real RFC3161
# receipts (vendored freetsa -> Sectigo -> DigiCert fallback chain) are
# taken in both modes; only the enrollable status differs.
#
# Burn-in range: 2026-12-21 .. (today ET - 1) (amended from 2026-12-16
# by maintainer approval on 2026-12-26 due to the Dec 16-20 .venv outage,
# #934). An empty or absent range
# is FATAL for non-dry runs (refused before the re-pin). Only a dry run
# may continue past it, and then only with the reason recorded loudly
# in status.txt (burnin_gate=SKIPPED_EMPTY_RANGE_dry_run_only).
#
# The epm_v2 digest is never hard-coded here: it is recomputed from the
# installed producer module via m12_preregistration_v2's
# recompute_epm_final_digest(repo_root=...). repo_root must be the
# DATA-BEARING checkout (the recompute reads data/processed SPM-fit and
# docs/research freeze inputs under it; a bare worktree without data/
# returns empty). --repo-root defaults to this script's own repo when
# it contains data/, else the main checkout
# /Volumes/Mini SSD/code/basketball-intelligence-lab. An empty recompute
# is FATAL in non-dry runs; in a dry run it is recorded loudly in
# status.txt and the module's candidate constant is used ONLY with the
# explicit --allow-candidate-digest flag (also dry-only).
#
# Input/output boundaries: this script READS schedule/capture/lean
# inputs from ROOT (--repo-root / --data-root) and writes NOTHING inside
# ROOT/data. All writes go under the SSD run dir. In particular the
# enrollment-eve re-pin is copied by the module into <run>/repin on the
# SSD -- that IS the intended 2026-12-31 re-pin location (the module's
# repin rules require an outside-repo exclusive dir) -- and the freeze
# and verify --repin-dir arguments point there.
#
# Usage:
#   scripts/m12_enroll_freeze.sh [--dry-run] [--allow-candidate-digest]
#       [--python PY] [--worktree DIR] [--repo-root DIR]
#       [--data-root DIR] [--source-dir DIR] [--denominator-dir DIR]
#       [--challenger-verdict FILE] [--out-root DIR] [--sealer-root DIR]
#       [--capture-store DIR] [--eval-store DIR] [--lean-root DIR]
#       [--burnin-out DIR]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
worktree="$(cd "$here/.." && pwd)"
data_root=""
source_dir=""
denominator_dir=""
challenger_verdict="/Volumes/Mini SSD/bil-m12v2-out/667-final/r1-v570/challenger-verdict-r2.json"
out_root="/Volumes/Mini SSD/bil-m12v2-out/680/enroll"
burnin_out=""
sealer_root="/Volumes/Mini SSD/bil-m12v2-out/678/sealed-live"
capture_store=""
eval_store=""
lean_root="/Volumes/Mini SSD/bil-m12v2-out/lean-daily"
python=""
repo_root=""
dry_run=0
allow_candidate_digest=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --allow-candidate-digest) allow_candidate_digest=1; shift ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --worktree) [ $# -ge 2 ] || { echo "--worktree requires a value" >&2; exit 64; }; worktree="$2"; shift 2 ;;
    --repo-root) [ $# -ge 2 ] || { echo "--repo-root requires a value" >&2; exit 64; }; repo_root="$2"; shift 2 ;;
    --data-root) [ $# -ge 2 ] || { echo "--data-root requires a value" >&2; exit 64; }; data_root="$2"; shift 2 ;;
    --source-dir) [ $# -ge 2 ] || { echo "--source-dir requires a value" >&2; exit 64; }; source_dir="$2"; shift 2 ;;
    --denominator-dir) [ $# -ge 2 ] || { echo "--denominator-dir requires a value" >&2; exit 64; }; denominator_dir="$2"; shift 2 ;;
    --challenger-verdict) [ $# -ge 2 ] || { echo "--challenger-verdict requires a value" >&2; exit 64; }; challenger_verdict="$2"; shift 2 ;;
    --out-root) [ $# -ge 2 ] || { echo "--out-root requires a value" >&2; exit 64; }; out_root="$2"; shift 2 ;;
    --burnin-out) [ $# -ge 2 ] || { echo "--burnin-out requires a value" >&2; exit 64; }; burnin_out="$2"; shift 2 ;;
    --sealer-root) [ $# -ge 2 ] || { echo "--sealer-root requires a value" >&2; exit 64; }; sealer_root="$2"; shift 2 ;;
    --capture-store) [ $# -ge 2 ] || { echo "--capture-store requires a value" >&2; exit 64; }; capture_store="$2"; shift 2 ;;
    --eval-store) [ $# -ge 2 ] || { echo "--eval-store requires a value" >&2; exit 64; }; eval_store="$2"; shift 2 ;;
    --lean-root) [ $# -ge 2 ] || { echo "--lean-root requires a value" >&2; exit 64; }; lean_root="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

step_line() { echo "[m12-enroll-freeze] $*"; }
fail() { step_line "REFUSED: $*"; exit 1; }

# --- enrollment window gate (before any output is created) -------------------
et_now="$(TZ=America/New_York date '+%Y-%m-%dT%H:%M:%S')"
et_today="$(printf '%s' "$et_now" | cut -c1-10)"
if [ "$dry_run" != 1 ]; then
  if [ "$et_today" \< "2026-12-29" ] || [ ! "$et_now" \< "2027-01-01T17:00:00" ]; then
    step_line "REFUSED: non-dry enrollment only inside [2026-12-29 ET, 2027-01-01 17:00 ET); now ET=$et_now"
    step_line "hint: rehearse with --dry-run"
    exit 2
  fi
fi

# --- defaults ------------------------------------------------------------------
# repo_root: data-bearing checkout for the EPM recompute + input reads.
# Default: this script's own repo when it contains data/, else the main
# checkout. (A bare git worktree has no data/ and recomputes empty.)
main_checkout="/Volumes/Mini SSD/code/basketball-intelligence-lab"
if [ -z "$repo_root" ]; then
  if [ -d "$worktree/data/processed" ]; then repo_root="$worktree";
  elif [ -d "$main_checkout/data/processed" ]; then repo_root="$main_checkout";
  else repo_root="$worktree"; fi
fi
data_root="${data_root:-$repo_root/data}"
schedule_base="$data_root/processed/2026-27/schedule-denominator-v1"
denominator_dir="${denominator_dir:-$schedule_base/2026-12-14}"
if [ -z "$source_dir" ]; then
  source_dir="$(ls -1d "$schedule_base"/*/ 2>/dev/null | sort | tail -1 || true)"
  source_dir="${source_dir%/}"
fi
capture_store="${capture_store:-$data_root/raw/local-captures}"
eval_store="${eval_store:-$capture_store/market-eval}"
if [ -z "$python" ]; then
  if [ -x "$data_root/../.venv/bin/python" ]; then python="$data_root/../.venv/bin/python";
  elif [ -x "$worktree/.venv/bin/python" ]; then python="$worktree/.venv/bin/python";
  else python="$(command -v python3)"; fi
fi
[ -x "$python" ] || fail "python not executable: $python"
[ -f "$denominator_dir/schedule.parquet" ] || fail "baseline denominator lacks schedule.parquet: $denominator_dir"
[ -n "$source_dir" ] && [ -f "$source_dir/schedule.parquet" ] || fail "no --source-dir schedule.parquet (pass --source-dir)"
[ -f "$challenger_verdict" ] || fail "challenger verdict not found: $challenger_verdict"

export PYTHONPATH="$worktree/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-2}"
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-2}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-2}"

run_stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
run_dir="$out_root/$run_stamp"
# Exclusive run-dir creation: atomic mkdir of the final component (no
# -p), so a same-second double invocation cannot share a run dir.
mkdir -p "$out_root"
if ! mkdir "$run_dir" 2>/dev/null; then
  fail "refusing to reuse existing run dir: $run_dir"
fi
burnin_out="${burnin_out:-$run_dir/burnin}"
repin_dir="$run_dir/repin"
freeze_dir="$run_dir/freeze"
status_file="$run_dir/status.txt"
mkdir -p "$burnin_out"
log_dir="$run_dir/logs"
mkdir -p "$log_dir"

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

write_status() {
  # write_status KEY=VALUE... (appended to the final status block)
  printf '%s\n' "$@" >> "$status_file"
}

{
  echo "m12-enroll-freeze status block"
  echo "run_stamp=$run_stamp"
  echo "run_dir=$run_dir"
  echo "dry_run=$([ "$dry_run" = 1 ] && echo true || echo false)"
  echo "et_now=$et_now"
  echo "worktree=$worktree"
  echo "repo_root=$repo_root"
  echo "data_root=$data_root"
  echo "allow_candidate_digest=$([ "$allow_candidate_digest" = 1 ] && echo true || echo false)"
  echo "io_boundary=inputs_read_from_repo_root_data_root_read_only; writes_only_under_run_dir=$run_dir; repin_dir=$run_dir/repin (intended 2026-12-31 repin location; freeze/verify --repin-dir point there); nothing_written_inside_ROOT_data"
  echo "denominator_dir=$denominator_dir"
  echo "source_dir=$source_dir"
  echo "challenger_verdict=$challenger_verdict"
} > "$status_file"

# --- (d-pre) epm_v2 digest, recomputed from the installed module ---------------
# Explicit repo_root: the recompute reads data/ + docs/research inputs
# under repo_root, so the cwd/worktree default (no data/) returns empty.
epm_digest="$("$python" -c 'import sys; from pathlib import Path; from bil.evaluation.m12_preregistration_v2 import recompute_epm_final_digest; print(recompute_epm_final_digest(Path(sys.argv[1])) or "")' "$repo_root" 2>"$log_dir/epm-digest.err" || true)"
epm_digest_source="recomputed_from_module"
if [ -z "$epm_digest" ]; then
  write_status "epm_digest_recompute=FAILED_EMPTY" "epm_digest_recompute_repo_root=$repo_root" "epm_digest_recompute_error_log=$log_dir/epm-digest.err"
  step_line "ERROR epm_v2 digest recompute returned EMPTY with repo_root=$repo_root (see $log_dir/epm-digest.err)"
  if [ "$dry_run" = 1 ] && [ "$allow_candidate_digest" = 1 ]; then
    epm_digest="$("$python" -c 'from bil.evaluation.m12_preregistration_v2 import EPM_V2_DIGEST_696_CANDIDATE; print(EPM_V2_DIGEST_696_CANDIDATE)')"
    epm_digest_source="module_candidate_constant_dry_run_only"
    write_status "epm_digest_fallback=candidate_constant_explicit_allow_candidate_digest_dry_run_only"
    step_line "warn dry-run fallback to candidate constant under explicit --allow-candidate-digest (never enrollable)"
  elif [ "$dry_run" = 1 ]; then
    fail "epm_v2 digest recompute empty in dry-run; refusing to fall back to the candidate constant without explicit --allow-candidate-digest (see status.txt + $log_dir/epm-digest.err)"
  else
    fail "epm_v2 final digest could not be recomputed from bil.models.epm.v2_live_2027 with repo_root=$repo_root (see $log_dir/epm-digest.err and status.txt); refusing enrollable freeze"
  fi
fi
step_line "epm_v2_digest=$epm_digest source=$epm_digest_source repo_root=$repo_root"
write_status "epm_v2_digest=$epm_digest" "epm_v2_digest_source=$epm_digest_source" "epm_digest_repo_root=$repo_root"

# --- (a) burn-in gate ------------------------------------------------------------
# Amended from 2026-12-16 to 2026-12-21 by maintainer approval on 2026-12-26
# (#934) after the Dec 16-20 .venv outage on availability-170-daily.
burnin_start="2026-12-21"
burnin_end="$(TZ=America/New_York date -d "$et_today -1 day" '+%Y-%m-%d' 2>/dev/null || TZ=America/New_York date -j -v-1d -f '%Y-%m-%d' "$et_today" '+%Y-%m-%d')"
write_status "burnin_range=${burnin_start}..${burnin_end}"
# Empty range: FATAL for non-dry (before any re-pin). Dry-run only may
# continue, with the reason recorded loudly here and in status.txt.
if [ "$burnin_start" \> "$burnin_end" ]; then
  if [ "$dry_run" != 1 ]; then
    write_status "burnin_gate=FATAL_EMPTY_OR_ABSENT_RANGE" "burnin_skip_reason=empty_range_${burnin_start}..${burnin_end}_non_dry_refused"
    fail "empty/absent burn-in range $burnin_start..$burnin_end is fatal for non-dry enrollment; refusing before re-pin"
  fi
  write_status "burnin_gate=SKIPPED_EMPTY_RANGE_dry_run_only" "burnin_skip_reason=empty_range_before_2026-12-22_rehearsal_only"
  step_line "ERROR burn-in range EMPTY ($burnin_start..$burnin_end): continuing ONLY because --dry-run (non-dry would refuse fatally)"
fi
burnin_rc=0
if [ ! "$burnin_start" \> "$burnin_end" ]; then
  set +e
  run_step burnin-summary "$log_dir/burnin-summary.log" -- \
    "$python" -m bil.evaluation.m12_live_burnin summary \
      --start "$burnin_start" --end "$burnin_end" --out-root "$burnin_out" \
      --data-root "$data_root" --sealer-root "$sealer_root" \
      --capture-store "$capture_store" --eval-store "$eval_store" --lean-root "$lean_root" \
      --schedule-dir "$denominator_dir"
  burnin_rc=$?
  set -e
  cat "$log_dir/burnin-summary.log"
else
  burnin_rc=3
  step_line "burnin-summary skipped: empty range $burnin_start..$burnin_end (rehearsal before 2026-12-22; dry-run only, see status.txt)"
  echo "burnin range empty: $burnin_start..$burnin_end (dry-run skip recorded in status.txt)" > "$log_dir/burnin-summary.log"
fi
write_status "burnin_rc=$burnin_rc" "burnin_out=$burnin_out"
if [ "$burnin_rc" = 0 ]; then
  # Absent-summary assertion: a passing gate must have produced its file.
  burnin_summary_file="$burnin_out/summary/${burnin_start}_${burnin_end}.json"
  [ -s "$burnin_summary_file" ] || fail "burn-in summary file absent/empty after exit 0: $burnin_summary_file; refusing"
  write_status "burnin_summary_file=$burnin_summary_file"
fi
if [ "$burnin_rc" != 0 ]; then
  if [ "$dry_run" = 1 ]; then
    if [ "$burnin_start" \> "$burnin_end" ]; then
      step_line "warn empty burn-in range recorded above; dry-run continues (non-dry is FATAL here)"
    else
      step_line "warn burn-in gate rc=$burnin_rc recorded; dry-run continues (non-dry would refuse here)"
      write_status "burnin_gate=FAIL_dry_run_continued"
    fi
  else
    write_status "overall=REFUSED_burnin_gate_rc_$burnin_rc"
    fail "burn-in gate failed rc=$burnin_rc (summary must exit 0); see $log_dir/burnin-summary.log and $burnin_out/summary/"
  fi
else
  write_status "burnin_gate=PASS"
fi

# --- (b) enrollment-eve re-pin ---------------------------------------------------
run_step repin "$log_dir/repin.log" -- \
  "$python" -m bil.evaluation.m12_preregistration_v2 repin \
    --source-dir "$source_dir" --out-dir "$repin_dir" \
  || fail "repin failed (see $log_dir/repin.log)"
cat "$log_dir/repin.log"
write_status "repin_dir=$repin_dir" "repin_location=intended_2026-12-31_location_under_run_dir_outside_ROOT_data; freeze_and_verify_repin_dir_point_here"

# --- (c) denominator diff ---------------------------------------------------------
run_step check-denominator "$log_dir/check-denominator.log" -- \
  "$python" -m bil.evaluation.m12_preregistration_v2 check-denominator \
    --old-dir "$denominator_dir" --new-dir "$repin_dir" \
    --out "$run_dir/check-denominator.json" \
  || fail "check-denominator failed (see $log_dir/check-denominator.log)"
cat "$log_dir/check-denominator.log"
write_status "check_denominator=$run_dir/check-denominator.json"

# --- (d) freeze -------------------------------------------------------------------
freeze_args=(freeze --denominator-dir "$denominator_dir" --repin-dir "$repin_dir"
  --epm-v2-digest "$epm_digest" --challenger-verdict "$challenger_verdict"
  --out-dir "$freeze_dir")
if [ "$dry_run" = 1 ]; then
  freeze_args+=(--allow-missing-repin)
  step_line "dry-run freeze: --allow-missing-repin (manifest labelled dry_run_not_enrollable, never enrollable)"
fi
run_step freeze "$log_dir/freeze.log" -- \
  "$python" -m bil.evaluation.m12_preregistration_v2 "${freeze_args[@]}" \
  || fail "freeze failed/refused (see $log_dir/freeze.log)"
cat "$log_dir/freeze.log"
write_status "freeze_dir=$freeze_dir" "manifest=$freeze_dir/manifest.json"

# --- (e) verify -------------------------------------------------------------------
run_step verify "$log_dir/verify.log" -- \
  "$python" -m bil.evaluation.m12_preregistration_v2 verify \
    --manifest "$freeze_dir/manifest.json" \
    --denominator-dir "$denominator_dir" --repin-dir "$repin_dir" \
    --challenger-verdict "$challenger_verdict" \
  || fail "verify failed (see $log_dir/verify.log)"
cat "$log_dir/verify.log"

# --- final status block -------------------------------------------------------------
if [ "$dry_run" = 1 ]; then
  overall="DRY_RUN_OK_not_enrollable"
else
  overall="ENROLLABLE_FREEZE_VERIFIED"
fi
write_status "overall=$overall" "finished_et=$(TZ=America/New_York date '+%Y-%m-%dT%H:%M:%S')"
step_line "=== final status ($overall) ==="
cat "$status_file"
step_line "done  m12-enroll-freeze overall=$overall run_dir=$run_dir"
