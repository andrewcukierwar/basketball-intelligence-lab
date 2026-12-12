# Dated player-line baselines and a DNP-aware scorer (#557, M12.5.1)

Parent #48. Implementation: `src/bil/models/m12_player_lines.py`
(`m12-player-lines-issue-557-v1`), tests `tests/test_m12_player_lines.py`.
Evidence class: **retrospective proxy development evidence** under
[m12-contract.md](m12-contract.md). It extends the #309 neutral forecasts
([darko-followup-results.md](darko-followup-results.md)) into the common
evaluation surface for #558/#559. No adoption or replacement claim is made
from these inspected development seasons.

**Verdict (falsification rule applied).** Retain **`neutral_309`** as the
primary baseline for all four statistics: the recent-rate candidates lose
to it on paired Monday-week MAE in Gold pooled (below), and the
per-possession variant gains at most 0.014 points MAE over per-minute at
identical minutes and pace — well under the contract's 1% practical floor
for a replacement — with the Silver conditional points contrast reversing
sign. The recent arms do beat the `league_prior` control everywhere, so
league remains only a fallback. No roster, minutes, pace or outcome-
availability change is allowed to masquerade as skill: all arms share one
row's #39 minutes, pace proxy and sample basis, and the scorer raises on
any mixing (see below).

## Design

- **Pool (historical proxy, never a verified roster).** For each scheduled
  regular-season team-game on Eastern date `D`, candidates are #309's
  `pregame_roles` recent-team pool: players in the team's last ten strictly
  earlier games whose last team before `D` is this team. The pool is fixed
  before outcomes are seen; participants outside it are counted as omitted
  (below), never back-filled. Rows carry
  `eligibility_basis="historical_proxy_recent_team"`,
  `playing_probability` null with basis `unsupported_historical_proxy_only`,
  and the proxy play probability in a separate column.
- **Minutes and pace (fixed across arms).** Expected minutes are frozen #39
  `project_minutes` (last-ten strictly earlier team games, rescaled to 240);
  conditional minutes are #309 role minutes given playing. Projected pace
  is the #309 proxy (mean of both teams' last-ten strictly earlier observed
  paces, fallback 100), *not* the #552/#553 true-possession pace; the
  per-possession arm's forecast possessions are `minutes/48 × pace`.
  Per-minute arms are not pace-free in level: following #309 they scale
  per-36 rates by `pace/100` (anchor: 100 possessions per 48), identical
  across arms on a row so matched comparisons are fair, but a level
  convention rather than a possession conversion — only the
  per-possession arm converts minutes into forecast possessions.
- **Arms.** `neutral_309` (frozen Kalman per-36 rates via `box_rates`, the
  exact #309 loaders), `recent_per_minute` (last ten regular appearances
  strictly earlier, per-36, league fallback per statistic),
  `recent_per_possession` (same window per pinned player `poss`), and
  `league_prior` (expanding strictly-earlier league per-36). League and
  recent rates use only dates `< D`; the tracker advances only on dates
  `< D`; pace history is appended only after each date.
- **Samples.** `conditional_on_playing` (participated rows vs conditional
  means), `historical_proxy_all` (whole proxy pool vs unconditional means;
  nonappearances scored 0 *by proxy assumption*, counted separately), and
  `eligible_roster` (verified basis only; zero only on an explicit DNP
  label, unknowns excluded and counted). `score_forecasts` raises on mixed
  bases or duplicate keys; the history has no verified roster basis, so the
  eligible sample is reported unavailable with zero rows — never imputed.
- **Neutral-parent clock.** The Kalman parent was trained through
  2023-07-01, so neutral scores on 2021–22/2022–23 are labelled
  not development-valid in the evidence; Gold/Silver are inspected
  development evidence after that cutoff. Every evidence set carries
  `neutral_309_clock` (`parent_train_cutoff`, `diagnostic_only`,
  `diagnostic_only_seasons`) and every exported CSV row carries
  `neutral_parent_train_cutoff` + `neutral_diagnostic_only` (74,875 rows
  flagged: the 2021–22 and 2022–23 candidate rows), so #558/#559 cannot
  silently consume dev-fold neutral means as valid frozen-parent evidence.

