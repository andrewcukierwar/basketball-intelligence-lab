# OpenRAPM methodology and validation protocol

M10d reproduces the architecture of **OpenRAPM by Nathan Walker** on BIL's warehouse. The source pin is `bbstats/openrapm@06f3845590f87897cc3d2535ccaf6880ec9bfc4d`. The code is MIT-licensed. A separate license applies to published ratings and restricts bulk scripted collection and republication. Obtain permission before any diagnostic that requires bulk access. Keep the published ratings outside all training, tuning, model selection and calibration. [Code pin][upstream] · [Software license][license] · [Ratings terms][ratings-license]

**Documented** denotes behavior in the pinned code. **Inferred** denotes a mapping from BIL data to an upstream quantity. **Original** denotes a BIL design decision. **Experimental** denotes a comparison subject to replay. **Unknown** denotes a quantity that needs evidence before it can be implemented faithfully.

## Shipped pipeline

| Module | Status | Contract |
| --- | --- | --- |
| [`settings.py`][settings] | Documented | Governs the label target and penalty, feature set, booster parameters and folding, rating-line version, season fit, and post-fit shrinkage. |
| [`design.py`][design] | Documented, Inferred | Stint-side response is per 100 possessions, weighted by stint-side possessions. Five players per side enter with positive indicators. Context is home, season intercepts, playoffs, playoff home, garbage time, clipped initiating margin (±25), and margin times fraction of game remaining. BIL reports defensive impact in the favorable direction and negates the upstream raw allowed-points coefficient at the boundary. |
| [`rapm.py`][rapm] | Documented | Multi-season labels use one player column across seasons, independent offense and defense responses, ridge 40,000 per role and unpenalized context. The offense response replaces scored regular and technical free throws by padded shooter expectations excluding that game. The defense response also removes 75% of opponent three-point luck except in the last two seconds of a period, using opposite-half shooter percentages with a 450-attempt league pad, then aligns the season total to the unadjusted points level. The upstream descriptive fold code retains precomputed free-throw expectations, which can contain held-game evidence. A strict fit must rebuild the expectations from its eligible fit games. The shipped unshrink acts on defense and uses offensive possession exposure, thresholds 500, 1,500 and 4,444, and a 100-possession eligibility floor for labels. Use the source transformation and league/tier centers in the parity harness. |
| [`features.py`][features] | Documented, Inferred | The selected pack is `hustle_no_three_pct_self_creation`. It includes 18 named features per side and two shared row features. Season possession-conditional rate padding and centering occur before modeling. Derived ratios use padded uncentered rates. |
| [`box_prior.py`][box] | Documented | The supervised training panel uses career rows and one-, two- and three-row consecutive chunks of available player seasons, which can bridge gaps, plus partial seasons near 25%, 50% and 75%. Training uses the actual share at each day-rounded boundary. Each carries its player's career RAPM over the eligible training seasons. Train two deterministic LightGBM ensembles using the pinned [booster settings][boosters]. Each uses ten player bootstraps with five player-disjoint fold fits and one full-bootstrap fit. Within a bootstrap, group a player’s rows in one fold, using the serpentine assignment after sorting players by exposure-weighted label. The player uses its held-out model if drawn and the full-bootstrap model otherwise. Average the ten eligible answers. Career rows weigh the label possessions, and chunk rows collectively get the same budget distributed by their own possessions. Fit weights are rescaled to mean one. |
| [`second_prior.py`][second], [`rating_line.py`][line] | Documented, Experimental | The shipped `rd143_line` uses held-back stints with the two sides jointly in a line fit after removing fold-wide attacking-team and defending-team levels, home and playoffs. Scale each column by its standard deviation and apply ridge `1e-4` times the mean Gram diagonal. The shipped rating target has no player-fold exclusion in this stage, unlike earlier upstream swap lines. The upstream held-stint equations carry the columns through the season ridge and within-team scaling. The prior includes own box ratings on both sides and the context inputs below. Training seasons decay by distance with half-life eight seasons. Hold each team's possession-weighted prior at the fitted box-score anchor, with simultaneous constraints for multi-team players. The optional first-stage decomposition affects the published explanation of the prior. |
| [`prior_rapm.py`][prior] | Documented | Regress the side-specific targets on context, two unpenalized lineup sums of the Box Adj prior, and player deviations penalized at 13,037. Ratings add the scaled prior and fitted deviations, with separate centering by side. A finished season fits both prior scales. For the season in progress, the shipped prior scales use an eight-finished-season mean until one-quarter of the season, interpolate to the fitted scale through three quarters, then use the fitted scale. |
| [`prior_shrink.py`][shrink] | Documented, Experimental | Three repeats of four whole-game folds give 12 three-quarter fits; three repeats of ten folds supply the second holdback size. The seed tuple is (end-year season, repeat, 9701). Fit separate multipliers for the prior and residual on each side. Between-team regressions use held-back team-games. Within-team regressions remove held-back team-game levels before comparing stint deviations. Both layers extrapolate from quarter and tenth holdbacks to a full season. The shipped eight-nearest donor window excludes the rated season, with defense era factors on both layers of 0.8682 and 0.8704 from end-year 2017, and within-team factors 0.7663 on offense and 0.9968 on defense. |

