# #486 preregistered holdout replay results (2023-24/2024-25, issue #630)

Evidence tier: **feature-unexposed / study-exposed** (per the frozen
preregistration). Protocol: `docs/research/m12-486-holdout-preregistration.md`;
anchor: `issue-249-shrinkage-v3-holdout` (see
`m12-486-anchor-v3-registration.md`). Evidence JSON (outside the repo):
`/tmp/holdout-630-corrected.json`, SHA-256
`f288d345f2232ebcc5b783d09c3363e36c6a170f073b297ee9d60e56fb8aacd0`
(corrected run; see the deviation note). Replay runtime 13.4 s. Grids,
arms and gates were not changed after the preregistration; the
preregistered-constants test (`tests/test_matchup_v2_anchor_ext.py`,
pseudo {500,1500,2500}, alpha {30,100,300}, league/residual pseudo 50,
365-day window, frozen arm definitions) was green before the replay ran.

## Headline (pooled 2023+2024, chronological head for K0)

Court deltas are MSE (arm − box) with game-clustered 95% intervals;
K0 deltas are defense RMSE (arm − box) with player-clustered 95% intervals.
Base court MSE 1.427228 (regular, n=418479) / 1.416373 (playoffs, n=26725);
base K0 RMSE 1.0917 (n=930 scored player-seasons with minutes data).

| Arm | Court regular Δ [CI] | Court playoffs Δ [CI] | K0 overall Δ [CI] | K0 <15 Δ [CI] | K0 15-25 Δ | K0 ≥25 Δ | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| shooting_conversion | −0.000266 [−0.000347, −0.000189] | −0.000301 [−0.000596, −0.000022] | −0.0041 [−0.0113, +0.0036] | +0.0050 [−0.0005, +0.0136] | +0.0042 | −0.0180 | not_supported |
| playmaking | −0.000182 [−0.000227, −0.000137] | −0.000404 [−0.000645, −0.000169] | −0.0020 [−0.0056, +0.0013] | −0.0030 [−0.0080, −0.0001] | −0.0033 | −0.0010 | not_supported |
| full | −0.000454 [−0.000581, −0.000325] | −0.001204 [−0.002035, −0.000377] | −0.0138 [−0.0285, +0.0002] | +0.0007 [−0.0095, +0.0118] | −0.0157 | −0.0283 | not_supported |

Frozen gates, applied mechanically (`matchup_v2_holdout.gate_decision`):

| Gate | shooting_conversion | playmaking | full |
| --- | --- | --- | --- |
| 1. regular court CI < 0 | pass | pass | pass |
| 2. playoff court CI < 0 | pass | pass | pass |
| 3. chronological K0 overall CI < 0 | **fail** (+0.0036) | **fail** (+0.0013) | **fail** (+0.0002) |
| 4. chronological K0 <15 upper ≤ +0.05 | pass (+0.0136) | pass (−0.0001) | pass (+0.0118) |
| **Verdict** | **not_supported** | **not_supported** | **not_supported** |

No arm is promoted. The court-tuned head (reported for comparability only;
it cannot support promotion) gives pooled K0 overall deltas of +0.0177
[−0.0017, +0.0389] (shooting), +0.0022 [−0.0095, +0.0139] (playmaking) and
+0.0144 [−0.0120, +0.0421] (full), with <15 upper bounds +0.0511, +0.0470
and +0.1004 respectively.

Per-season court intervals cross zero for playoffs in each single season
for most arms (2023 shooting upper +0.00029, 2023 full upper +0.00058);
the pooled playoff gates pass. Per-season chronological K0 overall:
2023 shooting +0.0035, playmaking −0.0017, full −0.0071; 2024 shooting
−0.0123, playmaking −0.0023, full −0.0210 — all intervals cross zero.

Tuning inside training only: court head selected pseudo/alpha
2023: shooting 2500/30, playmaking 2500/30, full 1500/30; 2024: shooting
2500/30, playmaking 2500/30, full 1500/30. Chronological opening head
tuned on 3 prior panels for fold 2023 (2019-2022) and 4 for fold 2024
(+2023); all three arms selected the chronological method both folds
(no box-only fallback).

## Deviation recorded (run 1 → corrected run)

The first replay (`/tmp/holdout-630-run1-unseeded.json`) initialized the
opening-history empty, so `opening_correction` returned box-only for both
folds (fewer than two prior panels) and every chronological K0 delta was
exactly 0 — gates 3/4 were trivial constants, not the preregistered test.
The preregistration expands over *completed prior opening panels* for
seasons closing before the fold's opening day, so the corrected run seeds
2019-2022 panels as training history only (they are never scored as
holdout). This is a builder fix, not tuning: arms, grids, pseudo-counts,
windows and gates are byte-identical between runs, and the court and
court-tuned numbers are exactly identical across runs (verified). The
correction did not change any verdict — gate 3 still fails for every arm,
full missing by +0.0002 — but the corrected intervals are the meaningful
test of the frozen chronological head. No further rerun follows; a
different history reading would be a new protocol, not a fix.

## Falsification statement

Under the frozen preregistration, none of shooting_conversion,
playmaking or full is supported on the 2023-25 holdout. The court-side
gains replicate (both pooled court intervals below zero for every arm),
but the opening-day K0 gain does not clear its interval gate on either
season pooled. Promotion is withheld for all arms; the box prior remains
the retained opening-day model for this cohort. Any future arm must be
preregistered separately — this holdout is now study-exposed for the
correction arms as well.
