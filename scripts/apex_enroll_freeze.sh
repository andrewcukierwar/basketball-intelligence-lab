#!/usr/bin/env bash
# APEX 2027 prospective pre-registration freeze & offline verify wrapper.
#
# Creates an exclusive, outside-repo, RFC 3161-timestamped prospective freeze
# manifest for APEX (`apex-m16-v3`) covering 2027-01-01..2027-04-11 (725 RS games)
# alongside M12 v2 without touching any M12 or PULSE freeze artifact.
#
# Usage:
#   scripts/apex_enroll_freeze.sh [--dry-run] [--repin-dir DIR] [--out-root DIR]
#       [--repo-root DIR] [--denominator-dir DIR] [--python PY]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$here/.." && pwd)"
denominator_dir=""
repin_dir=""
last_inspected_date=""
out_root="/Volumes/Mini SSD/bil-nextgen-out/apex-prereg-2027"
python=""
dry_run=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1; shift ;;
    --repo-root) [ $# -ge 2 ] || { echo "--repo-root requires a value" >&2; exit 64; }; repo_root="$2"; shift 2 ;;
    --denominator-dir) [ $# -ge 2 ] || { echo "--denominator-dir requires a value" >&2; exit 64; }; denominator_dir="$2"; shift 2 ;;
    --repin-dir) [ $# -ge 2 ] || { echo "--repin-dir requires a value" >&2; exit 64; }; repin_dir="$2"; shift 2 ;;
    --last-inspected-date) [ $# -ge 2 ] || { echo "--last-inspected-date requires a value" >&2; exit 64; }; last_inspected_date="$2"; shift 2 ;;
    --out-root) [ $# -ge 2 ] || { echo "--out-root requires a value" >&2; exit 64; }; out_root="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || { echo "--python requires a value" >&2; exit 64; }; python="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
done

denominator_dir="${denominator_dir:-$repo_root/data/processed/2026-27/schedule-denominator-v1/2026-12-14}"
if [ -z "$python" ]; then
  if [ -x "$repo_root/.venv/bin/python" ]; then python="$repo_root/.venv/bin/python";
  else python="$(command -v python3)"; fi
fi
[ -x "$python" ] || { echo "python not executable: $python" >&2; exit 66; }
[ -f "$denominator_dir/schedule.parquet" ] || { echo "missing schedule.parquet: $denominator_dir" >&2; exit 66; }

stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
mode_tag="baseline"
if [ "$dry_run" = 1 ]; then mode_tag="dryrun";
elif [ -n "$repin_dir" ]; then mode_tag="enroll"; fi
freeze_dir="$out_root/${stamp}-${mode_tag}"

export PYTHONPATH="$repo_root/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1

args=(
  -m bil.models.apex.preregistration freeze
  --repo-root "$repo_root"
  --denominator-dir "$denominator_dir"
  --out-dir "$freeze_dir"
)
[ "$dry_run" = 1 ] && args+=(--dry-run)
[ -n "$repin_dir" ] && args+=(--repin-dir "$repin_dir")
[ -n "$last_inspected_date" ] && args+=(--last-inspected-date "$last_inspected_date")

echo "[apex-enroll-freeze] freezing into $freeze_dir"
"$python" "${args[@]}"

echo "[apex-enroll-freeze] verifying offline"
"$python" -m bil.models.apex.preregistration verify \
  --freeze-dir "$freeze_dir" \
  --repo-root "$repo_root"
