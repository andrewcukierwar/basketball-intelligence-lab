# LEBRON offensive role proxy (#315)

Implements [spec §3.3 and §4](lebron-methodology.md#33-offensive-roles) for the LEBRON reference (#46). Code: `bil.models.lebron.roles`. Machine-readable summary: [lebron-roles-v1.json](lebron-roles-v1.json).

**Evidence class.**
- **Documented (S2, S3):** the 12 role names, and the 2026 method (k-means archetypes with fixed-centroid GMM membership).
- **Original/Experimental:** the features, the rules, the cut points, the dated parents and the as-of padding. BBall Index roles use Synergy play types and tracked drives, which BIL does not have, so this is a proxy for a documented component, not a replication.
- No BBall Index role label, no LEBRON value and no EPM output was read or fit.

## Inputs and features

Each feature is a ratio of sums over a player's games, so the season and as-of clocks share one definition:

| Group | Features | Source |
| --- | --- | --- |
| Shot location | Restricted-area, paint, mid-range, corner-3 and above-the-break-3 shares (zones only; no separate distance feature) | Shot detail `SHOT_ZONE_BASIC` |
| Assisted share | Assisted share of made rim shots and of made threes; unassisted share of all makes | V3 play-by-play (the description names the assister) |
| Shot actions | Driving, pull-up, step-back, cutting, putback (putback, tip, follow-up), hook/post, alley-oop and dunk shares | Shot detail `ACTION_TYPE` |
| Box | 3PA rate, FT rate, and minute-weighted AST%, USG% and OREB% | Pinned box logs (`BOX_PINS`, as #314) |
| Size | Height in inches (no position feature) | sportsdataverse rosters, where listed |

**Deviations from the #315 feature list.**
- There is no shot-distance feature beyond the zones.
- There is no position feature. Height stands in for it.

**Games.** Inputs cover regular season and playoffs only. Shot detail has no play-in games, so play-in box rows are left out to keep the sources consistent.

**Integrity.**
- Box logs are verified against the `BOX_PINS` SHA-256.
- Shot detail, V3 and roster files are hashed into the manifest.
- The build fails if more than 0.1% of a season's shots fall outside box player-games, or if shot rows and box FGA differ by more than 0.1%.

**Labels by era.**
- Pull-up and step-back labels are absent before 2007–08 and sparse until about 2010–11. The qualified-player mean pull-up share is 0.008 in 2007–08 and 0.020 in 2009–10.
- Cutting starts in 2015–16.

**Heights.** Some roster files miss whole teams. Missing heights affect 4–9% of qualified players in most seasons since 2018–19, and 9% in 2004–05. They take the parent mean.

## Dated parents

A parent holds the standardization, the `lebron-classic` cut points and the `lebron-2026` centroids. The parent for season *s* is fit on seasons *s*−3 to *s*−1 (players with 500 or more minutes), so it only uses ended seasons. The window is shorter at the start: 2005–06 uses 2004–05 only, and 2006–07 uses two seasons (`parent_window`). Standardized features are clipped at ±4 before fitting and assignment, so a handful of extreme players cannot form an archetype of their own. Refit centroids are matched to the previous parent's labels by minimum-distance (Hungarian) assignment.

2004–05 has no ended season. Its descriptive roles use a parent fit on 2004–05 itself, flagged `in_sample_parent`, and as-of outputs start in 2005–06.

## `lebron-classic`: threshold rules

The scores are sums of parent-standardized features. The cut points are quantiles of the parent's qualified pool (`CUT_QUANTILES`). Rules apply in order, and the first match wins:

1. **Bigs** (the top 30% of the big score: OREB%, rim, putback, dunk and height, minus 3PA rate and AST%):
   - **Versatile Big:** top 30% of AST% among bigs.
   - **Stretch Big:** top 25% of 3PA rate among bigs, and at least the 40th percentile league-wide.
   - **Post Scorer:** post share in the top 30% and USG% above the median among bigs.
   - **Roll & Cut Big:** every other big.
2. **Guards and wings:**
   - **Primary Ball Handler:** top 15% of AST%.
   - **Shot Creator:** top 30% of USG% + unassisted share.
   - **Secondary Ball Handler:** top 35% of AST%.
   - Players in the top quartile of 3PA rate skip the next two:
     - **Slasher:** top 30% of rim + drive + FT rate.
     - **Athletic Finisher:** top 25% of dunk + alley-oop + cut + rim share.
   - Shooters, meaning players above the median 3PA rate:
     - **Stationary Shooter:** corner-heavy and below-median USG%.
     - **Movement Shooter:** above-median pull-up + step-back share.
     - **Off Screen Shooter:** every other shooter.
   - Remaining players get the family whose score clears its cut point by the largest margin.

The proxy names follow S2, but the proxy measures something different for two roles. "Movement Shooter" here means off-the-dribble shooting. "Off Screen Shooter" is the shooter left over, not a measure of screens. Before 2010–11, pull-up and step-back labels are missing or sparse. The median off-the-dribble score sits at its floor value, so every shooter clears that cut, and Off Screen Shooter is empty from 2004–05 to 2009–10.

### Rule revisions before this build

A development build showed implausible assignments, and three rule changes were made before the final build:

| Change | Problem it fixed |
| --- | --- |
| Shot Creator is checked before Secondary Ball Handler | Durant was a Secondary Ball Handler |
| The finisher score uses rim share instead of assisted rim share, and top-quartile 3PA shooters skip Slasher and Finisher | Korver and Klay Thompson were Athletic Finishers in some seasons |
| Versatile Big is checked first, and Stretch Big needs a league-wide 3PA floor | Giannis was a Stretch Big in 2013–16 |

The revision added two `CUT_QUANTILES` entries:
- `big_stretch_floor`, at the 0.40 quantile of all players' 3PA rate.
- `gw_volume3`, at the 0.75 quantile of guards' and wings' 3PA rate.

Every existing quantile is unchanged.

The only criterion was whether named players' roles were plausible. No outcome metric was involved.

That review looked at all seasons, including 2023–26. Spec §7 says fitting rules are fixed before 2023-07-01, so this is a disclosed deviation, and it is also recorded in [spec §7](lebron-methodology.md#7-preregistered-evaluation-for-318). The rules are now frozen for #318.

After the independent review, two further changes were made without looking at role assignments: features are clipped at ±4, and play-in games are excluded. Clipping was there to remove archetypes with 1–5 players. Classic roles for the face-validity players did not change.

## `lebron-2026`: archetypes

- k-means with k = 12 on the parent's standardized pool, using k-means++ starts and the best of 20 restarts, with seed 315 + season.
- GMM posteriors keep those centroids fixed, with a shared diagonal variance and the parent's cluster shares.
- Archetypes are numbered `p00`–`p11`. The first parent orders them by 3PA rate and then AST%. Later parents inherit labels through the matching.

**Membership is nearly hard.** For qualified players, the median top probability is 0.993–0.9996 by season, and 52–64% exceed 0.99. A shared diagonal variance in 22 dimensions, with no tempering, makes posteriors sharp. Expect #318's hard-against-soft ablation to differ mainly for players between archetypes, and through as-of padding. No temperature was tuned, because any choice would need a criterion that #318 owns.

**Label persistence is approximate.** Between consecutive parents, the matched centroid moves 0.5–1.6 z units on average, with a maximum of 4.8. In 0–5 of 12 archetypes per refit, the matched centroid is not the nearest one. Archetype identity carries over roughly, not exactly. After clipping, the smallest archetype holds 1.7% of a parent's pool.

## Clocks and output

The build is private and stored under `data/processed/lebron-roles-v3/` (gitignored):

- **`descriptive.parquet`:** one row per player-season, 11,068 rows. Each row has the season-long features, the classic role and `p00`–`p11`.
- **`asof.parquet`:** one row per player-game from 2005–06, 565,594 rows. Each row is built from that season's earlier games in (game date, game id) order, as in `asof_sql`:
  - Below 100 minutes, the current season is ignored.
  - Above 100 minutes, membership is padded toward the player's prior-season descriptive membership with weight m / (m + 500).
  - A player with no prior season is padded toward the parent's role shares.
  - Classic membership (`c00`–`c11`) is that padded mix of one-hot roles. `classic_role` is its argmax.
- **`parents.json`**, also copied into the summary JSON.

Appending later games never changes an earlier row; a test checks this. Play-in games have no as-of rows, so consumers carry the latest membership forward for them.

**Known exception.** The source dates the resumed protested Heat–Hawks game (`0020700367`) to 2007-12-19, but its last 51.9 seconds were played on 2008-03-08. So the as-of rows of the 23 players in that game, from 2007-12-20 to 2008-03-08, include under a minute of play from the future. One of them, Shawn Marion, has two games on that date. The effect is negligible, and the build leaves it as is.

## Results

**Coverage.** Every season from 2004–05 to 2025–26 is covered. That is 442–606 players per season, of whom 326–385 qualify with 500 or more minutes. BBall Index roles start in 2013. Detail by season is in the JSON.

**Stability.** These figures cover qualified players in consecutive seasons, 264–311 pairs per season.
- The same classic role recurs at a rate of 0.52–0.66, with a median of 0.58.
- The expected archetype agreement, Σ_k p_k(s) p_k(s+1), is 0.44–0.63, with a median of 0.54. This includes refit and matching noise.

**Separation of box rates.** The table gives the R² of per-36 box rates on role membership, for qualified players in the same season:

| Rate | Classic (min–max) | Archetype soft (min–max) |
| --- | --- | --- |
| Points | 0.22–0.46 | 0.24–0.52 |
| Assists | 0.77–0.84 | 0.56–0.75 |
| 3PA | 0.55–0.71 | 0.68–0.82 |
| Offensive rebounds | 0.65–0.78 | 0.75–0.82 |
| Rebounds | 0.55–0.67 | 0.61–0.75 |
| Blocks | 0.41–0.56 | 0.46–0.63 |
| Turnovers | 0.37–0.56 | 0.39–0.55 |
| Steals | 0.06–0.25 | 0.05–0.29 |

This is in-sample and partly circular:
- AST%, 3PA rate and OREB% are themselves role inputs.
- Rebounds depend partly on OREB% and height.
- Blocks, steals, turnovers and points are not inputs, although USG% relates to points.

With 12 groups and about 350 players, the R² from chance alone is about 0.03. Steals, at a minimum of 0.05–0.06, are barely above it. The real test is the #318 padding ablation, archetype padding (ii) against league padding (iii).

**Role mix.** Every role has qualified players in every season, with two exceptions:
- Off Screen Shooter is empty in 2004–10, for the reason given above.
- Stretch Big is empty in 2013–14, and has 1–8 players a season before 2014–15. That is consistent with the era.

**Face validity.** These are qualified seasons, with the classic role and the number of seasons in it:

| Player | Roles |
| --- | --- |
| LeBron James | Primary Ball Handler 22 |
| Russell Westbrook | Primary Ball Handler 18 |
| Steve Nash | Primary Ball Handler 9 |
| Luka Dončić | Primary Ball Handler 8 |
| Shai Gilgeous-Alexander | Primary Ball Handler 5, Shot Creator 2, Slasher 1 |
| Stephen Curry | Primary Ball Handler 11, Shot Creator 5 |
| Kevin Durant | Shot Creator 17, Primary Ball Handler 1 |
| Carmelo Anthony | Shot Creator 15, Movement Shooter 2 |
| Kobe Bryant | Shot Creator 9, Primary Ball Handler 2 |
| Dirk Nowitzki | Shot Creator 9, Stationary Shooter 4, Off Screen Shooter 2 |
| Klay Thompson | Movement Shooter 12, Athletic Finisher 1 |
| Kyle Korver | Movement Shooter 8, Off Screen Shooter 6, Stationary Shooter 2 |
| Rudy Gobert | Roll & Cut Big 11, Versatile Big 1 |
| DeAndre Jordan | Roll & Cut Big 14, Versatile Big 2 |
| Dwight Howard | Post Scorer 9, Roll & Cut Big 4, Versatile Big 4 |
| Nikola Jokić | Primary Ball Handler 6, Versatile Big 5 |
| Giannis Antetokounmpo | Versatile Big 13 |
| Shaquille O'Neal | Versatile Big 6, Roll & Cut Big 1 |

Some assignments remain questionable:
- Shaq is a Versatile Big rather than a Post Scorer, because his AST% is high for a big and Versatile is checked first.
- Dirk falls out of the big pool, because the big score penalizes 3PA rate.
- Jokić moves to Primary Ball Handler once his AST% passes the guard cut.

## Falsification (#315)

The roles are moderately stable. They separate most box rates well beyond the chance level of about 0.03, including blocks, turnovers and points, which are not inputs. Steals are the exception. They are not yet falsified. The issue's test remains the #318 padding ablation. If archetype padding does not beat league padding, record the roles as a documented gap.

## Reproduction

```sh
uv run python -m bil.models.lebron.roles --out data/processed/lebron-roles-v3 \
    --summary docs/research/lebron-roles-v1.json
```

- The build takes about 75 seconds on the maintainer's Mac mini.
- It writes to a `.partial` directory and renames it on success.
- The manifest records the contract (`lebron-roles-issue-315-v2`) and every constant, including `z_clip` and the game prefixes. Its outputs are identical to the reviewed v2 build.
- Sums use ordered aggregation, and a full replay into `/tmp` produced a byte-identical manifest.
- The manifest records the code's SHA-256 and has no timestamp. Its own SHA-256 is `7dfa280f6d24698b60596cf46582738c7b3b09a8e9434b14774ef14a5ab893ed`.

## Aligned build (#382, Experimental)

`--aligned` changes only the as-of prior membership. It re-scores the player's latest season in the parent window (*s*−3 to *s*−1) under parent *s*, so every blended membership uses one centroid basis. A player who missed *s*−1 keeps a prior. The build also writes `rescored.parquet`, which holds each window season scored under parent *s*; the aligned box prior pools it. Parent *s* is fit on ended seasons only, so the re-scoring stays as-of.

```sh
uv run python -m bil.models.lebron.roles --out data/processed/lebron-roles-v4-aligned --aligned
```

- `descriptive.parquet` and `parents.json` are byte-identical to v3. The manifest has its own contract, `lebron-roles-issue-382-aligned-v1`.
- The lookback takes the latest window season, even a short one, as v3's any-*s*−1 rule does.
- With a prior: 496,947 of 565,594 as-of rows, against 489,579 in v3. The extra 7,368 rows are mostly returns after a missed season.
- Manifest SHA-256 `b17f669bc31dc2822f3a3fbd6601d8bdc7450fdfe17d031a8eb0dbf3ab6adc32`.
- [lebron-upstream.md](lebron-upstream.md) has the development comparison. The reference keeps v3.
- Not changed: #382 also notes that the untempered GMM gives near-hard memberships (median top probability 0.993 or more). Tempering is a separate method change and was not tested.
