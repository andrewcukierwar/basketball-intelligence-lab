# OpenRAPM R2 played-date reference

`openrapm-asof` replays the pinned gold and silver warehouse in played-date order under the maintainer's ADR-0051 authorization. Every daily fit uses games with `game_date < cutoff`. The 2023–24 and 2024–25 gold folds were previously inspected. The 2025–26 silver fold was development-exposed. The November 2026 archive receipts identify the revisions used for this historical study. [Methodology and clock](openrapm-methodology.md#clock-contracts) · [Receipt ranges](openrapm-coverage.json)

The season design, player-grouped booster fitting, teammate context, rating-line equations, prior ridge, and shrinkage arithmetic work through the pinned upstream source. The two response proxies use canonical raw PBP and stable model rows. Offense prices regular free throws using padded shooter rates with the scored game removed. Defense reprices 75% of non-late opponent three-point makes using other-half shooter totals and a 450-attempt league pad, then matches total raw points multiplicatively. Held-back fit pools exclude all held-game outcomes. Playoff three-point pools use half A because the adapter's playoff groups are games.

Technical free throws attach to the shooting team's containing possession, then its next possession in the period, then its last possession if needed. Flagrant free throws use a same-team containing possession. A special free throw adds expected points only when its candidate survives stable-row disposition. The original stable outcome excludes special free throws. Source distances come from V3 shot distance and V2 descriptions, with rim descriptions as a V2 fallback. Unresolved distances stay outside both affected shot-zone counts, with known and missing coverage reported. These are BIL event-attribution proxies.

Box rate denominators use stable-row exposures with full box game counts. Opening lineups proxy starts. Roster height and weight use the pinned season rosters, with median fill and source-era height normalization. The named hustle features are NaN in played-date and partial training windows. The descriptive clock uses pinned SportsDataverse full-season hustle totals where both season types are archived. The Box Adj line includes the pinned input pack, with Box Adj type variables standardized within each fit and shooting, rebounds, possession share and starts populated from the canonical proxies. Each team's Box Adj delta has a possession-weighted sum of at most `1e-6`, including exposures split across a player's teams. The reported anchor uses the fitted weight on the original box prior. The opening game day carries the last eligible finished-season ratings.

The historical player-grouped boosters use the eight nearest eligible box seasons and ten five-fold bags per role. Descriptive parents exclude the rated season. Played-date parents finish before the rated season begins. Box Adj donors receive the source's eight-year half-life. Shrinkage uses the eight nearest eligible donor seasons, with separate initial line and adjusted shrinkage passes so a donor's own games stay out of its Box Adj coefficients. During the quarter-to-three-quarter exposure transition the daily prior scales blend from the finished donor scales to the current fit. The earlier single-donor, raw-points study used a separate experimental build. [Held-game development report](openrapm-held-back-development.md)

## Run

The optional OpenRAPM dependency requires OpenMP on Apple Silicon. Use a fresh cache and output directory for a changed code, input or configuration. Start each stage only after its required input stage finishes. `$openrapm` points to the clean pinned upstream checkout.

```sh
uv run --locked --extra pilot --extra rapm --extra openrapm \
  python -m bil.models.openrapm.reference prepare "$openrapm" --cache "$cache" \
  2004 2005 2006 2007 2008 2009 2010 2012 2014 2015 2016 2018 2019 2020 2021 2022
```

Run `lines` and `donors` over seasons 2012, 2014–16 and 2018–22. Run `asof` for 2021 and 2022, then use `bil.models.openrapm.validation freeze` to write `docs/research/openrapm-freeze.json`. Commit the freeze and verify it matches local inputs before any outer run. For 2023–25, run `prepare` and `lines`, run `donors` in chronological order, then materialize `asof` and `descriptive`. The separate validation runner reuses the DARKO matched-row capture and the same fixed pace and projected minutes. The primary possession outcome is raw model points. Actual minutes appear as an evaluation-only diagnostic.

Each output has a manifest and SHA-256 for `ratings.parquet`. Game-day player rows carry cutoff, fit-through date, possession exposure, each ablation, Box Adj anchor and delta, scaled prior, on-court deviation, shrink components, and final offense, defense and total ratings. The evaluation reports paired game intervals for possession MSE and game/week intervals for game margin and win loss. The forward-only team-game ARMSE uses the upstream level refit and is a separate descriptive diagnostic.

The finished run and its stage ablations are documented in the [validation report](openrapm-validation.md). The local Parquet package and its checksum manifest are in `data/processed/openrapm/v1`.
