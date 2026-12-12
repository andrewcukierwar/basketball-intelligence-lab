# Shooting luck in impact targets on the split ledgers (#547)

**[M12.3.2](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/547) · Parent [#48](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/48) · Module `bil.models.m12_luck` (`m12-luck-issue-547-v1`) · Contract [m12-contract.md](m12-contract.md)**

This experiment changes training targets only. It retests the xPM target
recommendation from [#349](m11-final-comparative-study.md) — FT/3P expectation
adjustment with a 25% two-point weight — after fixing the attempt-selection
problem in [#484](m12-data-remediation.md): rates here are estimated only
from admitted attempts on the #484 split ledgers, and every arm shares the
same possession keys and the same canonical exposures. The verdict under the
dev-only rule below (revised at lead review; the first commit's rule was
module-declared but never externally registered, correcting the earlier
"predeclared" wording) is to **retain raw targets** for #548. Gold/Silver
were already inspected and are reported descriptive-only.

**Evidence class.** Retrospective development replay on pinned historical
artifacts. `observed_date` equals `game_date` in the pins, so strictly-earlier
Eastern dates are a proxy, labelled `retrospective_proxy_development` on every
output. Outcomes for 2021–2025 were previously inspected; nothing here is a
prospective or holdout claim, and no live data was used.

## Design

Arms (points per possession; the solver scales by 100):

| Arm | Target |
| --- | --- |
| `raw` | control points |
| `ft3p` | raw + ΣFT(p̂−made) + 3·Σ3P(p̂−made) |
| `ft3p_2p25` | ft3p + 0.25·2·Σ2P(p̂−made) |
| `ft3p_2p50` | ft3p + 0.50·2·Σ2P(p̂−made) |
| `ft3p_stableest` (diagnostic) | like `ft3p`, but priors, shooter updates and recentering use stable-possession admitted attempts only; p̂ still predicted for **all** admitted attempts and the same training possessions adjusted |

**Rates.** p̂ preserves the historical xPM/LEBRON two-stage padding with the
frozen S7 pseudo-counts (FT 24.11, 3P 242.61, 2P 127.33): this season's
earlier admitted shooter attempts toward the shooter's prior-season admitted
rate, itself padded toward the prior-season admitted league rate. Unlike
xPM, no box-log counts enter anywhere. This-season counts require
`known_day = max(game_date, observed_date)` strictly before the attempt's
day (same-day games never contribute). Recentering mirrors xPM v3 with this
precise convention: the trailing window ends at E, the most recent earlier
regular-season daily row with E < D (**not** necessarily D−1 — playoff
attempts and attempts after a break reuse the last regular window, however
stale), spans daily rows in [E−29, E], needs ≥500 admitted attempts of the
class, and adds `(makes − Σ p̂_raw)/attempts`, clipped to [0.001, 0.999].
Mean recentered swing is small in every season (−0.13 to +0.08 points/100 for
FT3P; unrecentered drift reaches +1.27/100 in 2021–22, which is why the
level views below matter).

**Prior-season boundary (enforced, not assumed).** Complete prior-season
admitted pools are used only after verifying on the loaded inputs that
`max(prior-season admitted known_day) < min(target-season possession
known_day)`, failing closed otherwise (`check_season_boundary`). Verified
pairs: 2019-20 (2019-06-13 < 2019-10-22), 2020-21 (2020-10-11 < 2020-12-22),
2021-22 (2021-07-20 < 2021-10-19), 2022-23 (2022-06-16 < 2022-10-18),
2023-24 (2023-06-12 < 2023-10-24), 2024-25 (2024-06-17 < 2024-10-22),
2025-26 (2025-06-22 < 2025-10-21). 2018–19 supplies pools for 2019–20 targets
only and is never scored.

**Ownership/admission.** A made attempt follows its `control_possession`
credit in `score_ledger`; a miss follows its physical `possession_seq` in
`attempt_ledger`. Admitted requires that possession to be an eligible
`possession_segment` possession with matching offense team. Technical and
flagrant FTs and V3 team heaves are excluded from adjustment and from rate
pools and are audited. Possession boundaries come from the pinned pilot
parser (real FT ordinals, #555); no continuation is invented from the attempt
sequence, and each ordinary FT attempt is adjusted individually. Regular-season
admitted FTs were audited against the raw archives: every one has a known
ordinal (e.g. 2021–22: 28,256 final, 23,183 nonfinal, 0 unknown; all loaded
seasons likewise have zero unknown). Made attempts whose credited *stint*
differs from the physical stint (stopped-clock substitutions) number
9,055–12,232 per season; credited *possession* never differs from physical
in these pins. In spot checks, segment control points matched the
score ledger per possession and stable possessions matched the frozen
model rows. Comparing control points with admitted made attempts is a
separate check. The excess points and their treatment are detailed below.

**Exposure/solver.** One row per eligible possession on the full pool
(stable + mixed), canonical `possession_weight` segment shares — identical
across arms. Tens of thousands of segments per season have zero
exposure_ms (stopped clock; e.g. 47,794 in 2021–22, 55,195 in 2025–26),
most with zero weight and ~2.2k per season with zero exposure but positive
weight under the v1 equal-split fallback. That v1 exposure assumption is
audited, not changed. One fixed solver: sparse two-penalty RAPM, ridges
4000/8000, unit weights, expanding season-ahead fits on W2 rows (known_day
in the 730 days strictly before the eval season's first day; train n
454k–510k per fold). Scoring is on actual unadjusted future points.
Reported per arm: MSE, mean error, level-free MSE (MSE − bias²), and an
in-slice OLS-calibrated MSE that is diagnostic-only (fit on the scored slice;
it never decides). Paired contrasts use Monday–Sunday Eastern-week bootstrap
(10,000 draws, seed 535) with whole-game sensitivity on pooled slices. A
#484-style disposition-recentered view (training stable/mixed ×
regular/playoff group centers) is also reported as sensitivity.

**Choice rule for #548 (dev-only, revised).** A step is supported when, on
dev-pooled (2021–22 + 2022–23) regular-season full-pool possessions, its
ΔMSE < 0 with week-interval upper bound < 0 and its dev level-free delta is
also < 0. Gold/Silver deltas are carried in the evidence JSON as
`*_descriptive` fields only and never decide. If `ft3p` vs `raw` fails →
`raw`; else if the 25% 2P step fails → `ft3p` (w2=0); else `ft3p_2p25`,
unless the 50% step also beats 25% on dev → `ft3p_2p50`. The in-slice
calibrated MSE is diagnostic-only in every table/field and never decides.

## Reconciliation (admission vs recorded)

Per season (2019–20…2025–26), recorded → admitted: FG2 99.9%, FT 99.9%,
FG3 99.2–99.8%. Excluded ordinary attempts are mostly threes credited
outside the segment pool (~140–700/season) plus a handful of made attempts
without control credit and offense mismatches. Technical FTs
(1,097–1,525/season) and flagrant FTs (286–557/season) are always excluded;
2025–26 team heaves (1,140, no shooter) are excluded and never in
denominators. The selection effect that matters is *where* admitted attempts
sit: 44–49% of admitted FTs are on mixed-lineup possessions (vs ~12% of FG2
and ~10% of FG3), so stable-only rate estimation (the historical xPM pool)
misses roughly half the FT evidence — mainly stopped-clock attempts.
Shooter support is broad: median earlier this-season tries 68–88 (FT),
117–200 (FG2/FG3); attempts with no prior-season shooter history are
~9–10% (FT/FG2) and ~9% (FG3), falling back to the prior-season league rate
through the declared padding.

On the same mixed possessions, subtracting squared mean error changes
the `ft3p − raw` MSE difference from −5.04 to +0.84 in development and
from −19.95 to +1.07 in Silver. These comparisons hold both the fits and
the scored denominator fixed. Every arm has a mean error of −21 to −24
points per 100 on mixed possessions, so small shifts in prediction level
can materially change raw MSE.

**Points reconciliation and quarantine.** Admitted made points exceed segment
control points by 2 (2018–19), 1 (2019–20), 2 (2023–24) and 3 (2024–25), and by
0 in the other loaded seasons — e.g. two made FTs on one zero-control
possession in 2023–24 and one made 3P on a zero-control possession in
2024–25 (asserted in-loader and recomputed in the target build; excess must
match). Adjusting those makes would invent a negative swing for points never
counted in the target, so excess makes (in event order, beyond control
coverage) are quarantined at swing 0 — 1 FT in 2019–20, 2 FTs in 2023–24, 1 3P
in 2024–25 — while every possession stays in every denominator, and all arm
targets are asserted nonnegative. **Heaves:** `team_heave` is explicitly the
shooter-less V3 class (2025–26: 1,140 attempts, 1,140 shooter-missing, 0
shooter-present). Shooter-credited end-of-clock heaves have no distance field
in the split/pilot ledgers, so they are not identified and remain ordinary
fg3 attempts (consistent with box 3PA); they are never inferred from clock.

## Estimation-pool diagnostic (stable-only rates, fixed denominator)

`ft3p_stableest − ft3p` isolates rate estimation from the scored denominator:
same solver, same possessions/exposures/scored slices, only the estimation
pool changes (stable-only priors, shooter updates and recentering; predictions
for all admitted attempts). Dev is the deciding basis; Gold/Silver below are
descriptive (inspected).

Dev pooled, paired deltas with week intervals (raw MSE / mean-error /
level-free / in-slice-calibrated-diagnostic):

| Slice | stableest−ft3p raw ΔMSE [95%] | mean-error Δ [95%] | level-free Δ [95%] | calibrated Δ (in-slice only) |
| --- | --- | --- | --- | --- |
| regular full (479,781) | −1.63 [−2.66, −0.56] | +0.72 [+0.70, +0.74] | −0.02 [−0.18, +0.15] | −0.05 [−0.24, +0.16] |
| regular stable (418,731) | +3.10 [+2.08, +4.16] | +0.72 [+0.70, +0.74] | +0.04 [−0.13, +0.21] | +0.02 [−0.18, +0.22] |
| regular mixed (61,050) | −34.09 [−36.48, −31.59] | +0.72 [+0.70, +0.74] | −0.48 [−0.94, −0.04] | −0.71 [−1.28, −0.11] |

The estimation-pool effect is almost a pure level shift (+0.72 points/100
mean prediction, interval width ±0.02): raw-MSE deltas flip sign across
stable/mixed/full slices through the disposition-level interaction, while
level-free deltas are ≈0 on full/stable. Against raw on dev full,
stableest−raw is −1.63 raw MSE but +0.23 level-free [paired interval in the
v3 JSON], so neither estimation pool produces a level-free player-contrast
gain on dev. Descriptively, Gold pooled stableest−ft3p is −0.02 raw /
+0.41 level-free and Silver −1.93 raw / +0.12 level-free — same conclusion,
not deciding.

## Results (regular season, actual unadjusted points)

Δ is candidate − control in points²/100 possessions²; negative favours the
candidate. Arms shown: raw / ft3p MSE with biases.

| Slice (n) | raw MSE (bias) | ft3p MSE (bias) | ft3p−raw [week 95%] | 2p25−ft3p [week 95%] | 2p50−2p25 [week 95%] |
| --- | --- | --- | --- | --- | --- |
| dev 2021–22 (239,501) | 14022.53 (−0.45) | 14023.19 (−0.35) | +0.66 [−1.13, +2.38] | +1.03 [+0.55, +1.54] | +1.48 [+1.00, +1.99] |
| dev 2022–23 (240,280) | 13957.72 (−2.68) | 13957.06 (−2.61) | −0.66 [−1.96, +0.61] | +1.14 [+0.77, +1.48] | +1.67 [+1.30, +2.01] |
| dev pooled (479,781) | 13990.07 (−1.57) | 13990.07 (−1.48) | −0.00 [−1.11, +1.10] | +1.09 [+0.78, +1.40] | +1.57 [+1.26, +1.89] |
| Gold 2023–24 (240,310) | 14062.98 (−1.53) | 14064.99 (−1.57) | +2.01 [+0.40, +3.56] | +1.00 [+0.53, +1.51] | +1.55 [+1.08, +2.06] |
| Gold 2024–25 (238,656) | 14263.20 (+0.14) | 14264.13 (+0.23) | +0.93 [−0.80, +2.59] | +0.94 [+0.54, +1.34] | +1.45 [+1.05, +1.84] |
| Gold pooled (478,966) | 14162.74 (−0.70) | 14164.21 (−0.67) | +1.47 [+0.26, +2.63] | +0.97 [+0.67, +1.29] | +1.50 [+1.20, +1.82] |
| Silver 2025–26 (243,414) | 14168.92 (−1.91) | 14168.05 (−1.50) | −0.87 [−2.76, +0.97] | +1.17 [+0.81, +1.53] | +1.60 [+1.23, +1.96] |

Whole-game sensitivity agrees on the pooled slices (Gold ft3p−raw
[+0.37, +2.56]; dev ft3p−raw [−1.15, +1.17]). Level-free deltas have the same
signs wherever it matters (Gold pooled ft3p−raw +1.51; every 2P step
+0.9 to +1.8 in every fold), and the disposition-recentered view agrees
(dev +0.21, Gold +1.36 [week lower bound +0.13], Silver −0.25 for ft3p−raw;
2P25−ft3p ≈ +0.9 to +1.1 everywhere). All four paired deltas now carry week
(and pooled whole-game) intervals recomputed from cluster sufficient
statistics per resample. Dev ft3p−raw: mean-error +0.08 [+0.05, +0.12],
level-free +0.25 [−0.85, +1.35], in-slice calibrated −0.17 [−1.29, +0.97].
**Calibration does not preserve ordering:** it is in-slice, slope-scale
sensitive, and reverses in Gold 2024–25, where ft3p raw ΔMSE is +0.93
[−0.80, +2.59] but its in-slice calibrated delta is −0.16 [−2.21, +1.87]
(slopes: raw 1.119 vs ft3p 1.333 — the rescaling, not player contrasts,
flips the sign; Gold pooled calibrated delta is +0.47 [−0.83, +1.75]).
No ordering claim is made from calibrated values, and they never decide.

Stable/mixed/playoff slices (level-free ft3p−raw): dev pooled stable +0.47,
mixed +0.84, playoffs −0.18; Gold pooled stable +1.33, mixed +2.96, playoffs
+5.43; Silver stable +0.69, mixed +1.07, playoffs −6.84 (n=16,135, the only
materially negative level-free slice, in the smallest and development-exposed
fold). No slice supports the 2P step (its level-free delta is positive in
every regular-season slice).

## Decision for #548

Applying the dev-only rule: `ft3p` vs `raw` fails on dev (raw ΔMSE −0.00
with week interval [−1.11, +1.10] crossing zero, level-free +0.25), so the
choice is **`raw`** — #548 should train on unadjusted control points, with
no FT/3P expectation adjustment and no 2P luck weight, under this
season-ahead full-pool protocol. The 2P steps also fail on dev (each 25%
step worsens MSE by ≈+1.0/+1.6 with intervals wholly above zero), so
w2=0.25 and w2=0.50 are both rejected here. Gold (ft3p−raw +1.47 raw,
+1.51 level-free) and Silver (−0.87 raw, +0.54 level-free) are inspected
and descriptive only — they agree with, but do not decide, the choice.
The stable-only diagnostic likewise produces no dev level-free gain under
either estimation pool. This does not refute xPM under its own protocol
(stable model rows, in-season refresh, stacked heads); it shows the
adjustment does not survive the #484 pool/exposure correction under a fixed
season-ahead solver. If #548 changes the solver protocol, the target
question must be retested there rather than inherited.

## Limitations

Season-ahead static fits (no in-season refresh, unlike xPM's rolling stack);
canonical clock weights give stopped-clock segments zero weight, so FT shooters
in those segments receive no exposure from that possession; retrospective
date proxy (observed = played); prior pools are complete-season aggregates
gated by the verified boundary ordering above, not per-date box snapshots;
playoff slices are small; the in-slice calibrated view is descriptive only,
slope-scale sensitive and ordering-reversing (see Results); shooter-credited
player heaves are not separately identified (no distance in the split
ledgers — only the shooter-less `team_heave` class is distinguished).

## Reproduction

```sh
export ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m bil.models.m12_luck \
  --data-root "$ROOT/data" \
  --split-root "$ROOT/data/processed/stint-split-v1-reviewed" \
  --output /path/outside/repo/evidence.json   # must not exist; 10,000 week draws, seed 535
```

Reference runs (all preserved): v1
`/private/var/folders/3v/1hxvmw1s3_sdqzk17lv2bmgc0000gn/T/opencode/m12547/evidence.json`
(SHA-256 `49d7d98a…f249a`, four-arm run); v2 `evidence-v2.json` in the same
directory (adds the stable-estimation diagnostic); v3 `evidence-v3.json`
(SHA-256 `884024f9ca36aaf896ab5f0c285e3879ecc7b470c7596ad9b2e6204433dcc642`,
adds quarantine/reconciliation, all-metric paired intervals, heave audit and
`module_sha256` `40752ca3…d0f6` in the JSON; ~91 s, peak RSS ≈ 2.8 GiB).
Original-arm deltas reproduce across runs up to quarantine (≤3 points/season;
e.g. Gold ft3p−raw +1.4696 in v3 vs +1.4694 in v1). Hash verification is
explicit: each split season's four parquet outputs are checked against its
manifest, the manifest's pilot/row pins against `season_sources()`, and the
canonical pilot/row tables against their pinned manifests before any read is
trusted. The v3 digest above identifies the original research run.
Since #589 the loader also refuses a manifest that omits any of the four
required hashes, and the CLI creates its output exclusively.
Tests: `python -m pytest tests/test_m12_luck.py -q` (26 tests,
synthetic hand-computed rates, ownership, FT ordinals, boundary enforcement,
recenter convention, stable-only estimation mask, quarantine, design/fit,
all-metric paired intervals and the dev-only #548 rule).
