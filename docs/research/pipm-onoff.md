# PIPM player-level luck-adjusted On/Off and AVG (#330)

This implements [spec §3.1, §3.2, §3.5 (first step), §3.8 and §4](pipm-methodology.md) for the PIPM reference (#328). The code is `bil.models.pipm.onoff`, and the machine-readable summary is [pipm-onoff-v1.json](pipm-onoff-v1.json).

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| S6's luck arithmetic, the off-court identity and the On/Off signs | **Documented** |
| The defense off-court identity, the teammate FT% exclusion and the AVG sign | **Inferred** |
| The model-row rate ledger, stint handling, as-of padding and the zero rules | **Original** |
| Every number below | **Experimental** |

No published PIPM value, LEBRON value or EPM output was read.

## Inputs

All inputs are read-only and verified against their pins:
- **Canonical model rows**, regular season only, for the 19 canonical seasons (`season_sources`). They provide possessions, lineups and points.
- **#314's owned attempts** (`lebron-luck-v4`, manifest SHA-256 pinned), joined to the model rows. They provide the shooter, class and result of each on-court FT and three. No event parsing is repeated.
- **Pinned box logs** (`BOX_PINS`, games with a `002` prefix):
  - minutes (MP) from the season's player logs
  - prior-season team, opponent and league FT% and 3P% from the previous season's team logs (2003–04 for 2004–05)

## Output

The build is private and stored under `data/processed/pipm-onoff-v1/`. Each season has two files per clock, `<season>.<clock>.stint.parquet` and `<season>.<clock>.player.parquet`, plus a manifest with every input and output digest.

| Clock | Games | Cutoffs | Padding |
| --- | --- | --- | --- |
| `season` | All regular-season games | One, after the season | None (S6's season rates) |
| `half0`, `half1` | Even and odd game ids | One each | None; used for split-half stability |
| `asof` | Games strictly before the cutoff | Every regular-season game date | S7's X (24.11 FTA, 242.61 3PA) toward prior-season box rates, themselves padded toward the prior-season league rate |

**Stint rows** are per (cutoff, team, player). Each carries:
- the on-court counts and the team totals
- the four adjustments (`adj_o_ft`, `adj_o_3`, `adj_d_ft`, `adj_d_3`) and the adjusted on-court points
- `o_onoff`, `d_onoff`, `o_avg` and `d_avg`, each with a `_raw` twin
- the on-court ratings and MP

**Player rows** are per (cutoff, player). They hold possession-weighted means over the player's stints (offense weighted by offensive possessions, defense by defensive possessions), MP summed, and `shrink` = √(MP/3936). They also carry `<component>_shrunk` and `<component>_raw_shrunk`: S5's first regression (spec §3.5 step 1). The unshrunk columns are the diagnostic and the "none" arm of #332's preregistered shrinkage ablation.

The full build has 1,390,031 as-of player rows. In this run it took 12 seconds at a peak of 0.46 GB (observed with `/usr/bin/time`, not recorded in the manifest). Its manifest and summary carry the committed module's SHA-256.

## Checks

- **S6 worked example** (tests, through the module's SQL):
  - **Exact fixture (spec §3.1):** team totals are set so the code's rates equal S6's stated intermediates (489.7, 40.3% → 314.3, 785.9, 413.5). The code then gives +7.7, −35.1 and −18.1, adjusted totals of 5,522.6 and 3,114.4, and −115.5 for opponent threes (S6 prints −115.6 from an unrounded rate).
  - **Ratings, within 0.1:** ORTG on 114.86, O-On/Off 8.71 and DRTG on 104.11. The offense is 1.5 below raw. On defense, raw D-On/Off is −8.6 (±0.2, from the pinned points-allowed total) and the change is 7.3.
  - **From S6's raw inputs alone:** the adjustments are +7.85, −35.59, −18.35 and −115.54, against S6's rounded +7.7, −35.1, −18.1 and −115.6. The adjusted D-On/Off is then −1.15 against S6's −1.32, which is not checked because S6 rounds its possession shares.
- **Teammate exclusion:** flipping a player's own makes leaves his adjustments unchanged and changes his teammates'. A mutation check confirms this: removing the exclusion on court, or in the pool, fails the tests.
- **AVG signs:** O-AVG = ORTG on − league, and D-AVG = league − DRTG on. With no on-court possessions, On/Off and AVG are both 0; with no off-court possessions, On/Off is 0.
- **As-of padding:** the padded teammate and opponent FT rates equal (made + X·prior) / (attempts + X), with the team's prior rate. A team with no prior season uses the prior league rate.
- **Lineup accounting:** in every team-season, the on-court possessions over stints equal exactly 5 × team possessions, on both sides. The error is 0 in all 19 seasons.
- **Zero leakage:** a test appends later game days to a synthetic league and confirms that every earlier as-of stint and player row is unchanged. Prior-season inputs come only from the previous season's box logs.
- **Traded players:** a test confirms player rows are the possession-weighted means of the team stints, with MP summed.
- **Level:** on the season clock, defensive adjustments sum to exactly 0 league-wide, because each team's opponent rate is its own season rate. Offensive adjustments average −0.03 to +0.03 per 100, because of the teammate exclusion and the 3P regression.

## Stability (falsification check for #330)

Development seasons only (2004–05 to 2022–23).
- **Split-half:** even against odd games, for players with at least 500 possessions per side in each half.
- **Year-to-year:** consecutive canonical seasons, for players with at least 1,000 possessions per side in both. Pairs across the missing 2011–12, 2013–14 and 2017–18 seasons are skipped.

| Component | Split-half r, adjusted / raw | Year-to-year r, adjusted / raw |
| --- | --- | --- |
| O-On/Off | **0.443** / 0.403 | **0.421** / 0.394 |
| D-On/Off | **0.283** / 0.234 | **0.291** / 0.229 |
| Net On/Off | **0.305** / 0.226 | **0.364** / 0.307 |
| O-AVG | **0.562** / 0.517 | **0.437** / 0.421 |
| D-AVG | **0.531** / 0.469 | **0.417** / 0.375 |

The split-half sample is n = 4,997 player-seasons, and the year-to-year sample is n = 3,128 pairs.

The luck-adjusted components are more stable than the raw ones in all ten comparisons. The largest gains are on defense, where S6 argues players have the least control over opponent shooting. The falsification condition (no stability gain) is not met. These are point estimates without intervals, and they are descriptive diagnostics, not the #332 outcome evaluation.

## Not in this step

The following belong to #331:
- the box prior
- the combination
- the second shrinkage step
- the team adjustment
- prior-season carry
- Wins Added

Players with box minutes but no possessions on canonical rows have no row here. #331 treats their four components as 0 (§3.8 zero-possession rule) and takes their MP from the box logs. There are two such stints in 2004–05 and 2016–17 combined, each under 4 minutes. Each regular-season game date is a cutoff, so a game reads the cutoff equal to its own date. There is no cutoff after the last game.
