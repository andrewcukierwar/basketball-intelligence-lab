# Referee partial-pooling effects on fouls and free throws (#564)

**Headline verdict** — the frozen *retrospective* falsification gate **passes** for both
primary channels: in gold_pooled (2023–24 + 2024–25) the week-cluster 95% intervals for
paired ΔMAE and paired ΔNLL (crew-aware minus crew-blind) lie strictly below zero, and
the per-fold ΔMAE point signs are negative in all four gate folds. The measured effect
is nevertheless tiny (≈0.2–0.3% of blind MAE), it is absent-to-null in the silver
2025–26 fold, and the target crew is **postgame information**. This is an upper-bound
retrospective association only: it does not establish pregame utility or referee bias,
and with zero witnessed pregame receipts the operational forecast remains the
crew-blind baseline (`operational_decision="retain_crew_blind_untimely"`; the
witnessed-pregame segment scored **0 games**). Placebo
(within-date crew permutation) and negative controls (tov_rate, ft_conversion) are null,
which supports a persistent official-level foul-rate association in prior games rather
than a mechanical artifact of the multiplier — subject to the leakage-laundering and
confounding caveats in §5–§6, which cannot be separated offline.

## 1. Frozen design

- Module: `bil.models.m12_referee` (imports `bil.models.m12_events` internals;
  `m12_events.py` is unmodified). Blind forecast = frozen #555 `candidate_rate`
  (not the team-only control). Aware = blind × crew multiplier, symmetric for both teams.
- Game-level exposure **once per game** (crews are shared): for each official, both-teams
  events/denominators over strictly-earlier `game_date` games (whole-date batch rule).
  `E_i`, `D_i` per channel; league rate `L` = strictly-prior pooled game-level rate.
- Shrinkage `r_i = (E_i + k·L)/(D_i + k)`, primary **k=2500** FGA-equivalent
  (≈14 games), sensitivity k ∈ {250, 10000}. Sample floor: ≥10 prior games or the
  official contributes nothing; no passing member ⇒ multiplier exactly 1.0.
- Crew aggregation (primary): geometric mean of `r_i/L`; arithmetic mean and median
  carried as sensitivities. Multipliers clipped to the declared guardrail **[0.75, 1.33]**.
- Channels: primary `shooting_foul_trips_per_fga` (prior 0.110) and `ftr_ordinary` (0.240);
  secondary `fouls_drawn_per_possession` (0.200) and `ft_rate` (box FTA/FGA — includes
  technical/flagrant dilution, flagged as such); negative controls `tov_rate`,
  `ft_conversion`. **No margin/total claims** — unsupported in `m12_events`, out of scope.
- Scoring: #555 folds (2021–22, 2022–23, gold 2023–24, gold 2024–25, silver 2025–26
  secondary, **gold_pooled primary**). Paired ΔMAE + ΔPoisson-NLL (binomial log loss for
  the probability negative controls), Monday–Sunday week-cluster 95% CI primary
  (seed 535, 10,000 draws), whole-game cluster sensitivity. 2020–21 = burn-in exposure.
- Labels: `time_basis="retrospective_observed_date_proxy"` everywhere on the postgame
  path. Crew state carries across seasons (season-reset sensitivity in §4).
- Gate (predeclared, two layers): the *statistical* gate (`retrospective_gate_passed`)
  requires gold_pooled week CIs for **both** ΔMAE and ΔNLL to exclude 0 below **and**
  per-fold ΔMAE signs stable (negative) across 2021–22, 2022–23, gold 2023–24,
  gold 2024–25, for every primary channel. The *operational* decision is separate:
  `operational_decision="crew_aware"` only on pregame-basis evidence with ≥1 witnessed
  pregame game; observed-basis (postgame) evidence is untimely by construction and
  always yields `"retain_crew_blind_untimely"`, whatever the statistical gate says.

## 2. Primary results

### gold_pooled (primary), all scored channels

