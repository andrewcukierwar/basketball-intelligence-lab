# VORP.app NBA xPM: October 2026 forecast replication (#1060)

**Not exact.** This is a private research comparison to George Berry's [VORP.app](https://vorp.app/) **v1.2** NBA preseason forecast generated October 12, 2026, not the current nowcast. It is neither the [xpmhoops.com reference](xpm-methodology.md) nor Basketball Reference's VORP. No published ratings, trained parameters or player-level predictions are distributed here. No changes to the live models, game evaluation, January trial or prior freezes.

## What was published

- [Introduction](https://georgeberry.substack.com/p/introducing-xpm-bayesian-advanced), [design notes](https://georgeberry.substack.com/p/lessons-from-building-a-good-wnba), [joint fit](https://georgeberry.substack.com/p/fitting-prior-informed-regularized): prospective points per 100 possessions **over replacement**, not over average. Offense plus positive-good defense. All prior possessions; common box coefficients, age, position, home court and player random effects estimated **together**, not a separately trained box prior plugged into a later RAPM. NumPyro/BLayers variational inference. Minutes and rookie pseudo-boxes are separate. The published structure does not specify a reproducible likelihood, priors, all transforms or fitted coefficients.
- [Stats](https://georgeberry.substack.com/p/finding-empty-stats-and-quiet-contributors): basic per-possession points, true shooting, boards, assists, steals, blocks. The focal-player regressions in that article are explicitly **not** the production model. [Aging](https://georgeberry.substack.com/p/lebron-is-oldwhat-does-that-mean) discusses a faster-than-linear late decline; it postdates this preview. [Regularization](https://georgeberry.substack.com/p/all-sports-stats-should-be-regularized) illustrates a three-point smoother, not a parameter table for xPM.
- [Forecast and home-use download](https://georgeberry.substack.com/p/the-big-vorpapp-2026-27-nba-player): no preseason game data; age forward veterans, project rookies from college and draft information, fall back to zero. The preview gives +1.7 for game home court; this is not a player bonus. All 608 totals equal the sum of the two sides at round-trip float precision. Projected wins, minutes, ranks, source flags and list order are **not features**. In particular, inverting wins with minutes would recover published outputs, not the model.
- [About](https://vorp.app/about) at inspection: v1.4.1 (December 25 replacement change), after v1.2.1 playoff HCA, v1.3 league changes and v1.4 skill concentration. The current NBA +2.3 average / 0 replacement and 18%-win team convention are not assumed to define the earlier release. No pooling releases. The [Luma benchmark](https://github.com/lumahoops/hoop-impact-bench) reports performance but does not redistribute the author's ratings.

## Implementation and inferred choices

1. `scripts/vorp_joint.py`: the 23 registered and recovered NBA seasons 2003–04 through 2025–26. Historical boxes span 2003-10-28 through 2026-06-13. Use the FT-aware split ledgers, including substitution possessions. Each segment contributes exposure `a` and control points `p`. Grouping identical game/offense/defense designs gives `y = 100 sum(p)/sum(a)` and weight `sum(a) × 2^((season_start−2025)/5)`. This preserves the weighted normal equations. Verify the exposure and points totals against each ledger. 5,575,387 possession equivalents, 2,035,625 groups, all ten players matched in every group, 2,386 players in the boxes.
2. The Gaussian approximation predicts `season + home_sign × (home + home_team_effect) + sum_off(z·bo + uo) − sum_def(z·bd + ud)`. Simultaneously solve for all terms, using fixed diagonal penalties 0, 500, 80,000, 30,000 and 16,000 respectively for season, home, home team, skill coefficients and player effects. This computes the conditional Gaussian mean, **not** Berry's inferred variance components or posterior uncertainty. `z` uses box totals through the **previous date**, decayed with a 1,200-day half-life and 1,300 possessions of fixed padding, rates per 100, TS, position, height and asymmetric age terms. Standardize within the historical fit and clip at five SD. Advance age to February 2027. For the uncalibrated comparison, set each side's possession-weighted 2025–26 player mean to +1.2 as an approximation. This model uses no rating labels in the solve; choices were informed by development agreement.
3. `scripts/vorp_rookies.py`: use eligible historical NCAA rates, draft (including first pick), age, era and physical measures to project NBA rookie boxes using 2011–25 confirmed debuts with ≥300 regular-season possessions. International coverage and the vintage of body measures are limitations. A later snapshot supplies static player attributes across historical rows, **not** an archive-vintage replay. No 2026–27 NBA outcomes. The preview has 51 negative IDs, bridged by unique normalized names against the 2026 draft. Use NBA history first, then a drafted newcomer projection, else zero. The inferred rule disagrees on three rows: two published veterans with no NBA box in our history, and one drafted player published at replacement. No per-player overrides.
4. `scripts/vorp_preview.py`: a separate private calibration like the EPM research exception, not the author's method. Paired ridge outputs (penalty 5) use two joint random effects, repadded box skills (260-appearance half-life, 1,600 possessions), roster position, age, experience, exposure and fading pre-NBA inputs for veterans; projected rookie skills and prospect inputs for rookies. Fading weight `500/(500+career possessions)`. No per-ID residual table. Fit means, scales and regression weights on development IDs only. This estimates shared coefficients to explain published ratings; it is not independent forecast evidence.

## What moved agreement

Exploratory, not preregistered. The initial single-lineup panel omitted substitution possessions (4,844,104 rows). Including splits, testing 1, 2, 5 and nearly infinite season half-lives, comparing 4k/16k/64k player penalties and testing day, season, appearance and possession clocks favored long memory and moderate shrinkage. More weight on small NBA samples was worse. Using the final 413 veteran development rows, fixed development scaling and the linear ridge leave-one-out identity `e_i/(1−h_ii)` gives these diagnostic RMSEs. Remove columns from the calibration only; do not refit historical possessions.

| Calibration columns | offense | defense | total |
|---|---:|---:|---:|
| No player effects or pre-NBA inputs | .526 | .685 | .939 |
| No player effects | .464 | .677 | .875 |
| No pre-NBA inputs | .478 | .346 | .677 |
| No age/experience | .679 | .371 | .899 |
| All | .405 | .335 | .590 |

### Frozen check

`d0f16601` before scoring. Hold out publisher IDs divisible by five (including negative IDs), not row numbers or NBA replacement IDs. Metadata, source counts, additivity and some individual examples were inspected beforehand. This is within-release label withholding, **not a hidden season**. The small rookie split is especially uncertain. No refit after scoring. Values are Pearson r / RMSE in points per 100.

| Scope | n | offense | defense | total | exact triples |
|---|---:|---:|---:|---:|---:|
| Joint, withheld |119| .853 / .890 | .918 / .646 | .878 / 1.150 |9|
| Calibrated, withheld |119| .941 / .496 | .972 / .349 | .958 / .640 |9|
| Published veterans, withheld |94| .941 / .541 | .975 / .342 | .957 / .678 |0|
| Published rookies, withheld |15| .922 / .285 | .897 / .479 | .836 / .557 |0|
| Published fallbacks, withheld |10| — / .251 | — / .052 | — / .303 |9|
| Joint, all |608| .867 / .915 | .928 / .612 | .876 / 1.188 |42|
| Calibrated, all (includes training) |608| .969 / .393 | .977 / .309 | .969 / .556 |42|

**0/565 publisher-modeled rows matched exactly.** All 42 exact matches were replacement zeros. Even at two decimals, only 45/608 calibrated totals matched. Maximum total error 2.875. An exact pass requires unique, complete coverage and full precision equality on all three numbers in **both** comparisons. Even equality on this one release would not identify the generating method or verify later versions.

## Reproduction and data rights

From the repository root with the pilot, RAPM and OpenRAPM extras and private BIL builds available. Personal non-business research only under the author's preview offer. `prepare` obtains the pinned [Datawrapper CSV](https://datawrapper.dwcdn.net/6ZpCD/1/dataset.csv) if absent; it rejects changed bytes. SHA-256 `421a52e3bfeabf886cfea4c02bbb0b221b82ae84c14e276c78e544475b1bdb58`. Companion tables from the author's team, ranking and transaction posts are not additional player xPM panels; no market or contract data enters the pipeline.

```sh
python scripts/vorp_preview.py prepare
python scripts/vorp_preview.py fit
python scripts/vorp_preview.py predict  # no downloads or rating labels
python scripts/vorp_preview.py audit    # writes audit.json, then exits 1 until exact
python -m pytest -q tests/test_vorp_preview.py tests/test_vorp_rookies.py
```

Raw files under `data/raw/external/vorp/`; features, shared weights, `predictions.parquet` and aggregate `audit.json` under `data/interim/vorp-2026/`. Do not commit or redistribute. The CSV is used only for this experiment. The test split is now exposed.

**Next data needed:** release-matched preseason, end-of-year and dated ratings, component breakdowns and prospect coverage, ideally the author's original feature definitions, transformations, training inputs and fit settings. [VORP terms §§3–6](https://vorp.app/nba/terms) require an appropriate active subscription for systematic retrieval via the [official API](https://vorp.app/nba/api). Do not scrape the website. Given that authorization, a subscriber can configure `VORP_API_KEY` locally and run `python scripts/vorp_export.py --authorized --interval 10` if the plan permits that cadence, otherwise increase the delay. Captures the documented season catalog, quality, player and draft resources with private receipts. Stops on HTTP errors. Mock-tested only; no paid call made. Inspect actual schema, release IDs, null identifiers and coverage before adapting the analysis. Do not silently combine new releases with the preview. No license or credential is implied by this repository.