The earlier BIL benchmark confirms the common zero-prior solver objective at another OpenRAPM revision. M10d must test the pinned revision independently on matched synthetic rows with freely fitted and held prior scales, both role signs, and shifted or aliased columns. The acceptance tolerance is `1e-8` points per 100. [BIL solver benchmark](rapm-open-benchmark.md)

## Feature audit

Order is the order read by the pinned booster. `row_possessions` and `row_seasons` follow the named features on both sides. The former uses covered lineup exposure and the latter measures full-season equivalents of a row's windows. Predictions floor the rated season share at 0.25, the earliest partial-season training row. Reconcile lineup coverage before combining box counts with a possession denominator. Both RS and PO count in the rating window. Preserve unknown values and report coverage by season, side and fold. [Upstream feature definitions][features] · [BIL box contract](box-score-feature-contract.md)

| Side / position | Input | BIL source and eligibility |
| --- | --- | --- |
| O 1 | `assists_per100` | Box AST and offensive lineup possessions |
| O 2 | `assists_minus_turnovers_per100` | Box AST minus TOV rates |
| O 3 | `effective_fg_pct` | Box FGM, FG3M, FGA with source padding |
| O 4 | `shots_per100` | Box FGA and offensive lineup possessions |
| O 5 | `free_throw_attempts_per100` | Box FTA and offensive lineup possessions |
| O 6 | `off_rebounds_per100` | Box OREB and offensive lineup possessions |
| O 7 | `off_rebound_share` | Box OREB and DREB with source padding |
| O 8 | `three_point_attempt_share` | Box 3PA and FGA with source padding |
| O 9 | `team_possession_share` | Both-end on-court possessions across the player’s teams divided by their mean team total across all covered team-games, capped at 0.9 |
| O 10 | `points_per100` | Box PTS reconciled to shooting counts and offensive lineup possessions |
| O 11 | `steals_per100` | Box STL with source rate denominator convention |
| O 12 | `true_shooting_pct` | Box PTS / `2 × (FGA + 0.44 × FTA)` with source padding |
| O 13 | `weight_lb` | Same-season roster listing where complete. For descriptive parity use season medians for missing body listings. Capture-bound height/weight snapshots are descriptive only before their receipts. Strict arm uses a dated prior listing where available, otherwise missing. |
| O 14 | `screen_assists_vs_league_avg` | Hustle screen assists. Descriptive only where a pinned complete season/type total and exposure are available. Strict daily unavailable until date-resolved counts and receipts are eligible. |
| O 15 | `screen_assist_points_vs_league_avg` | Hustle screen-assist points, under the same rule |
| O 16 | `off_box_outs_vs_league_avg` | Hustle offensive box outs, under the same rule |
| O 17 | `loose_balls_recovered_vs_league_avg` | Hustle loose-ball recoveries, under the same rule |
| O 18 | `self_creation_per100` | Derived from uncentered possessions-scaled FGA, FTA, AST and FGM. Multiply `FGA + .44 FTA` by `1 − clip(.73 − .03 AST − .01 FGM,0,1)`. |
| D 1 | `blocks_per100` | Box BLK and source rate denominator |
| D 2 | `def_rebounds_per100` | Box DREB and source rate denominator |
| D 3 | `shots_per100` | Box FGA and source rate denominator |
| D 4 | `games_started_share` | Period-one opening lineup in matched, unambiguous games. Start-at-zero stints proxy official box starters. Count the covered player-game denominator and leave unobserved games out. |
| D 5 | `height_in` | Same-season roster height with upstream barefoot normalization (subtract 0.575 inches before end-year 2020) and descriptive median imputation. Missing eligible measurement stays missing. An unadjusted listing is a separate proxy. |
| D 6 | `team_possession_share` | Same both-end share as offense |
| D 7 | `points_per100` | Box PTS and source rate denominator |
| D 8 | `steals_per100` | Box STL and source rate denominator |
| D 9 | `steals_plus_blocks_per100` | Sum of padded/centered STL and BLK rates |
| D 10 | `true_shooting_pct` | Same shooting identity and padding as offense |
| D 11 | `used_possessions_per100` | `FGA + 0.44 FTA + TOV` divided by source rate exposure |
| D 12 | `weight_lb` | Same listing and eligibility rule as offense |
| D 13 | `deflections_vs_league_avg` | Hustle deflections. Same descriptive/daily availability rule as screen assists. |
| D 14 | `contested_twos_vs_league_avg` | Hustle contested twos, under the same rule |
| D 15 | `contested_threes_vs_league_avg` | Hustle contested threes, under the same rule |
| D 16 | `charges_drawn_vs_league_avg` | Hustle charges drawn, under the same rule |
| D 17 | `def_box_outs_vs_league_avg` | Hustle defensive box outs, under the same rule |
| D 18 | `loose_balls_recovered_vs_league_avg` | Hustle loose-ball recoveries, under the same rule |