| channel | rows | ΔMAE | week CI95 | ΔNLL/trial | week CI95 (NLL) | fallback | mean\|m−1\| |
| --- | ---: | ---: | --- | ---: | --- | ---: | ---: |
| fouls_drawn_per_possession | 4507 | -0.000222 | [-0.000315, -0.000130] | -0.000056 | [-0.000076, -0.000035] | 0.0% | 0.0105 |
| ft_conversion | 4506 | +0.000031 | [-0.000038, +0.000105] | +0.000034 | [-0.000002, +0.000084] | 0.0% | 0.0022 |
| ft_rate | 4507 | -0.000196 | [-0.000316, -0.000075] | -0.000072 | [-0.000110, -0.000029] | 0.0% | 0.0140 |
| ftr_ordinary | 4507 | -0.000178 | [-0.000292, -0.000066] | -0.000065 | [-0.000102, -0.000021] | 0.0% | 0.0138 |
| shooting_foul_trips_per_fga | 4507 | -0.000070 | [-0.000125, -0.000016] | -0.000029 | [-0.000050, -0.000006] | 0.0% | 0.0146 |
| tov_rate | 4507 | -0.000002 | [-0.000047, +0.000044] | -0.000002 | [-0.000017, +0.000014] | 0.0% | 0.0077 |

Whole-game-cluster CIs agree (gold_pooled ΔMAE: shooting_foul_trips [-0.000128, -0.000011], ftr_ordinary [-0.000305, -0.000050]).

### Primary channels by fold (ΔMAE, week CI95)

| fold | shooting_foul_trips_per_fga | week CI95 | ftr_ordinary | week CI95 |
| --- | ---: | --- | ---: | --- |
| fold_2021_22 | -0.000221 | [-0.000318, -0.000117] | -0.000503 | [-0.000740, -0.000268] |
| fold_2022_23 | -0.000096 | [-0.000178, -0.000025] | -0.000311 | [-0.000505, -0.000139] |
| gold_2023_24 | -0.000039 | [-0.000114, +0.000039] | -0.000147 | [-0.000297, +0.000021] |
| gold_2024_25 | -0.000101 | [-0.000181, -0.000028] | -0.000211 | [-0.000382, -0.000061] |
| silver_2025_26 | -0.000006 | [-0.000084, +0.000070] | +0.000040 | [-0.000130, +0.000217] |
| gold_pooled | -0.000070 | [-0.000125, -0.000016] | -0.000178 | [-0.000292, -0.000066] |

Reading: the retrospective association is present in every gold-era fold and strongest
in 2021–22 (ftr_ordinary ΔMAE −0.000503), decaying in gold 2023–24 (CI includes 0 in that
single fold), and **null in silver 2025–26** (ftr_ordinary point estimate +0.000040). The
gold_pooled gate passes on the pooled gold folds with stable negative signs; the silver
fold is a secondary tier and does not gate, but its null result is a material caveat —
the most recent season shows no retrospective gain.

### Secondary and negative-control channels by fold (ΔMAE)

| fold | fouls_drawn_per_possession | ft_rate | tov_rate (neg.) | ft_conversion (neg.) |
| --- | ---: | ---: | ---: | ---: |
| fold_2021_22 | -0.000333 | -0.000560 | +0.000029 | +0.000066 |
| fold_2022_23 | -0.000284 | -0.000287 | +0.000028 | -0.000019 |
| gold_2023_24 | -0.000264 | -0.000161 | +0.000013 | +0.000055 |
| gold_2024_25 | -0.000180 | -0.000232 | -0.000017 | +0.000006 |
| silver_2025_26 | -0.000046 | +0.000012 | -0.000001 | -0.000013 |
| gold_pooled | -0.000222 | -0.000196 | -0.000002 | +0.000031 |

Secondary foul channels move with the primaries (gold_pooled fouls_drawn ΔMAE -0.000222, ft_rate -0.000196; both week CIs exclude 0). Negative controls are null: gold_pooled tov_rate ΔMAE -0.000002 (CI includes 0) and ft_conversion +0.000031 (CI includes 0) — the foul-specific multipliers for those channels are near 1 (mean |m−1| ≤ 0.008), as a placebo channel should be.

## 3. Coverage accounting

CDN archives streamed per season (column-filtered `gameId`/`officialId`; rows never
materialized). `other_count` = 2-ID games (status per `ObservedOfficialSet`).

| season start | rows scanned | games | positive-ID events | distinct IDs | 3-ID | other | anomaly >10M games |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2020 | 605198 | 1080 | 59294 | 79 | 1070 | 10 | 0 |
| 2021 | 691875 | 1230 | 68328 | 84 | 1222 | 8 | 0 |
| 2022 | 679732 | 1230 | 69028 | 83 | 1227 | 3 | 0 |
| 2023 | 674937 | 1230 | 64213 | 81 | 1229 | 1 | 0 |
| 2024 | 686008 | 1230 | 63331 | 80 | 1229 | 1 | 2 |
| 2025 | 708268 | 1230 | 66403 | 84 | 1230 | 0 | 1 |

