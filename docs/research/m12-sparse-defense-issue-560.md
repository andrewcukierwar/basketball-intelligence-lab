# Steals, blocks and personal fouls with sparse-event uncertainty (#560, M12.5.4)

Parent #48. Implementation: `src/bil/models/m12_sparse_defense.py`
(`m12-sparse-defense-issue-560-v1`), tests `tests/test_m12_sparse_defense.py`.
Evidence class: **retrospective proxy development evidence** under
[m12-contract.md](m12-contract.md), extending the #557 scorer surface
([m12-player-lines-issue-557.md](m12-player-lines-issue-557.md)) to the three
sparse defensive counts. The #555 channel priors are imported from
[m12-events.md](m12-events.md); that module is not edited, and its defence
component is **not** adopted as a blanket replacement here either (see
Verdict).

**Verdict (falsification rule applied, per statistic).** Retain
**`neutral_309`** as the primary baseline for all three statistics: on the
frozen primary contrast (Gold-pooled, historical-proxy sample) it beats
`pooled_count` with its Monday-week MAE interval wholly below zero and both
log-score deltas positive, and it beats `exposure_adj` on MAE point estimate
everywhere (steals −0.0081 vs +0.0005 against pooled; blocks −0.0429 vs
−0.0364; personal fouls −0.0460 vs −0.0423). `exposure_adj` does beat the
`pooled_count` control clearly for blocks and personal fouls (paired intervals
below) and on log scores for steals, with conditional-sample MAE also below
zero for steals, but it never displaces neutral, so it is **not adopted as a
replacement**; it is the best non-neutral candidate and the fallback if the
neutral parent is unavailable. For steals the primary proxy MAE contrast
against pooled is +0.0005 [−0.0007, +0.0019] — inconclusive — so exposure
steals are explicitly *not* adopted over pooled on the primary sample either;
only its log-score and conditional contrasts favour it. `recent_per_minute`
wins blocks MAE outright (Gold pooled proxy 0.3908, the lowest of any arm)
while losing the Poisson log score catastrophically (−0.7842 vs −0.6532 for
exposure): for sparse counts a raw zero rate is MAE-attractive and
distribution-terrible, so the raw recent arm is not adopted for distribution
use. The NegBin-2 candidate improves proxy-sample log scores only marginally
over Poisson (≤ +0.005) and is mixed conditionally; with 70–78% of rows on
the Poisson fallback it is reported, not adopted as a blanket distribution.
These outputs **cannot establish off-ball defensive value**: they forecast
recorded box events, nothing more.

## Design

