# Offline #678 recovery and #704 burn-in feasibility

**Decision on 2026-12-19 at 03:42 ET** — Keep #668 enrollment blocked. The
signed Dec 14 pin gives 114 regular games for Dec 16–30. At least 109
must have on-time seals with verified receipts. The first five deadlines
expired Dec 16 at 18:35 ET. Two more expired at 19:05 ET, exceeding the
five-miss allowance. By Dec 19, the 13, 3 and 12 games on Dec 16–18 had
all elapsed without seals. Even perfect coverage thereafter yields
**86/114 (75.44%)**. No repair can qualify this window.

## Rehearse without loading a job

Use a reviewed checkout containing this change. Run from its root with
Python 3.11+, Git, OpenSSL 3 and a populated offline uv cache. Compare the
archive with the approved revision before executing any code from it.
Stop if the revision, diff or expected interpreter differs.

```bash
set -euo pipefail
root="/Volumes/Mini SSD/code/basketball-intelligence-lab"
runtime="$HOME/Library/Application Support/Basketball Intelligence Lab/availability-170-daily/runtime"
plist="$HOME/Library/LaunchAgents/com.basketball-intelligence-lab.availability-170-daily.plist"
revision=b2d4e249e059c90c3231901e98faceb17bba6878
scratch="$(mktemp -d)"
plutil -p "$plist"
test "$(cat "$runtime/REVISION")" = "$revision"
git archive "$revision" src/bil | tar -x -C "$scratch"
diff -qr "$scratch/src/bil" "$runtime/src/bil"
shasum -a 256 "$plist" uv.lock
```

The installed plist points at the checkout environment. Diagnose it
without syncing it. On Dec 19 this returned **2** for missing NumPy.

```bash
probe=0
"$root/.venv/bin/python" -I -B scripts/m12_sealer_recovery.py --runtime "$runtime" --check || probe=$?
echo "Current interpreter check exited $probe"
test "$probe" = 0 || test "$probe" = 2
```

Build a separate disposable candidate and stop on any failure. The
command uses `uv sync --locked --offline --no-python-downloads --no-install-project`
with the pilot, rapm and availability extras. It copies dependencies into a
new directory outside Git and the archive, then checks the candidate.
`--check` alone diagnoses the invoking interpreter. Its lock hash identifies
the checkout and does not attest how a pre-existing environment was built.

```bash
python3 -I -B scripts/m12_sealer_recovery.py --runtime "$runtime" --prepare "$scratch/candidate"
candidate="$scratch/candidate/bin/python"
"$candidate" -I -B scripts/m12_sealer_recovery.py --runtime "$runtime" --check
PYTHONPATH="$runtime/src" "$candidate" -B -s -P -m bil.models.availability_170_daily verify \
  --output-root "/Volumes/Mini SSD/bil-m12v2-out/678/replay-dec14-r1" --date 2026-12-14
diff -qr "$scratch/src/bil" "$runtime/src/bil"
shasum -a 256 "$plist" uv.lock
```

Require `offline_imports_and_cli_ok`, the same revision, unchanged hashes
and an empty diff. This checks NumPy, DuckDB, pypdf and SciPy inside the
venv, the archived sealer and verifier, and both CLI help paths without
#55's PDF injection. Require **3/3** existing replay receipts verified,
each with `chain_ok` and `window_ok`. An empty verifier run can exit
successfully with zero receipts. These replay files never enter burn-in.

## Recompute the upper bound

Use the reviewed checkout for the diagnostic and the signed baseline
for the denominator. The diagnostic reads the current wall clock and
rebuilds #704 game bindings and receipt checks. It writes only to stdout.

```bash
PYTHONPATH="$PWD/src" "$candidate" -B -s -P -m bil.evaluation.m12_burnin_feasibility \
  --denominator-dir "$root/data/processed/2026-27/schedule-denominator-v1/2026-12-14" \
  --sealer-root "/Volumes/Mini SSD/bil-m12v2-out/678/sealed-live"
```

Exit 3 means unreachable, 2 means invalid inputs, and 0 only means the
upper bound still allows 95%. Only #704 can evaluate the actual gate.
The last eligible freeze instant is T−25 inclusive. Stale pending entries
and absent game directories become misses after that instant. An existing
bound seal awaiting its first receipt gets an optimistic allowance through
freeze + 24 hours, with no credit until verified. An on-time bound payload with
a token or positive verification but missing the full #704 check is unresolved.
The upper bound includes these cases, even when the token might be invalid.
Investigate the verifier and funnel before relying on them. The diagnostic assumes
perfect future coverage and makes no claim about future job or TSA uptime.

## Rollback and verification

The rehearsal changes no live configuration. Abandon an unsuccessful
candidate and retry with a new scratch path. Never point a job at scratch.

A live change requires separate approval. Preserve the old plist, hashes,
job state and runtime, prepare a persistent private environment in its final
location and repeat the offline checks. Compare the #55 PDF dependency version
with the locked pypdf version before any switch. Limit the reviewed change to the
interpreter and the archive-only Python path. Keep the existing cadence,
inputs, outputs and archive. The installer with `--install` replaces the
archive and is unsuitable for this dependency-only repair.

After an authorized switch, inspect the actual job arguments, exit status,
fresh funnel and stderr. Require a genuine future on-time seal and a fresh
#704 bound receipt verification. If those checks fail, stop the changed
job under the approved rollback procedure, restore the exact saved plist
and prior job state, verify hashes and report the failure to #668. Restoring
the broken interpreter restores the outage. Preserve every miss and all
evidence. Never backdate, change #44, override #704 or freeze an enrollment
on this evidence. A new window needs a separate prospective decision.