## #309 reproduction (2024–25 matched panel)

Reproduced exactly at published rounding on the 38,405-row proxy panel
(no pinned-input drift):

| Stat | Published RMSE | This module | Diff |
| --- | ---: | ---: | ---: |
| Points | 6.5285 | 6.528496 | −0.000004 |
| Rebounds | 2.6583 | 2.658314 | +0.000014 |
| Assists | 1.8346 | 1.834561 | −0.000039 |
| Threes | 1.1487 | 1.148669 | −0.000031 |

The original `bil.models.darko.box_forecast` replay on the same pins gave
identical values (e.g. points 6.5284955646594), and the #309 counts match:
25,673 participated rows, 12,732 non-participating proxy rows (12,729
nonappearances + 3 zero-minute appearances), and 630 omitted participants
in 2024–25 (636 in 2023–24; 1,266 across both, as published).

## Coverage (regular season, per season)

| Season | Games | Candidate rows | Participated | Proxy nonapp. | Omitted | Participant check |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 2021–22 | 1,230 | 37,952 | 25,372 | 12,578 | 664 | ok |
| 2022–23 | 1,230 | 36,923 | 25,312 | 11,609 | 580 | ok |
| 2023–24 | 1,230 | 38,099 | 25,763 | 12,334 | 636 | ok |
| 2024–25 | 1,230 | 38,405 | 25,673 | 12,729 | 630 | ok |
| 2025–26 | 1,230 | 38,187 | 26,026 | 12,159 | 623 | ok |

Participated + omitted equals all positive-minute box rows in every season
(checked in the evidence). Unknown actual components: 0 in all seasons.
Eligible-roster rows with a verified basis: 0 (unavailable sample).

## Results: historical-proxy MAE (unconditional means)

Monday-week paired intervals (10,000 draws, seed 535) are in the evidence
JSON; point MAE is shown. Recent arms beat league everywhere; neutral
beats recent everywhere on points.

| Set | Stat | Neutral | Recent/min | Recent/poss | League |
| --- | --- | ---: | ---: | ---: | ---: |
| 2021–22 | points | 4.494 | 4.502 | 4.500 | 4.918 |
| 2021–22 | rebounds | 1.867 | 1.883 | 1.883 | 2.151 |
| 2021–22 | assists | 1.155 | 1.169 | 1.168 | 1.375 |
| 2021–22 | threes | 0.709 | 0.709 | 0.709 | 0.818 |
| 2022–23 | points | 4.587 | 4.618 | 4.612 | 5.093 |
| 2022–23 | rebounds | 1.833 | 1.847 | 1.843 | 2.127 |
| 2022–23 | assists | 1.179 | 1.195 | 1.193 | 1.411 |
| 2022–23 | threes | 0.716 | 0.721 | 0.719 | 0.833 |
| 2023–24 | points | 4.278 | 4.312 | 4.307 | 4.777 |
| 2023–24 | rebounds | 1.740 | 1.757 | 1.755 | 2.030 |
| 2023–24 | assists | 1.165 | 1.185 | 1.183 | 1.375 |
| 2023–24 | threes | 0.689 | 0.696 | 0.695 | 0.801 |
| 2024–25 | points | 4.496 | 4.520 | 4.515 | 4.934 |
| 2024–25 | rebounds | 1.830 | 1.851 | 1.848 | 2.101 |
| 2024–25 | assists | 1.199 | 1.216 | 1.214 | 1.394 |
| 2024–25 | threes | 0.735 | 0.741 | 0.739 | 0.839 |
| Gold pooled | points | 4.388 | 4.417 | 4.412 | 4.856 |
| Gold pooled | rebounds | 1.785 | 1.804 | 1.802 | 2.066 |
| Gold pooled | assists | 1.182 | 1.201 | 1.198 | 1.384 |
| Gold pooled | threes | 0.712 | 0.718 | 0.717 | 0.820 |
| Silver 2025–26 | points | 4.604 | 4.623 | 4.609 | 5.024 |
| Silver 2025–26 | rebounds | 1.842 | 1.858 | 1.852 | 2.082 |
| Silver 2025–26 | assists | 1.228 | 1.243 | 1.238 | 1.408 |
| Silver 2025–26 | threes | 0.745 | 0.748 | 0.745 | 0.847 |