- **Pool, minutes, pace, samples (identical to #557).** Historical-proxy
  pool from `pregame_roles` (strictly earlier boxes only); frozen #39
  expected minutes, #309 conditional minutes and pace proxy, identical on
  every arm of a row. `conditional_on_playing`, `historical_proxy_all` and
  `eligible_roster` are never mixed (the scorer raises); no verified roster
  exists in the pins, so the eligible sample reports zero rows, unavailable.
- **Arms.** `pooled_count`: expanding strictly-earlier league per-36 (the
  falsification-retained baseline). `recent_per_minute`: last ten regular
  appearances strictly earlier, per-36, league fallback flagged per stat.
  `exposure_adj`: below. `neutral_309`: the direct `stl_per_36` /
  `blk_per_36` / `pf_per_36` Kalman columns (not `box_rates`, which returns
  pts/reb/ast/threes), clipped at zero, clock-flagged diagnostic-only on
  2021–22/2022–23 per set and per CSV row (parent trained through
  2023-07-01, as in #557).
- **Exposure inputs (box logs only; pilot loader not joined).** Opponent
  rates are trailing-expanding box-log rates (team `tov`/`fga`/`pfd` per
  team `poss` from the hash-verified `BOX_PINS` team logs), shrunk toward
  the expanding league rate with #555-style frozen pseudo-counts (250
  possessions), updated only after each whole date. Live turnovers are
  approximated as opponent box TOVs × the **frozen `tov_live_share` prior
  0.55** imported from `m12_events.CHANNELS` — an approximation, labelled as
  such in the module, evidence and CSV (`tov_live_share_frozen`); pilot
  steal-actor classification is not used. Opponent fouls drawn use the box
  `pfd` rate with the #555 prior 0.20 / pseudo 250 as frozen fallback scale.
  A player's historical faced exposures prorate opponent team totals by
  on-court time share `minutes / game_minutes` (team minutes / 5); no stint
  data is used. Missing exposure yields a `None` mean plus a fallback flag,
  never a zero.
  - **STL** = shrunk steals per opponent live-TOV faced (pseudo 25) ×
    expected opponent live TOVs faced, capped at that expectation (zero
    live-TOV exposure ⇒ zero mean).
    *Deviation from the lead's literal wording* ("per defensive possession ×
    expected live TOVs faced"): that product is dimensionally inconsistent
    (steals/def-poss ≈ 0.017 × live TOVs faced ≈ 5 would give ≈ 0.09 steals
    for a typical starter) and would make the cap meaningless; the
    BLK-parallel per-live-TOV-faced rate implemented here is the form that
    respects eligible opponent events. Recorded in the module docstring and
    the evidence config.
  - **BLK** = shrunk blocks per opponent FGA faced (pseudo 250) × expected
    opponent FGA faced, capped at that expectation. Opponent FGA is the
    primary blockable denominator; no 2PA sensitivity is run.
  - **PF** = shrunk fouls per defensive possession faced (pseudo 200) ×
    possessions faced × (opponent fouls-drawn-per-possession shrunk /
    league rate) — the #555 rate-kind combination — with PF means capped
    at 6.
- **Foul separation honesty.** Pilot play-by-play distinguishes committing
  player × foul type for pilot-covered games (foul-event label plus the
  PLAYER1_ID actor; `bil.features.pbp` also labels foul types with the
  committing team), but it is neither joined nor checked in this PR. The
  derived features-v2 foul table drops the committing player (it keeps
  `foul_type`, committing team and `drawn_player_id`), and the box `pf`
  definition is undocumented beyond the primitive source field. Box PF
  remains the scored target, treated strictly as the official
  personal-foul count; committed-type splits are out of scope for #560,
  not unavailable in principle, and no such split is claimed here.
- **Distributions.** Every arm mean is scored under Poisson (variance =
  mean; #557 floor 1e-6, floored predictions counted) and NegBin-2
  (variance = μ + μ²/r). `r` is estimated by method of moments from the
  player's strictly-prior last-ten window,
  `r = Σμᵢ² / Σ((xᵢ−μᵢ)² − μᵢ)`, clipped to frozen per-frequency-band
  ranges (sparse [1, 20], regular [0.5, 50]; zero/unknown bands and any
  unstable window — fewer than 5 games, zero means, no excess variance —
  fall back to Poisson). PF pmfs are censored at 6 under both
  distributions (mass ≥ 6 at 6; box PF maximum is 6 in every pinned season).
  Both distributions are reported for every cell: log scores, P(0), tail
  probability, and 50/80/95% inclusive-quantile interval coverage.
- **Subgroups.** Conditional-minutes bands (<10, 10–20, 20–30, 30+) ×
  trailing-frequency bands (zero: recent per-36 = 0; sparse: 0 < per-36 <
  2.0; regular: ≥ 2.0; unknown: no minutes exposure), per stat × arm, with
  n and null/unknown counts. Primary paired contrasts are Monday-week
  (10,000 draws, seed 535) deltas for `exposure_adj − pooled_count`, plus
  recent/neutral vs pooled and exposure vs recent in the evidence JSON.

## Coverage and fallbacks (2021–22 … 2025–26, regular season)

Candidate rows match #557 exactly (37,952 / 36,923 / 38,099 / 38,405 /
38,187 = 189,566); participated + omitted participants (580–664/season)
equals all positive-minute box rows every season; unknown actual
stl/blk/pf components: 0 in all seasons (the pinned snapshots are 100%
non-null for these columns). Eligible-roster rows with a verified basis: 0.
Fallbacks in the real run: exposure-null predictions 0 in every season
(history-rich expanding state always supplies exposures); recent-league and
denominator-sparse fallbacks on only 10 rows (all in 2022–23, players with
no usable prior window). Sparse exposure therefore never had to be exercised
at scale in the evidence run — the league-fallback path is instead covered
by deterministic unit fixtures. NegBin Poisson-fallback share (Gold pooled,
proxy): steals 73.2%, blocks 77.8%, personal fouls 75.3% of scored rows.

## Results: Gold-pooled and Silver MAE / count scores

| Set·sample | Stat | Pooled MAE | Recent MAE | Exposure MAE | Neutral MAE |
| --- | --- | ---: | ---: | ---: | ---: |
| Gold pooled proxy | steals | 0.5408 | 0.5450 | 0.5413 | **0.5327** |
| Gold pooled proxy | blocks | 0.4371 | **0.3908** | 0.4007 | 0.3942 |
| Gold pooled proxy | fouls | 0.9645 | 0.9268 | 0.9222 | **0.9184** |
| Gold pooled cond. | steals | 0.7092 | 0.7100 | 0.7056 | **0.6951** |
| Gold pooled cond. | blocks | 0.6015 | **0.5227** | 0.5414 | 0.5275 |
| Gold pooled cond. | fouls | 1.1134 | 1.0863 | 1.0651 | **1.0530** |
| Silver proxy | steals | 0.5736 | 0.5805 | 0.5721 | **0.5676** |
| Silver proxy | blocks | 0.4389 | **0.3883** | 0.4015 | 0.3995 |
| Silver proxy | fouls | 1.0076 | 0.9908 | 0.9807 | **0.9778** |

Poisson log scores (higher better; NegBin in the evidence JSON differs by
at most 0.009 in any scored arm cell). Gold pooled proxy: steals pooled −0.8895, recent
−0.9622, exposure −0.8819, neutral **−0.8725**; blocks −0.7111, −0.7842,
−0.6532, **−0.6403**; fouls −1.4318, −1.4293, −1.3946, **−1.3845**.
Conditional Gold pooled: steals −1.1381 / −1.2568 / −1.1252 / **−1.1124**;
blocks −0.9372 / −1.0580 / −0.8513 / **−0.8309**; fouls −1.6450 / −1.6799 /
−1.6095 / **−1.5942**. Silver follows the same ordering on both samples.

## Paired contrasts: exposure_adj − pooled_count (Monday-week 95%)

| Set·sample | Stat | ΔMAE | ΔPoisson | ΔNegBin |
| --- | --- | --- | --- | --- |
| Gold proxy | steals | +0.0005 [−0.0007, +0.0019] | +0.0075 [+0.0059, +0.0092] | +0.0074 [+0.0057, +0.0090] |
| Gold proxy | blocks | −0.0364 [−0.0382, −0.0347] | +0.0579 [+0.0550, +0.0608] | +0.0559 [+0.0531, +0.0587] |
| Gold proxy | fouls | −0.0423 [−0.0458, −0.0389] | +0.0373 [+0.0341, +0.0406] | +0.0351 [+0.0320, +0.0383] |
| Gold cond. | steals | −0.0035 [−0.0054, −0.0016] | +0.0129 [+0.0105, +0.0153] | +0.0125 [+0.0102, +0.0148] |
| Gold cond. | blocks | −0.0602 [−0.0624, −0.0580] | +0.0860 [+0.0822, +0.0898] | +0.0826 [+0.0789, +0.0862] |
| Gold cond. | fouls | −0.0483 [−0.0528, −0.0441] | +0.0355 [+0.0320, +0.0391] | +0.0338 [+0.0304, +0.0371] |
| Silver proxy | steals | −0.0015 [−0.0034, +0.0005] | +0.0108 [+0.0080, +0.0135] | +0.0103 [+0.0075, +0.0129] |
| Silver proxy | blocks | −0.0374 [−0.0392, −0.0356] | +0.0557 [+0.0521, +0.0595] | +0.0534 [+0.0500, +0.0568] |
| Silver proxy | fouls | −0.0270 [−0.0310, −0.0231] | +0.0295 [+0.0261, +0.0331] | +0.0280 [+0.0248, +0.0315] |

Exposure vs recent (same rows): exposure wins the log-score contrast
everywhere by wide margins (Gold proxy blocks ΔPoisson +0.1309) because the
shrunk rates almost never predict an exact zero; on MAE it beats recent for
steals (−0.0037 proxy) and fouls (−0.0047) but loses blocks (+0.0099). The
development folds (2021–22/2022–23, neutral diagnostic-only) show the same
exposure-vs-pooled pattern for blocks/fouls and a mixed steals picture
(2021–22 proxy −0.0013 spanning zero; 2022–23 −0.0048 [−0.0069, −0.0028]).

## Calibration (exposure_adj, Gold pooled)

| Sample·stat | Bias | Emp. P(0) | Pred P(0) P/NB | Emp. tail | Pred tail P/NB | Cov 50/80/95 P | Cov 50/80/95 NB |
| --- | ---: | ---: | --- | ---: | --- | --- | --- |
| Proxy steals | −0.006 | .678 | .658/.666 | .039 | .031/.034 | .863/.933/.974 | .864/.935/.976 |
| Proxy blocks | −0.004 | .784 | .763/.768 | .022 | .014/.016 | .889/.947/.979 | .888/.948/.980 |
| Proxy fouls | +0.021 | .480 | .425/.431 | .006 | .012/.013 | .723/.895/.964 | .729/.899/.965 |
| Cond. steals | −0.057 | .521 | .528/.539 | .058 | .042/.047 | .837/.929/.978 | .838/.932/.981 |
| Cond. blocks | −0.036 | .678 | .671/.678 | .033 | .020/.022 | .856/.943/.979 | .854/.945/.981 |
| Cond. fouls | −0.072 | .226 | .219/.228 | .009 | .015/.017 | .706/.914/.984 | .714/.918/.986 |

Honest readings: (1) inclusive quantile intervals on discrete low counts
over-cover at 50%/80% by construction (a [0,0] or [0,1] interval covers far
more than its nominal mass) — the 95% intervals are near-nominal;
(2) STL/BLK upper tails (≥3) are under-predicted by both distributions
(empirical ≈ 1.3–1.7× predicted) even under neutral; (3) PF foul-outs
(=6) are over-predicted ≈ 2× (0.6% empirical proxy vs 1.2–1.3% predicted)
because the censored Poisson/NB tail at μ ≈ 2–3 carries mass the official
scoring-line foul-out rate does not realise; (4) zero rates are close for
steals/blocks conditionally but PF proxy zeroes are under-predicted
(.480 empirical vs .425 Poisson). NegBin moves every one of these only
slightly toward empirical — it does not fix the tail shapes.

## Subgroups (conditional sample, Gold pooled; exposure − pooled MAE)

Gains concentrate where exposure has something to adjust: blocks for
regular-frequency players at 20–30 min (−0.353, n=1,341) and 30+ min
(−0.451, n=240), and zero-frequency blocks at 10–20 min (−0.091, n=3,008,
shrinkage pulling pooled-rate players down toward their own zero history
via the shrunk rate). Fouls gain most in the sparse-frequency high-minute
cells (30+ sparse −0.280, n=2,693; 20–30 sparse −0.151). Steals gains are
small and reverse in the largest high-minute cell (30+ sparse +0.032,
n=7,337) and the <10 regular cell (+0.045, n=630). One cell has n=1
(30+|zero steals) and is reported but meaningless. Full minute × frequency
cells for every set/sample/arm are in the evidence JSON.

## Export

`sparse-defense.csv.gz` (189,566 rows × 64 pregame-only columns; no
actuals): keys, eligibility basis, proxy play probability, minutes/pace,
trailing per-36 and frequency band per stat, NegBin `r` per stat (blank =
Poisson fallback), conditional/unconditional faced exposures (defensive
possessions, opponent live TOVs, opponent FGA, fouls-drawn adj), fallback
flags, `neutral_diagnostic_only`, `tov_live_share_frozen`, and conditional
+ unconditional means for all 4 arms × 3 stats. A post-run audit of the
export found zero STL/BLK cap violations and zero exposure-null means.

## Limitations

- Box PF is the official personal-foul count with an undocumented
  beyond-primitive definition, and it remains the scored target here.
  Committed foul-type splits are out of scope for #560, not unavailable in
  principle: pilot play-by-play (foul label + PLAYER1_ID actor)
  distinguishes committing player × foul type for pilot-covered games,
  but it is neither joined nor checked in this PR, and the derived
  features-v2 foul table drops the committing player. Nothing in these
  outputs separates committed foul types at the player level.
- Opponent live TOVs are a box-TOV × 0.55 approximation, not pilot
  steal-actor classification; the pilot loader was not joined, so pilot
  missingness (16–50 rejected team-games/season in #555, never admitted as
  0 there) does not enter this run at all — but equally, no pilot-confirmed
  live/dead split validates the 0.55 proxy on these folds beyond the #555
  frozen prior.
- Blocks are extremely sparse (≈ 0.45/game for a typical participant;
  78% zeroes proxy-sample): per-player rates rest on a handful of events,
  which is exactly why shrinkage dominates and why the raw recent arm wins
  MAE while failing as a distribution.
- Faced exposures prorate opponent totals by minutes share (no stints,
  matchups or lineup data); opponent rates are expanding-history shrunk
  rates (lag by construction, as in #555).
- Historical proxy pool only: nonappearance zeroes are a labelled scoring
  assumption, omitted participants are counted not forecast, and no
  eligible-roster estimate exists. All seasons are inspected retrospective
  development evidence.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_sparse_defense.py -q
python -m bil.models.m12_sparse_defense --data-root "$ROOT/data" \
  --output "$OUT/evidence.json" --forecasts-csv "$OUT/sparse-defense.csv.gz"
ruff check . && ruff format --check .
mypy src/bil/models/m12_sparse_defense.py
```

Reference run (2 threads, outputs outside the repo): evidence runtime
103.1 s in the JSON (116 s wall); skills-benchmark SHA-256
`b463cbece9928035db75d4622343fea77740510b1ad8591a08557258ed43158f`; every
`BOX_PINS` team log for 2018–2025 verified by SHA-256 before use, digests
recorded in the evidence JSON. Focused tests: 17 passed in
`tests/test_m12_sparse_defense.py`.