Fold coverage (admitted games; every scored fold game carries observed IDs — the CDN
regular files cover all scheduled games with ≥2 IDs per #563):

| fold | games | with IDs | exactly-3-ID share (of with-IDs) | flagged games | flags |
| --- | ---: | ---: | ---: | ---: | --- |
| fold_2021_22 | 1179 | 1179 | 99.3% | 8 | {'two_ids': 8} |
| fold_2022_23 | 1177 | 1177 | 99.7% | 3 | {'two_ids': 3} |
| gold_2023_24 | 1176 | 1176 | 99.9% | 1 | {'two_ids': 1} |
| gold_2024_25 | 1127 | 1127 | 99.9% | 3 | {'anomaly_id_gt_10m': 2, 'two_ids': 1} |
| gold_pooled | 2303 | 2303 | 99.9% | 4 | {'anomaly_id_gt_10m': 2, 'two_ids': 2} |
| silver_2025_26 | 1150 | 1150 | 100.0% | 1 | {'anomaly_id_gt_10m': 1} |

Gold pooled scored rows per primary channel: 4507 team-games over 2303 games; excluded for missing/zero actual: 0. Fallback share (no floor-passing
member) is 0.0% in every fold — by the gold folds every crew has ≥1 official with ≥10 prior
games (mean passing members ≈2.99 of 3). Mean |multiplier−1| is ≈0.014–0.015 for the foul
channels: the shrinkage (k=2500 against a typical official denominator of a few thousand
FGA after the floor binds) compresses crew ratios to within roughly ±3%, well inside the
[0.75, 1.33] clip guardrail.

## 4. Sensitivity (gold_pooled, ΔMAE)

| config | shooting_foul_trips_per_fga | ftr_ordinary | fouls_drawn_per_possession | ft_rate |
| --- | ---: | ---: | ---: | ---: |
| primary (k=2500, geometric) | -0.000070 | -0.000178 | -0.000222 | -0.000196 |
| k=250 | -0.000074 | -0.000184 | -0.000236 | -0.000206 |
| k=10000 | -0.000059 | -0.000156 | -0.000191 | -0.000166 |
| arithmetic mean | -0.000065 | -0.000169 | -0.000216 | -0.000184 |
| median | -0.000087 | -0.000224 | -0.000187 | -0.000224 |
| exclude flagged games (scoring) | -0.000070 | -0.000182 | -0.000222 | -0.000199 |
| exclude flagged (exposure) | -0.000068 | -0.000175 | -0.000221 | -0.000190 |
| season-reset exposure | -0.000081 | -0.000208 | -0.000219 | -0.000234 |

**Placebo** (crew sets permuted within game_date, seed 564; gold_pooled ΔMAE): shooting_foul_trips -0.000008 (week CI [-0.000035, +0.000020]), ftr_ordinary -0.000016 (week CI [-0.000080, +0.000046]), tov_rate +0.000044, ft_conversion +0.000044. The placebo is null for the primary channels — roughly an order of magnitude smaller than
the real-crew deltas — so the association is tied to the actual crews, not to the mere
act of applying a date-varying multiplier. Every sensitivity above preserves the sign
and approximate magnitude of the primary deltas; no configuration flips a primary channel.

## 5. Pregame segment: 0 receipts (not imputed)

Per #563 the assignment source fails the rights/timing/identity gates and the pinned data
contains **zero** captured pregame receipts in every era. `build_pregame_multipliers`
accepts only `AssignmentRecord` receipts through `lookup_pregame_crew` (passing an
`ObservedOfficialSet` raises `TypeError` — tested); with the default empty receipt set
every game resolves to `missing_crew`, every multiplier is exactly 1.0, and the aware rate
equals the crew-blind candidate exactly. Over the 7,230 games in this run the pregame
builder produced 0 non-unit multipliers. `coverage_report` over proxy 19:00-Eastern tips
derived from `game_date` gives, for every era (2021–2026 season-end) × lead (24h/1h/30m):
scheduled = all games in era, assigned = 0, missing_crew = scheduled. The witnessed-pregame
segment is therefore reported as **empty (0 games)** and never imputed from observed IDs.

## 6. Leakage-laundering warning and confounding

**Leakage laundering.** The target game's crew is known here only from the final feed
(`officialId` credited on that game's foul/turnover/violation events). Using strictly-
earlier exposure prevents *future-game* leakage, but it does not make this a pregame
forecast: presenting the postgame crew as if known at the origin would launder postgame
information into a pregame claim. Two selection effects further inflate any retrospective
reading and cannot be separated offline: (i) an official is in the observed set only if
credited on ≥1 such event (≈10.7% of 2025–26 events carry an ID), so membership of the
*target* crew is itself partly a function of the target game's event volume; (ii) prior-
game exposure inherits the same crediting selection. The within-date placebo null shows
the effect needs the true crew identities, but both a genuine persistent propensity and
target-game crediting selection predict exactly that pattern.

**Confounding.** Officials are not assigned at random: marquee/high-leverage games draw
specific crews, and late-game intentional fouls inflate shooting-foul trips for reasons
unrelated to an official's baseline propensity. Team/style/venue controls enter only
through the frozen #555 candidate (shrunk offence/defence rates around the league rate);
schedule strength beyond opponent rate, rest, and matchup-specific foul profiles are not
separately controlled. Identity is unresolved for every official (no pinned name
crosswalk; >10M IDs such as `11629177`/`196295108` flagged, never rejected or renamed),
2-ID and 4-ID games are flagged rather than interpreted, and Bentes parquet carriers are
null before 2025–26 (CDN archives used; Bentes pilot event tables are not used for officials).

## 7. What a future pregame test needs (#563 §5)

1. Pass the #563 §2 audit (rights, retention, precise publication timestamps, verified
   ID crosswalk, unique schedule binding) — currently failed on every gate.
2. Manual ≥14-day capture pilot with immutable per-capture receipts (SHA-256, observed
   clocks, revision-preserving substitution notices); build `AssignmentRecord`s only
   through `bil.data.official_assignments`.
3. Measure `coverage_report` tip-lead visibility and agree promotion thresholds *before*
   inspecting outcomes; only then re-run this module's pregame builder, whose lookup
   already fails closed to the crew-blind candidate on any missing/incomplete crew.
4. Reconcile witnessed pregame crews against observed sets postgame (`reconcile_after_game`)
   to quantify substitution/crediting-selection effects before claiming utility.

Until then: **retain the crew-blind baseline for forecasting**. The retrospective
association reported here is evidence that persistent official-level foul-rate differences
exist in the final feeds; it is not deployable pregame information.

## 8. Reproduction

```
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/m12_referee_evidence.py \
    --data-root "$ROOT/data" --output /tmp/m12564/evidence.json
```

Evidence run: 237s total (season load 211s, CDN streaming 17s, scoring 9s), refuse-overwrite JSON outside the repo. CDN archive pins (snapshot.json SHA-256 per artifact, verified against the archive file):

| season start | archive | pinned SHA-256 |
| --- | --- | --- |
| 2020 | raw/2020-21/issue-25-evidence-v1/cdnnba_2020.tar.xz | e45e1b4a70a33ce93525c58f04362b6c275f7e514789772d4a8360f22a13f4f2 |
| 2021 | raw/2021-22/issue-25-evidence-v1/cdnnba_2021.tar.xz | 0c116aff50b829de70902023f108ee78c0f44bec569521ebf1fa292e01bda28f |
| 2022 | raw/2022-23/issue-5-evidence-v1/cdnnba_2022.tar.xz | de895e3474365fc14b028f514eb0f8c9c1503b95d3f1a5aef5a408305ddfb41f |
| 2023 | raw/2023-24/issue-52-evidence-v1/cdnnba_2023.tar.xz | 33d49fefc809f73d5d6cbad6d1d6690e0df6c89fe2b5a4d814ecc9ea4df6101b |
| 2024 | raw/2024-25/issue-52-evidence-v1/cdnnba_2024.tar.xz | 35a82e6b29821adb22b8474dea8c51e08847d8e00690d1d5ffde7d000e0087d1 |
| 2025 | raw/2025-26/issue-133-r3-v1/cdnnba_2025.tar.xz | a5d1bed30778430816b755676649cb2e3690ea62df5d96f4d9d6e9a8b8839339 |

## Appendix: every fold × channel, primary configuration (ΔMAE, week CI95)

| fold | channel | ΔMAE | week CI95 | ΔNLL/trial |
| --- | --- | ---: | --- | ---: |
| fold_2021_22 | fouls_drawn_per_possession | -0.000333 | [-0.000468, -0.000204] | -0.000078 |
| fold_2021_22 | ft_conversion | +0.000066 | [-0.000044, +0.000184] | +0.000029 |
| fold_2021_22 | ft_rate | -0.000560 | [-0.000790, -0.000322] | -0.000193 |
| fold_2021_22 | ftr_ordinary | -0.000503 | [-0.000740, -0.000268] | -0.000173 |
| fold_2021_22 | shooting_foul_trips_per_fga | -0.000221 | [-0.000318, -0.000117] | -0.000079 |
| fold_2021_22 | tov_rate | +0.000029 | [-0.000046, +0.000101] | +0.000003 |
| fold_2022_23 | fouls_drawn_per_possession | -0.000284 | [-0.000415, -0.000148] | -0.000074 |
| fold_2022_23 | ft_conversion | -0.000019 | [-0.000150, +0.000105] | -0.000015 |
| fold_2022_23 | ft_rate | -0.000287 | [-0.000468, -0.000115] | -0.000098 |
| fold_2022_23 | ftr_ordinary | -0.000311 | [-0.000505, -0.000139] | -0.000085 |
| fold_2022_23 | shooting_foul_trips_per_fga | -0.000096 | [-0.000178, -0.000025] | -0.000039 |
| fold_2022_23 | tov_rate | +0.000028 | [-0.000040, +0.000095] | -0.000017 |
| gold_2023_24 | fouls_drawn_per_possession | -0.000264 | [-0.000411, -0.000121] | -0.000052 |
| gold_2023_24 | ft_conversion | +0.000055 | [-0.000053, +0.000164] | +0.000048 |
| gold_2023_24 | ft_rate | -0.000161 | [-0.000321, +0.000020] | -0.000029 |
| gold_2023_24 | ftr_ordinary | -0.000147 | [-0.000297, +0.000021] | -0.000021 |
| gold_2023_24 | shooting_foul_trips_per_fga | -0.000039 | [-0.000114, +0.000039] | -0.000005 |
| gold_2023_24 | tov_rate | +0.000013 | [-0.000053, +0.000077] | +0.000009 |
| gold_2024_25 | fouls_drawn_per_possession | -0.000180 | [-0.000287, -0.000071] | -0.000059 |
| gold_2024_25 | ft_conversion | +0.000006 | [-0.000084, +0.000103] | +0.000019 |
| gold_2024_25 | ft_rate | -0.000232 | [-0.000411, -0.000074] | -0.000117 |
| gold_2024_25 | ftr_ordinary | -0.000211 | [-0.000382, -0.000061] | -0.000111 |
| gold_2024_25 | shooting_foul_trips_per_fga | -0.000101 | [-0.000181, -0.000028] | -0.000054 |
| gold_2024_25 | tov_rate | -0.000017 | [-0.000080, +0.000048] | -0.000013 |
| gold_pooled | fouls_drawn_per_possession | -0.000222 | [-0.000315, -0.000130] | -0.000056 |
| gold_pooled | ft_conversion | +0.000031 | [-0.000038, +0.000105] | +0.000034 |
| gold_pooled | ft_rate | -0.000196 | [-0.000316, -0.000075] | -0.000072 |
| gold_pooled | ftr_ordinary | -0.000178 | [-0.000292, -0.000066] | -0.000065 |
| gold_pooled | shooting_foul_trips_per_fga | -0.000070 | [-0.000125, -0.000016] | -0.000029 |
| gold_pooled | tov_rate | -0.000002 | [-0.000047, +0.000044] | -0.000002 |
| silver_2025_26 | fouls_drawn_per_possession | -0.000046 | [-0.000133, +0.000048] | -0.000020 |
| silver_2025_26 | ft_conversion | -0.000013 | [-0.000082, +0.000058] | -0.000012 |
| silver_2025_26 | ft_rate | +0.000012 | [-0.000167, +0.000194] | -0.000031 |
| silver_2025_26 | ftr_ordinary | +0.000040 | [-0.000130, +0.000217] | -0.000031 |
| silver_2025_26 | shooting_foul_trips_per_fga | -0.000006 | [-0.000084, +0.000070] | -0.000018 |
| silver_2025_26 | tov_rate | -0.000001 | [-0.000051, +0.000052] | -0.000004 |