Gold-pooled RMSE (proxy): points 6.411 / 6.495 / 6.492 / 6.914;
rebounds 2.600 / 2.631 / 2.631 / 2.974; assists 1.821 / 1.850 / 1.848 /
2.105; threes 1.121 / 1.146 / 1.146 / 1.232 (neutral / recent-min /
recent-poss / league). Conditional-on-playing MAE follows the same
ordering (Gold pooled points 4.675 / 4.726 / 4.721 / 5.533).

## Paired contrasts (proxy sample, MAE, Monday-week 95%)

- **Recent/min − league:** negative in every set and statistic, intervals
  wholly below zero (Gold pooled points −0.439 [−0.470, −0.407]; Silver
  points −0.402 [−0.454, −0.342]). League is a fallback, not the baseline.
- **Recent/poss − recent/min (identical minutes and pace):** −0.001 to
  −0.014 MAE in Gold/Silver proxy samples with intervals mostly below
  zero, but 2021–22 intervals span zero and the Silver *conditional*
  points contrast reverses (+0.003 [−0.002, +0.008], MSE +0.225). All
  gains are ≪1% relative — below the contract replacement floor — so the
  simpler per-minute recent baseline is retained if the recent family is
  used downstream; neutral is retained overall.
- **Recent/min − neutral:** positive in Gold pooled for every statistic
  with intervals above zero (points +0.029 [+0.020, +0.039]; rebounds
  +0.019; assists +0.018; threes +0.006), and in Silver proxy for every
  statistic including points (+0.0187 [+0.0027, +0.0347] for per-minute).
  The inconclusive Silver intervals belong to the *per-possession*
  contrasts (points +0.005 [−0.011, +0.020]; threes interval spanning
  zero), not to a per-minute win. On the dev folds neutral is not
  development-valid (`neutral_diagnostic_only`), so those contrasts are
  diagnostic only.

## Count scores (Poisson log score)

Every scored cell also reports `poisson_log_score` (mean log pmf, higher
is better; `poisson_nll` is its negation) under the labelled assumption
of independent Poisson counts with the arm mean as rate — variance =
mean, no overdispersion — a diagnostic proper score on identical matched
samples (same `n` for every arm), not a calibrated distribution. Zero
means are floored at the declared `POISSON_FLOOR = 1e-6` and floored
predictions are counted (`n_poisson_floored`). Paired week intervals for
the log-score delta are in the evidence JSON.

Proxy-sample log scores (neutral / recent-min / recent-poss / league):

| Set | Stat | Neutral | Recent/min | Recent/poss | League |
| --- | --- | ---: | ---: | ---: | ---: |
| Gold pooled | points | −4.1799 | −4.3052 | −4.3082 | −4.4640 |
| Gold pooled | rebounds | −2.2005 | −2.2495 | −2.2507 | −2.4372 |
| Gold pooled | assists | −1.5991 | −1.6562 | −1.6564 | −1.7922 |
| Gold pooled | threes | −1.0643 | −1.1382 | −1.1386 | −1.2034 |
| Silver | points | −4.4261 | −4.5234 | −4.5229 | −4.6825 |
| Silver | rebounds | −2.2717 | −2.3164 | −2.3158 | −2.4819 |
| Silver | assists | −1.6560 | −1.7097 | −1.7100 | −1.8375 |
| Silver | threes | −1.1123 | −1.1890 | −1.1891 | −1.2464 |

