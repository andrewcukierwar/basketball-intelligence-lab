# LEBRON luck-adjusted possession outcomes (#314)

Implements [spec §3.1 and §4](lebron-methodology.md#31-luck-adjustment) for the LEBRON reference (#46). Code: `bil.models.lebron.luck`. Machine-readable summary: [lebron-luck-adjustment-v1.json](lebron-luck-adjustment-v1.json).

**Evidence class.** S6's arithmetic is **Documented**. The possession-level ownership rules, the p̂ source and the as-of padding are **Original**. No published LEBRON value and no EPM output was read or used.

## Output

The output has one row per canonical model row, for 19 seasons:
- the registered `conditional_16` cohort (2004–05 to 2022–23, 16 seasons)
- 2023–24 and 2024–25 `gold` (`issue-93-v1`)
- 2025–26 `silver` (#166)

That is 4,038,031 rows in total. The build is private and stored under `data/processed/lebron-luck-v3/` (gitignored), keyed by `game_id`, `stream_revision` and `possession_seq`.

A second file per season, `<season>.attempts.parquet`, holds the 1,719,943 adjusted attempts. Each row ties an attempt to its pilot event (`seq`), shooter, offense and defending teams, possession, class, result and six p̂ values. Its digest is in the manifest.

Each row carries:
- `model_points`, which is variant N (BRONNY)
- the owned `fta`, `ftm`, `fg3a` and `fg3m`
- six adjusted-points columns, `adj_<p̂>`

| `adj_` column | p̂ | Clock |
| --- | --- | --- |
| `shooter_season` | The shooter's season FT% / 3P% | Season-long, with within-season look-ahead |
| `team_season` | The defending team's season opponent FT% / 3P% | Season-long, with look-ahead |
| `shooter_padded_season` | (made + X·league) / (att + X) | Season-long, with look-ahead |
| `shooter_asof` | Box games before the date, padded with X toward the shooter's prior season | Strict as-of |
| `team_asof` | Box games before the date, padded with X toward the team's prior-season opponent rate | Strict as-of |
| `shooter_padded_asof` | Box games before the date, padded with X toward the prior-season league rate | Strict as-of |

Variants:
- **A `goldstein-split`:** `adj_shooter_*` for the offense fit and `adj_team_*` for the defense fit.
- **B:** `adj_shooter_*`.
- **C:** `adj_shooter_padded_*`.
- **N:** `model_points`.

X is S7's 24.11 FTA and 242.61 3PA. A prior-season rate is itself padded with X toward the prior-season league rate, so a rookie or new team starts at the league rate.

Adjusted points = points + Σ_FTA (p̂ − made) + 3·Σ_3PA (p̂ − made). Two-point shots and offensive rebounds after misses are not adjusted.

## Ownership rules

An attempt adjusts the possession whose `model_points` would hold its points:

| Attempt | Owning possession | Evidence |
| --- | --- | --- |
| Made 3PA or FTA | The possession `score_allocation` credits. | The allocation reproduces `model_points` exactly; every season checks owned makes = allocated makes. |
| Missed 3PA or FTA | The unique pilot possession whose event range contains the attempt and whose offense is the shooter's team. | On 2018–19 the same rule matched the allocation for every one of the 149,263 allocated makes, with 0 disagreements. Adjacent possessions share boundary events, so the offense-team condition is required. |
| Technical and flagrant FTs | None (not adjusted). | Never allocated to a possession, so their points are outside `model_points`. 2018–19: 1,356 made technical and flagrant FTs, all unallocated. |
| And-one, clear-path and other FTs | Ordinary possession FTs. | Allocated, apart from a few dozen dead-ball cases per season. |
| End-of-period heaves by a player | Ordinary 3PA, with the shooter's full-season 3P% as p̂. | Published season 3P% includes them. 2018–19 has 1,741 model-row 3PA in a period's last 3 seconds, made at 24.9%; each adds about +0.3 expected points on average. True heaves go in a few percent of the time, so each adds roughly +1. |
| V3 team heaves (2025–26 only, 1,140) | None. | V3 `Heave` / "Team Field Goal Attempt" events have no shooter and are not field goals in V3 or in box 3PA. |

Shot value comes from the source play-by-play: V2 descriptions containing "3PT", or V3 `shotValue`. In every season, each made shot's score change agrees with its class (3 for threes, 2 for twos, 1 for free throws).

Unowned 3PA and FTA, as a made attempt left unallocated, an uncovered miss or an ambiguous miss, number 17–100 per season out of about 140,000. They stay unadjusted, and the summary counts them by reason.

**Coverage of model rows.** Owned is not the same as adjusted: an attempt is adjusted only when its possession is a canonical model row. The rest sit in possessions the row set drops, mainly `multiple_lineups` (a substitution mid-possession). The JSON gives `owned_coverage` by class and disposition.

| Class | Share of owned attempts in model rows | Make rate in model rows | Make rate in `multiple_lineups` possessions |
| --- | ---: | ---: | ---: |
| FTA | 51–56% | 74.4–78.7% | 74.6–78.2% |
| 3PA | 87–90% | 36.4–38.2% | 27.1–31.6% |

About half of all possession free throws fall outside the model rows, because fouls stop play and substitutions follow. Their make rates are within about 1 percentage point of those inside the rows, so this loses coverage without biasing the FT adjustment.

Threes are different: the dropped possessions shoot 6–10 points worse. A missed three makes a dead ball and a substitution more likely, so the selection depends on the outcome.

**Per-row invariant (checked every season).** `model_points − 3·fg3m − ftm` is non-negative and even: what remains is two-point makes.

## p̂ source

p̂ comes from pinned box-score logs (regular season, play-in and playoffs; SHA-256 in `BOX_PINS`), not from pilot events. Box logs cover every game, including games the warehouse did not accept, and the prior seasons 2003–04, 2011–12, 2013–14 and 2016–17, which as-of padding needs and the cohort lacks. Season box FT% and 3P% match published season stats. The 2018–19 league FT% agreed with the play-by-play to 0.03 percentage points.

## Results

The columns are:
- **Points SD:** the standard deviation of possession-level points.
- **Adjustment SD:** the SD of the variant B season adjustment, `adj_shooter_season − model_points`.
- **Level shift:** the mean adjustment per 100 possessions.
- **r(B, A-def):** the correlation of the B and A-defense adjustments.
- **r(season, as-of):** the same correlation for B against `shooter_asof`.

| Season | Rows | Owned 3P% | Points SD | Adjustment SD | Level shift (per 100) | r(B, A-def) | r(season, as-of) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2004–05 | 203,465 | 37.4% | 1.102 | 0.628 | −0.91 | 0.989 | 0.995 |
| 2005–06 | 205,754 | 37.6% | 1.104 | 0.636 | −0.89 | 0.990 | 0.995 |
| 2006–07 | 204,981 | 37.4% | 1.109 | 0.647 | −0.83 | 0.990 | 0.996 |
| 2007–08 | 209,831 | 37.8% | 1.114 | 0.663 | −1.01 | 0.991 | 0.996 |
| 2008–09 | 209,819 | 38.2% | 1.117 | 0.669 | −0.87 | 0.991 | 0.996 |
| 2009–10 | 211,229 | 37.0% | 1.114 | 0.664 | −0.96 | 0.991 | 0.996 |
| 2010–11 | 208,010 | 37.4% | 1.114 | 0.662 | −0.94 | 0.991 | 0.996 |
| 2012–13 | 206,729 | 37.2% | 1.123 | 0.694 | −0.93 | 0.991 | 0.996 |
| 2014–15 | 211,890 | 36.4% | 1.132 | 0.726 | −0.98 | 0.991 | 0.996 |
| 2015–16 | 215,087 | 36.6% | 1.140 | 0.745 | −0.98 | 0.992 | 0.997 |
| 2016–17 | 215,884 | 36.9% | 1.158 | 0.787 | −0.96 | 0.993 | 0.997 |
| 2018–19 | 223,686 | 36.4% | 1.176 | 0.838 | −1.07 | 0.994 | 0.997 |
| 2019–20 | 195,128 | 36.7% | 1.186 | 0.865 | −0.97 | 0.993 | 0.997 |
| 2020–21 | 200,256 | 37.5% | 1.191 | 0.876 | −0.90 | 0.993 | 0.996 |
| 2021–22 | 223,043 | 36.4% | 1.191 | 0.882 | −1.13 | 0.994 | 0.997 |
| 2022–23 | 224,039 | 37.0% | 1.187 | 0.871 | −1.03 | 0.994 | 0.997 |
| 2023–24 | 223,264 | 37.5% | 1.192 | 0.884 | −1.21 | 0.994 | 0.997 |
| 2024–25 | 221,940 | 37.1% | 1.200 | 0.906 | −1.30 | 0.994 | 0.997 |
| 2025–26 | 223,996 | 37.0% | 1.198 | 0.899 | −1.27 | 0.994 | 0.997 |

**Variance removed.** Luck adjustment lowers the SD of possession-level points from 1.10 to 0.94 in 2004–05, and from 1.20 to 0.86 in 2024–25. That is a 27% variance reduction in 2004–05 and 48% in 2024–25, and the reduction grows with three-point volume. All six columns give nearly the same SD; in 2024–25 they range from 0.860 to 0.865.

**Level shift.** Season-clock adjustments average about −1 point per 100 possessions, because model-row threes beat the box season rate (36.4% against 35.4% league-wide in 2018–19). There are two causes, measured on 2018–19 by the independent review:
- **About 0.7 of the 1.0-point gap:** the 3PA in dropped `multiple_lineups` possessions, made at 29.6%.
- **About 0.3:** 662 period-end attempts in excluded possessions, made at 0%.

With every owned 3PA included, the rate is 35.5%, matching the box.

**The shift is not uniform.** Across teams, the offense-side mean of `adj_shooter_season` is −0.83 to −1.29 per 100 by season, with an SD of 0.27–0.51 per 100 across teams. That spread mixes genuine luck with how often each team's misses end in a substitution.

A RAPM intercept absorbs only the league mean. Per spec §3.1 the published season rates stay the reference p̂. **Proposed #318 sensitivity:** a p̂ built from model-row attempts only, which removes the selection by construction.

**Team level.** With the season clock, the defending team's own season opponent rate is the p̂. Team-season defensive adjustments therefore nearly cancel: their SD across teams is 0.25–0.44 per 100. The as-of `team_asof` keeps between-team luck relative to prior seasons, with an SD of 0.50–1.00 per 100. Team and side detail is in the JSON, under `team_per_100`.

## Falsification (#314)

At possession level the variants differ only a little:
- **B against A-defense:** the adjustments correlate at 0.989–0.994, and the SD of the difference is about 0.09 points.
- **Season against as-of clock:** 0.995–0.997.
- **`team_season` against `team_asof`:** 0.9995 or higher.

The variants differ in how luck is assigned to players and teams over a season, and that is what RAPM estimates. Per the issue, all variants still go to the #318 ablation.

## Reproduction

```sh
uv run python -m bil.models.lebron.luck --out data/processed/lebron-luck-v3
uv run python -m bil.models.lebron.luck --out data/processed/lebron-luck-v3 \
    --summary docs/research/lebron-luck-adjustment-v1.json
```

The build verifies the following before reading anything:
- the registration digest
- every pilot and row-set manifest
- the event, actor, possession, allocation and model-row tables
- each play-by-play archive, by the digest in its artifact ID
- each box log

It writes to a `.partial` directory and renames it on success. A replay of the earlier build was byte-identical for all 19 season files. The manifest has no timestamp and records the code's SHA-256, so it is stable too. v3 was rebuilt from the committed code (its `code_sha256` matches `luck.py` at this commit); every output receipt equals v2. The v3 build manifest SHA-256 is `f2290c68c42b3586d0b74c04d2ab9620c0b0d779ac79e5af93600431212ad791`. The build takes about 7 minutes on the maintainer's Mac mini.

A 2004–05 note: 2,119 attempts were defended by the expansion Charlotte Bobcats, who have no prior season. Their as-of opponent rate correctly starts at the league rate; the JSON reports these attempts as `owned_attempts_without_team_box`.

## Model-row p̂ at the source: `lebron-luck-v4` (#392)

LEBRON v2 uses model-row p̂ for variant A's offense target. `luck.py` now computes it in the same `RATE_SQL` pass as the other columns. It does not live in a separate patch module. The owned attempts on model rows (`base`) feed per-shooter daily counts (`mgame`), their running totals (`mcum`, joined strictly before the date) and season totals (`mtot`). The prior season still comes from the box logs. There are two new columns:

| Column | p̂ |
| --- | --- |
| `shooter_modelrow_season` | the shooter's season FT% / 3P% over his owned model-row attempts (look-ahead) |
| `shooter_modelrow_asof` | as `shooter_asof`, with this season's counts taken from his earlier model-row attempts |

```sh
uv run python -m bil.models.lebron.luck --data data --out data/processed/lebron-luck-v4
```

- **Checks.** The build covers 4,038,031 model rows. Every v3 column (`model_points`, the attempt counts and the six v3 adjustments) is identical to `lebron-luck-v3` (maximum difference 0). The two new columns match #382's `lebron-luck-sensitivity-v1` to 9e-16.
- **Manifest.** SHA-256 `82a04180b8eed575c18aa0653b048ad5bc5628a2c982e084aba68a8926f9f347` (contract `lebron-luck-issue-392-v4`), pinned in `rapm.py`.
- **Runtime.** About 7 minutes.

## Team padding and model-row p̂ (#382, Experimental)

(Model-row p̂ is now built at the source in `lebron-luck-v4`, #392; `luck_sensitivity` was retired then and runs at commit `c4cdc94`.) `bil.models.lebron.luck_sensitivity` recomputed p̂ from each season's `attempts` file. The #314 build is unchanged. As a check, every run rebuilds `adj_shooter_asof` and `adj_team_asof` from those files and compares them with the build; the largest difference is 2e-15. It adds three columns:

- **`team_teamx_asof`.** The defending team's as-of opponent rate, padded with a *team* X. The team X is p(1−p)/var_true of team-season opponent rates on the 2004–05 to 2022–23 box logs: about 4,023 FTA and 4,117 3PA (S7's player values are 24.11 and 242.61). A team's year-to-date opponent shooting therefore gets little weight within a season. Team X is a single constant fit on all development seasons, so it is not as-of: an earlier fold uses later seasons' box logs. With one scalar per statistic and a neutral result, the effect is negligible.
- **`shooter_modelrow_asof`** and **`shooter_modelrow_season`.** The shooter's rate over his model-row attempts only.

**Model-row p̂ and the selection shift.** With model-row p̂, the season-clock level shift per offense team falls from about −1.0 to about −0.1 per 100 possessions. Its SD across teams falls from 0.31–0.66 to 0.19–0.49 (development seasons).

```sh
uv run python -m bil.models.lebron.luck_sensitivity --out data/processed/lebron-luck-sensitivity-v1
```

- **Runtime.** About 6 seconds.
- **Manifest.** SHA-256 `c2566d1574b5e21a2c3b3e913299fe4c989eabb00a5dca211085c3254cef8599`.
- **Results.** [lebron-upstream.md](lebron-upstream.md) reports the development forecast comparison.