The historical hustle audit records complete-season aggregates on capture-bound revisions. A missing archive file cannot be treated as a zero, and a captured full-season total cannot be sliced to represent a partial season. For strict replay, preserve the named columns as missing when no game-level receipt is eligible. The required ingestion is a versioned NBA-ID/game-level hustle source with publication clocks and explicit coverage. Any box-only fallback must be named as an incomplete-coverage candidate. [Tracking coverage and clocks](nba-defensive-tracking-audit.md) · [Roster source eligibility](player-age-roster-inputs.md)

Box Adj adds eight averages for teammate/opponent O and D prior strength with the player on or off the floor, possession-weighted and padded toward team level, the other side's own box prior, the 13 base box rates, team possession share, starts, garbage-time share, body measures, and team shooting and event counts on and off the court. The team counts use rim (through 3 feet), short midrange (through 13 feet), long twos, threes through 26 feet and longer threes, plus free throws made/missed, offensive rebounds and turnovers. Join audited shot events to stable stints by game, stream revision and exact event identity. Report unresolved join rates. The defense-only inputs are offensive-rebound share and the player's excess share of defensive possessions in last-five-minute fourth-quarter or overtime stints within five points. Use the games he appeared in and pad by 50 clutch team possessions. Age is outside the shipped pack. [Box Adj source][second] · [BIL shot mapping](v3-shot-mapping.md)

BIL's audited 2004–26 archive has coverage gaps. Preserve registered season/row exclusions and tag a measured box-minute or shot-zone proxy separately from verified stint data. Expected-FT and opponent-three luck adjustments require event-level reconciliation and shooter expectations computed from eligible evidence. If that bridge is unavailable, label any raw-points fit as an experimental response arm. League padding, roster and shot measurements must travel with receipt clocks and coverage. [Historical row audit](data-quality-v2-audit.md)

## Clock contracts

**`openrapm-descriptive` (Documented).** Rate the completed target season from its data. Fit labels and booster parents on other eligible finished seasons. Line and shrink donors exclude the rated season. The eight nearest shrink donors can include seasons after the target. This artifact supports historical method agreement and stability diagnostics.

