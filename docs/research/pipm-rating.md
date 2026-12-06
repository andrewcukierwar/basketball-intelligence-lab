# PIPM ratings: box prior, combination, team adjustment, carry and Wins Added (#331)

This implements [spec §3.3–§3.8 and §4](pipm-methodology.md) on top of #330's components ([pipm-onoff.md](pipm-onoff.md)). The code is `bil.models.pipm.rating`, and the machine-readable summary is [pipm-rating-v1.json](pipm-rating-v1.json).

**Evidence class.**

| Element | Evidence class |
| --- | --- |
| S5's box and combination coefficients, both shrinkage constants and the Wins Added formula | **Documented** |
| The form of both shrinkage steps, per-36 at league pace, GS% and r̄ | **Inferred** |
| `T-raw`, prior-season carry, the box-log fallback seasons and the GS% proxy | **Original** |
| `pipm-refit`, the other team rules and every ablation arm | **Experimental** |
| Every number below | **Experimental** |

No published PIPM, LEBRON or EPM value was read. `pipm-refit` fits only #28's independent RAPM labels, at dated origins before 2023-07-01.

## Pipeline

1. **boxPIPM (§3.3).** Inputs are regular-season box totals from `BOX_PINS`, without padding:
   - Per-36 inputs are per-possession rates times the league's possessions per 36 minutes, on the same clock.
   - Points are 2·2PM + 3·3PM + FTM.
   - GS% is starts over games with a known opening lineup (pilot). A player with no known lineup falls back to the league share of starts (**Original**, as in LEBRON's box prior).
   - MP is box-log minutes. #330's √(MP/3936) factor used the same minutes summed over stints with on/off rows, so the two differ only for player-seasons with no on/off row (4 on the season clock). `o_box_c` and `d_box_c` hold the possession-weighted re-centered values.
2. **Combination (§3.4)** of #330's √(MP/3936)-shrunk On/Off and AVG with the box prior: S5's weights for `classic`, and dated-parent weights for `refit`.
   - `refit` fits the box weights first and then the combination, by possession-weighted least squares against `issue-28-v1` labels with at least 250 possessions per side.
   - Each output season *s* uses the latest `extended` origin closing *s*−1 or earlier. From 2023–24 onward that is `extended@2023-06-13`, fit on 4,315 player-seasons.
   - 2004–05 and 2005–06 have no `refit` value.
3. **Second regression (§3.5):** (MP·x + K·T) / (MP + K), with K = 350 (offense) and 450 (defense).
   - On the season clock, T is the replacement level: −1.7 (offense) and −0.3 (defense).
   - On the as-of clock, T is the same arm's previous-season descriptive rating (carry). It is S5's replacement level for players with no previous rating, and for the `classic_nocarry` arm.
4. **Team adjustment (§3.6).** Each team stint gets one shift per side, so that 5 × the minute-weighted mean equals the team's rating relative to the league. A traded player's shift is the minute-weighted mean over his stints. The rules:
   - `T-raw`: canonical ledger, from #330's stint totals.
   - `T-sos`: plus the possession-weighted mean of the opponents' opposite-side box-log rating on the same clock. **Original:** opponent ratings come from the team box logs, and both sides are weighted by the team's own possessions.
   - `T-luck`: own and opponent FT and 3P revalued at league rates. **Original:** attempts and league rates come from the team box logs, divided by canonical possessions.
   - `T-pad`, as-of only: padded with X = 1,007.21 possessions toward the team's prior-season box-log rating.
   - `T-off`: none, optionally re-centered to a minute-weighted league mean of 0.
5. **Wins Added (§3.7)**, on the season clock:
   - r̄ is the mean of the luck-adjusted on-court ratings.
   - When r̄ − |PIPM|/2 ≤ 0 (a few tiny samples with no on-court points), r̄ falls back to the league rating (**Original**, to keep the Pythagorean form defined).
   - Every arm uses the luck-adjusted r̄, `classic_raw` included. Only `classic` and `refit` Wins Added are reported.
6. **Fallback seasons (§4).** 2003–04, 2011–12, 2013–14 and 2017–18 have no canonical rows. For each arm, the season gets that arm's own box-only descriptive rating, which serves only as the next season's carry target:
   - the box prior, with refit coefficients for `refit`, whose parents for these seasons are fit on canonical seasons only
   - the replacement second regression
   - the arm's team rule, from the team box logs
   - GS% from a proxy: the player ranks in his team's top five minutes in that game

   `refit` has no 2003–04 parent, so 2004–05 `refit` as-of ratings use replacement targets.

## Arms

The 13 arms are the #332 grid (spec §7). Each is materialized on both clocks, and each carries its own previous-season rating:

| Arm | Changes from `classic` |
| --- | --- |
| `classic` | Reference (luck-adjusted, shrunk, S5 weights, `T-raw`, no re-centering, carry) |
| `refit` | Dated-parent box and combination weights |
| `classic_raw` | Unadjusted On/Off and AVG |
| `classic_box` | Box prior alone, then the second regression and `T-raw` |
| `classic_pm` | Combination without the box term |
| `classic_tsos`, `classic_tluck`, `classic_tpad`, `classic_toff` | Team rule |
| `classic_toff_centered` | `T-off` with the final league re-centering |
| `classic_boxcenter` | Re-centered box prior |
| `classic_noshrink` | No √(MP/3936) factor |
| `classic_nocarry` | S5's replacement targets on the as-of clock |

## Output

The build is private and stored under `data/processed/pipm-rating-v1/`:
- `<season>.season.parquet` (9,559 player-seasons) and `<season>.asof.parquet` (1,390,999 player-cutoffs)
- `carry.parquet`, which holds each carrying arm's as-of targets.
  - A player without an as-of row at a cutoff has MP = 0, so his rating is his row in `carry.parquet` for that arm and season, or the replacement level if he has none (§3.8).
  - `classic_nocarry` has no rows.
- a manifest with:
  - every input digest (box logs, pilot starters, #330 outputs, #28 labels)
  - code hashes and the git commit
  - cutoff counts, parents, fallback seasons, runtime and peak memory

The issue named `data/processed/pipm/`; the build follows the repository's versioned-directory convention instead.

Each row has the features, the box values and #330's components. Per arm, it decomposes each rating into:
- the arm's box value, `<arm>_o_box` and `<arm>_d_box`
- the value after the second regression, `<arm>_o1` and `<arm>_d1`
- the team shifts, `<arm>_team_o` and `<arm>_team_d`
- the final `<arm>_o`, `<arm>_d` and `<arm>`, plus `<arm>_wa` on the season clock

Under `classic_toff_centered`, the final value also subtracts the league mean.

The full build took 18 seconds at a peak of 3.3 GB, as recorded in the manifest. That fits the 16-GB budget.

## Checks

The tests are in `tests/test_pipm_rating.py`:
- S5's combination and second-regression arithmetic, and the box-only, plus-minus-only and unshrunk arms
- the S5 boxPIPM expression against a hand calculation, and `refit` arms through their dated-parent coefficients
- `fill_carry`: same-arm carry, the arm's own fallback in box-log seasons, and no rows for `classic_nocarry`
- the team-adjustment invariant under `T-raw`, `T-sos` and `T-luck`, and equal shifts within a team
- minute-weighted shifts for a traded player
- final re-centering under `T-off`
- Wins Added against S5's formula, plus the degenerate fallback
- carry and no-carry targets, and finite values after 5 minutes with a wild box line
- recovery of known `refit` weights
- zero leakage of box features and team ratings when later games are appended

Build checks:
- No arm has a non-finite value on either clock.
- Wins Added sums to 901–913 per 82-game season (784–796 in the shortened 2019–20 and 2020–21). This matches the mechanical expectation for a centered league, (0.5 − 0.426) × about 12,300 player-games ≈ 910.
- The 2018–19 leaders by `classic` are plausible (Antetokounmpo +7.6, then Curry, George, Lillard, Harden and Durant).

## Falsification check (#331): drift before the team adjustment

This is the minute-weighted league mean of `classic` before the team adjustment, in points per 100:

| Seasons | Offense | Defense |
| --- | --- | --- |
| 2004–15 | −0.12 to +0.13 | −0.14 to +0.10 |
| 2016–22 | +0.42 to +1.02, mostly rising | −0.01 to +0.17 |
| **2023–26** | **+1.16, +1.07, +1.08** | +0.08 to +0.18 |

`pipm-classic`'s offensive drift exceeds #331's 0.5-point threshold from 2018–19 on. It exceeds it in all three 2023–26 seasons. The 2018 intercepts underpredict modern offenses, which are faster and shoot more threes. As preregistered, this is reported, and `pipm-classic` is not altered.
- The `T-raw` team adjustment absorbs the drift: the mean absolute offensive shift is 1.07–1.16 in 2023–26, against S5's "usually less than 0.5", while the defensive shift stays 0.17–0.23.
- `refit` drifts by at most 0.45 in absolute value in any season, and by −0.12 to −0.18 in 2023–26.
- `classic_boxcenter`, `classic_toff` and `refit` are already in #332's ablation grid.

**Early-season team shifts (as of, 2023–26).** The 99th percentile of |offensive team shift| for `classic` is 3.6–4.2 points in days 0–14 of a season (its first 15 cutoff days; maximum 5.8), against 1.7–1.9 later. This happens because `T-raw` imposes an unshrunk team rating after a few games. The preregistered `T-pad` arm cuts it to 1.1–1.3, though its later-season 99th percentile (1.7–2.0) is about the same as `classic`'s. Both are reported, and #332 scores days 0–14 separately.
