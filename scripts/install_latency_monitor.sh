#!/usr/bin/env bash
# Stage the #255 metadata-only latency monitor for launchd. It NEVER loads or installs the job:
# it copies a pinned runtime and renders the plist into the runtime folder, then prints the
# launchctl commands for the maintainer or lead to run after review.
#
# usage: scripts/install_latency_monitor.sh [--commit REV] [--until YYYY-MM-DD] [--python PATH]
#   --commit  git revision whose monitor code is copied (default: HEAD). The runtime is a copy,
#             so later checkouts never change a running job.
#   --until   last UTC date to capture, inclusive (default: today + 13, so exactly 14 UTC dates,
#             as #214 §4 proposed). The job keeps firing hourly until it is booted out; runs
#             after this date return outside_capture_window without any request.
#   --python  interpreter (default: the #44 venv that the #55 job already uses; the monitor
#             needs only the standard library).
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
base="$HOME/Library/Application Support/Basketball Intelligence Lab"
runtime="$base/latency-255"
label="com.basketball-intelligence-lab.latency-monitor"
commit="HEAD"
until_date="$(date -u -v+13d +%Y-%m-%d)"
python="$base/box-shadow-44/.venv/bin/python"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --commit) commit="$2"; shift 2 ;;
    --until) until_date="$2"; shift 2 ;;
    --python) python="$2"; shift 2 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

[[ "$until_date" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || { echo "bad --until" >&2; exit 2; }
[[ -x "$python" ]] || { echo "python not found: $python" >&2; exit 2; }
rev="$(git -C "$repo" rev-parse --verify "$commit^{commit}")"

umask 077
mkdir -p "$runtime/runtime/src/bil" "$runtime/data"
for file in src/bil/__init__.py src/bil/latency_monitor.py; do
  git -C "$repo" show "$rev:$file" > "$runtime/runtime/$file"
done
printf '%s\n' "$rev" > "$runtime/runtime/REVISION"

sed -e "s|__RUNTIME__|$runtime|g" -e "s|__PYTHON__|$python|g" -e "s|__UNTIL__|$until_date|g" \
  "$repo/scripts/launchd/$label.plist" > "$runtime/$label.plist"
plutil -lint "$runtime/$label.plist"

# A dry run that makes no request: list the registered targets with the staged runtime.
PYTHONPATH="$runtime/runtime/src" "$python" -B -m bil.latency_monitor "$runtime/data" targets \
  > /dev/null

cat <<EOF
Staged $label at $rev (captures through $until_date UTC, inclusive).
The job keeps firing hourly until bootout; runs after $until_date are no-ops.
Runtime: $runtime
Nothing was installed or loaded. After review, the lead runs:

  cp "$runtime/$label.plist" ~/Library/LaunchAgents/
  launchctl bootstrap gui/\$(id -u) ~/Library/LaunchAgents/$label.plist

To stop it:  launchctl bootout gui/\$(id -u)/$label
Report:      PYTHONPATH="$runtime/runtime/src" "$python" -B -m bil.latency_monitor "$runtime/data" report --out REPORT.json
EOF