The ordering agrees with MAE/RMSE: neutral best, recent arms next,
league last. Paired recent/min − neutral log-score deltas are below zero
in Gold pooled for every statistic (points −0.125 [−0.156, −0.098];
rebounds −0.049; assists −0.057; threes −0.074) and in Silver including
points (−0.097 [−0.136, −0.065]). Per-possession is *not* supported by
the count score: Gold-pooled proxy points delta −0.0029 [−0.0051,
−0.0010] (worse), Silver proxy points +0.0005 [−0.0037, +0.0053]
(spanning zero), conditional Gold pooled ≈0 spanning zero and Silver
conditional points −0.0074 [−0.0146, +0.0016]. Floored predictions
(Gold pooled proxy): neutral and
league 1,950 per statistic (zero #39-minutes rows), recent/min 2,792
points and 13,286 threes (zero recent-window rates); conditional neutral
has none. Because zero-rate recent rows are exactly where the declared
floor bites, the count score is reported as a diagnostic alongside
MAE/RMSE — the retained-baseline verdict does not depend on it.

## Export for #558/#559

`player-lines.csv.gz` (189,566 rows, 52 columns; pregame fields only — no
actuals or participation) carries origin, game/team/opponent/player keys,
eligibility basis, supported playing probability (null historically) and
its basis, proxy play probability, conditional and #39 expected minutes,
pace proxy, recent-window opportunity counts, fallback flags,
`neutral_parent_train_cutoff` + row-level `neutral_diagnostic_only`, and
conditional + unconditional means for all four arms × four statistics.
Consumers must filter on `eligibility_basis` and must not pool samples;
`score_forecasts` enforces this in code.

## Limitations

- The historical pool is a recent-team proxy: nonappearance zeros are a
  labelled scoring assumption, not verified DNPs; omitted participants
  (580–664/season) are counted, not forecast, so proxy-sample errors are
  not eligible-roster errors.
- No verified historical roster basis exists in the pins, so the
  eligible-roster sample and supported playing probabilities await a
  dated roster source (#558/#559 inputs); the scorer already handles
  explicit DNPs and unknowns strictly.
- Pace is the #309 observed-pace proxy, not #552 true possessions, and
  per-minute levels inherit its `pace/100` anchor (see Design); recent
  rates are player-level across teams (no move adjustment); predictive
  quantiles are deferred (means only, per #557's criteria). The Poisson
  count score assumes variance = mean (no overdispersion) and its
  declared 1e-6 floor most affects zero-rate recent rows, so it is a
  matching diagnostic beside MAE/RMSE, not a calibrated distribution.
- All seasons are inspected retrospective development evidence; the
  neutral parent's 2023-07-01 cutoff makes its dev-fold scores
  diagnostic only.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
OUT=$(mktemp -d)
python -m pytest tests/test_m12_player_lines.py -q
python -m bil.models.m12_player_lines --data-root "$ROOT/data" \
  --output "$OUT/evidence.json" --forecasts-csv "$OUT/player-lines.csv.gz"
python -m bil.models.darko.box_forecast --raw "$ROOT/data/raw" \
  --processed "$ROOT/data/processed" --output "$OUT/bil-309-results.json" \
  --forecasts "$OUT/bil-309-forecasts.csv.gz"
ruff check . && ruff format --check .
mypy src
```

Reference run (2 threads, outputs outside the repo at
`$TMPDIR/m12-557-evidence-v2/`): evidence runtime 35.1 s in the JSON
(45.6 s wall); skills-benchmark SHA-256
`b463cbece9928035db75d4622343fea77740510b1ad8591a08557258ed43158f`
(recorded in the evidence; the loader enforces its 2023-07-01 cutoff);
every `BOX_PINS` player/team log for 2018–2025 verified by SHA-256 before
use, digests recorded in the evidence JSON. Focused tests: 14 passed in
`tests/test_m12_player_lines.py` (19 with the #309 follow-up tests).