**`openrapm-asof` (Original).** At cutoff `d`, fit parents only from seasons whose last admitted game and applicable source receipt precede `d`. These are availability cutoffs as well as played-date cutoffs. The [receipt audit](openrapm-coverage.json) found zero eligible model rows at the latest historical evaluation cutoff. The 19 pinned archives contain 4,038,031 pre-exclusion rows and all selected game/stream receipts are later backfills. A played-date-only replay must carry a separate retrospective label. Inside every training or held-game split, build features, smoothing targets, player/group assignments, and priors from the permitted data. For a held game, every event and aggregate derived from that game is excluded from its fit. The rated season contributes only rows with dates strictly before `d`, including features and context. Use a cutoff-visible schedule denominator for the fraction of a season completed, or label that input unavailable. Recompute or load immutable season-parent manifests at the season boundary. Build daily state from the eligible prefix. Estimate and freeze calibration walk-forward on completed development dates, and roll the origin forward only under the registered rules. Use end-year season keys in the adapter and translate BIL's start-year keys explicitly.

At first game use the last eligible prior or a documented common stand-in. Report cold-start games, sparse/traded groups and missing sources. Archive each rated origin with source, code, settings, parent-season and eligible row digests. Fit/shrink effects and display centering are distinct fields so score reproduction uses the model's fitted intercept and signs.

## Evaluation registration

- Develop using the corrected #305 fold origins after the 2020–21, 2021–22, and 2022–23 season endings, with the final development parent restricted to evidence before July 2023. Commit a freeze record with configuration and parent manifests before any outer scores or published-rating diagnostic. [Corrected fold and calibration contract](darko-dpm-validation-v2.md)
- Gold 2023–24 and 2024–25 is previously inspected. Silver 2025–26 is development-exposed. Use matched regular-season stable possessions from #305/#310 and one common #39 projected-minutes and pace input. Include frozen EI daily, DARKO daily, team daily, and home court. LEBRON, PIPM, and BPM enter only when their frozen, eligible adapters exist. Report expected and actual-minutes diagnostic slices independently.
- Register the zero-prior RAPM, Box-only, Box plus Adj, prior RAPM without Adj/shrink, prior RAPM with Adj, prior RAPM with shrink, and full as-of models. The descriptive clock is a retrospective diagnostic. Keep failed ablations and common-row coverage visible.
- Primary endpoint is raw-score possession MSE with paired game-bootstrap intervals. Secondary endpoints are margin RMSE, win log loss and calibration with paired game and week intervals, year-to-year stability, and a matched future independent RAPM target. Reproduce upstream's within-season WOWY paired t statistic and its year-over-year team-game `game_armse` on their documented scales, with denominators and cold fills shown. [Upstream scoring][scoring]
- Advance a BIL predictive ablation only when its matched possession MSE paired 95% interval supports improvement. Retain the shipped structure in the descriptive reference and report all negative and inconclusive results. Block a reference claim for failed solver parity, a held-game or player-group overlap, a dated-parent violation, or teammate anchor errors above `1e-6`.
- Any permissible post-freeze agreement compares overlapping independently built seasons using Pearson and Spearman correlations, MAE, RMSE, and top-20 overlap. Attribute OpenRAPM by Nathan Walker and link to [OpenRAPM](https://openrapm.com). The ratings terms restrict bulk scripted collection and full-table or majority-table republication. Record a permission or coverage gap if this step remains unavailable.

## Reproducibility and compute

Use an optional locked LightGBM dependency with the platform OpenMP runtime on Apple Silicon. The reference uses the pinned upstream booster parameters and one thread per fit for verified runs. Keep LightGBM imports out of the base package's default path. Cache per-season sparse normal-equation contributions and per-day sufficient statistics. Run one historical fold or daily target season at a time with bounded DuckDB threads and on-disk spill. Record elapsed time and process peak RSS on the 16-GB target before a full daily batch. An over-budget run is a compute limitation, and any altered cadence, sample or booster settings must be identified in the artifact.

[upstream]: https://github.com/bbstats/openrapm/tree/06f3845590f87897cc3d2535ccaf6880ec9bfc4d
[license]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/LICENSE
[ratings-license]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/LICENSE-RATINGS.md
[settings]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/settings.py
[design]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/design.py
[rapm]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/rapm.py
[features]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/features.py
[box]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/box_prior.py
[boosters]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/params/booster_params_lgb1_tune2.json
[second]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/second_prior.py
[line]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/rating_line.py
[prior]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/prior_rapm.py
[shrink]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/prior_shrink.py
[scoring]: https://github.com/bbstats/openrapm/blob/06f3845590f87897cc3d2535ccaf6880ec9bfc4d/src/openrapm/scoring.py
