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
# before any step executes. --dry-run rehearses the identical sequence
# without enrolling: the burn-in gate result is recorded but does not
# abort, and freeze passes --allow-missing-repin (status
# dry_run_not_enrollable) even though a re-pin was taken and verified.
# Dry-run deliberately does NOT pass --no-tsa: a --no-tsa freeze writes
# no manifest.tsr and the module verify CLI refuses it outright, so a
# no-TSA rehearsal could never demonstrate the verify step. Real RFC3161
# receipts (vendored freetsa -> Sectigo -> DigiCert fallback chain) are
# taken in both modes; only the enrollable status differs.
#
# Burn-in range: 2026-12-16 .. (today ET - 1). If that range is empty
# (rehearsing before 2026-12-17) the gate step is recorded as
# skipped_empty_range in dry-run mode; a non-dry run cannot reach that
# state because the enrollment window opens 2026-12-29.
#
# The epm_v2 digest is never hard-coded here: it is recomputed from the
# installed producer module via m12_preregistration_v2's
# recompute_epm_final_digest. When that returns nothing (producer not
# importable on this branch), a non-dry run refuses; a dry run falls
# back to the module's labelled candidate constant (dry-only).
#
# Usage:
#   scripts/m12_enroll_freeze.sh [--dry-run] [--python PY] [--worktree DIR]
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
dry_run=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    --worktree) [ $# -ge 2 ] || { echo "--worktree requires a value" >&2; exit 64; }; worktree="$2"; shift 2 ;;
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
data_root="${data_root:-/Volumes/Mini SSD/code/basketball-intelligence-lab/data}"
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
if [ -e "$run_dir" ]; then fail "refusing to reuse existing run dir: $run_dir"; fi
mkdir -p "$run_dir"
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
  echo "data_root=$data_root"
  echo "denominator_dir=$denominator_dir"
  echo "source_dir=$source_dir"
  echo "challenger_verdict=$challenger_verdict"
} > "$status_file"

# --- (d-pre) epm_v2 digest, recomputed from the installed module ---------------
epm_digest="$("$python" -c 'from bil.evaluation.m12_preregistration_v2 import recompute_epm_final_digest; print(recompute_epm_final_digest() or "")' 2>"$log_dir/epm-digest.err" || true)"
epm_digest_source="recomputed_from_module"
if [ -z "$epm_digest" ]; then
  if [ "$dry_run" = 1 ]; then
    epm_digest="$("$python" -c 'from bil.evaluation.m12_preregistration_v2 import EPM_V2_DIGEST_696_CANDIDATE; print(EPM_V2_DIGEST_696_CANDIDATE)')"
    epm_digest_source="module_candidate_constant_dry_run_only"
    step_line "warn epm recompute returned empty; dry-run uses labelled candidate constant"
  else
    fail "epm_v2 final digest could not be recomputed from bil.models.epm.v2_live_2027 (see $log_dir/epm-digest.err); refusing enrollable freeze"
  fi
fi
step_line "epm_v2_digest=$epm_digest source=$epm_digest_source"
write_status "epm_v2_digest=$epm_digest" "epm_v2_digest_source=$epm_digest_source"

# --- (a) burn-in gate ------------------------------------------------------------
burnin_start="2026-12-16"
burnin_end="$(TZ=America/New_York date -d "$et_today -1 day" '+%Y-%m-%d' 2>/dev/null || TZ=America/New_York date -j -v-1d -f '%Y-%m-%d' "$et_today" '+%Y-%m-%d')"
write_status "burnin_range=${burnin_start}..${burnin_end}"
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
  step_line "burnin-summary skipped: empty range $burnin_start..$burnin_end (rehearsal before 2026-12-17)"
  echo "burnin range empty: $burnin_start..$burnin_end" > "$log_dir/burnin-summary.log"
fi
write_status "burnin_rc=$burnin_rc" "burnin_out=$burnin_out"
if [ "$burnin_rc" != 0 ]; then
  if [ "$dry_run" = 1 ]; then
    step_line "warn burn-in gate rc=$burnin_rc recorded; dry-run continues (non-dry would refuse here)"
    write_status "burnin_gate=FAIL_dry_run_continued"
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
write_status "repin_dir=$repin_dir"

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
