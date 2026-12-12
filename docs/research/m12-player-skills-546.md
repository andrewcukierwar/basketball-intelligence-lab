# M12 daily as-of player skills (#546, for #548)

**December 12, 2026 · Original design · retrospective development replay on pinned historical artifacts · no prospective claim**

Module: `src/bil/models/m12_skills.py` (`bil.models.m12_skills`). Tests:
`tests/test_m12_skills.py`. This note records the design, the chronological
evaluation, and the reproducible commands. No external EPM data is read;
skill history is the internal box/chart record only (#297/#307 lineage).
Availability and tonight's matchup stay separate (#548 owns them).

## State contract

One neutral state per player per origin (Eastern midnight on the rating
date, `bil.evaluation.eligibility.eastern_origin`), for 17 channels:

| Family | Channels | Rate / exposure |
| --- | --- | --- |
| Shooting fractions | `fg2_pct`, `fg3_pct`, `ft_pct`, `fg3_share` | makes/attempts, 3PA/FGA |
| Chart zones | `rim_pct`, `midrange_pct`, `rim_share`, `midrange_share` | chart makes/attempts by zone; rim/mid attempts over known-zone attempts |
| Creation / usage per 36 | `fga_per_36`, `fta_per_36`, `ast_per_36` | count per 36 minutes |
| Turnovers/rebounds/defence per 36 | `tov_per_36`, `oreb_per_36`, `dreb_per_36`, `stl_per_36`, `blk_per_36`, `pf_per_36` | count per 36 minutes |

Every channel names its numerator and exposure in code
(`channel_observation`); a missing component yields a null rate, never a
measured zero, and a zero denominator yields a null rate with zero
exposure. Each arm reports the rate, a Beta/Gamma-Poisson posterior
standard deviation, a 90% talent interval, its own exposure, and a
fallback flag. Chart team heaves are excluded from zone denominators
(1,088 in 2025-26); chart rows with unknown outcome/zone stay in an
explicit unknown bucket (≤503 attempts/season).

**Clock.** A prior game enters state only when both played and observed
dates are strictly before the rating date; same-day games never contribute
to each other. Prior-season sums are eligible running sums accumulated
under that clock (player, league and minutes alike), so a delayed
prior-season revision cannot leak into a later season's state before its
observed date. Delayed rows also cannot move last-appearance date/team,
the last-10 window, or decay reference dates backwards. The walk engine
is monotonic: backward advance/snapshot is refused. Pinned
`observed_date` equals played date, so all outputs are labelled
`retrospective_proxy_development` — historical proxies, not witnessed
pregame availability.

**Universe.** A player is in the prior-evidence universe at an origin when
they appeared in a regular-season game in the current season before the
origin or in the immediately prior season. Realized future participation
never defines the universe. Debuts (no prior appearance) are absent from
the universe but still scored with the cold league prior, keeping paired
comparisons on identical keys: 522 debut targets of 131,291 scored
(2021–25), and 99.4–99.6% of targets in-universe per season.

**No inferred injury.** Witnessed injury feeds in this repo cover only the
recent live era, so `injury_return_status` is
`unavailable_no_witnessed_injury_data` on every historical row. A separate
absence proxy (days since last prior appearance) is reported; it is not an
injury label, and coverage is not scored by injury-return status.

**Age.** The pinned birthdate ledger was captured in 2026, so strict age
(known before origin) is unavailable at every historical origin (0 of
131,291 targets). Age is used only as a labelled
`retrospective_capture_bound` proxy for scoring slices; missing/conflicting
records are missing attributes (613 targets), never zeros. Two priors are
fitted on the fit cohorts only: rookie (cold) age-band factors, applied
only with a strict age at the origin (hence never in these pins, where the
no-age league fallback stands); and veteran aging factors (observed rate
relative to each player's own career-to-date rate, by proxy age band),
published as a **descriptive proxy that is never applied at any origin**.

## Estimator and controls

Arms, all from strictly prior regular-season games:
`candidate_decay_shrunk` (exponentially day-decayed sums shrunk to the
lagged league rate), `prior_season` (strong control), `season_to_date`,
`career`, `career_shrunk` (career sums shrunk with the candidate's k, no
decay — the simplest shrunk control), `last_10`, `league_lagged`.
Per-channel half-life and shrinkage `k` are selected on targets from
**2019 and 2020 only** (history from 2018) over the frozen grid
half-life ∈ {none, 30d, 90d, 365d}, k ∈ {10, 50, 200} attempts (fractions)
or {2, 10, 50} 36-minute units (per-36), then frozen for 2021–25; no
retuning was done for the review fixes. Pre-trade evidence is preserved
(team is never a filter), and the trade slice flags only the **first game
after a trade** (target team ≠ last prior appearance's team; later games
on the new team are `false` by construction). When prior evidence shows a
minutes-role change (recent-10 mean minutes vs prior-season mean minutes
outside [0.5, 2.0]), player-arm SDs inflate by 1.5×. A query/target team
is **never** a forecast input: it only labels the retrospective trade
slice, and changing it cannot move any arm rate, SD or interval (tested).

Selected fit (2019–20 targets): fractions mostly 365d with k=10–50
(`fg3_pct`: no decay, k=200 — identical to `career_shrunk`); creation/usage
90d with k=2; rebounds/blocks 365d with k=2. Full table, fit NLL and
rookie/veteran age-factor evidence are in the evidence JSON (`fit` block).

## Scoring contract (identical supported paired keys)

A row enters a channel's scoring only when **every** arm has a rate on it;
otherwise it is excluded from all arms and counted
(`rows_excluded_any_arm_unavailable` = 0 on the pins, where a league
prior always exists). Arm NLL per unit is
sum(NLL)/sum(exposure) on that common cohort, and every paired NLL
contrast is **sum(candidate NLL − control NLL)/sum(exposure)** over the
identical paired rows — so the paired delta equals the arm difference
exactly (dev pooled `fg3_pct`: −0.0112106 either way). Paired MAE remains
an equal-row mean. Fallback arms (rate present via the lagged league
prior, flagged) are supported forecasts; unavailable arms are never
zero-loss or diluted into a denominator. Week-bootstrap intervals
resample complete Monday–Sunday Eastern weeks (10,000 draws, seed 535)
recomputing the same ratio/mean statistic.

**Loss-floor limitation.** Raw ratio arms can be exactly 0 or 1. The
binomial/Poisson loss clips fraction rates to [0.001, 0.999] and floors
per-36 rates at 0.001 (the #31/#32 `LOSS_EPSILON` convention), so a raw
0% control incurs a large but finite floored loss rather than an infinite
one. That is a scoring convention, not smoothing of the arm itself; do
not interpret raw-control losses at the floor as probability estimates.

## Chronological evaluation

Regular season only (`002`), scored next-game: binomial/Poisson NLL per
exposure unit, rate MAE, exposure-weighted MSE, talent- and
predictive-interval coverage. Dev pooled means 2021–22 **and** 2022–23.
Gold = 2023–24 and 2024–25 pooled; Silver = 2025–26 — all development
evidence, previously inspected, labelled as such.

Candidate minus prior-season NLL per exposure unit (negative = candidate
better); mean selection uses the dev pooled folds (2021–22 and 2022–23)
only, Gold and Silver descriptive. Cold coverage is the candidate's next-game 90% predictive
coverage on cold_0 rows in the dev folds only (2021–22 and 2022–23),
with the downstream holdback decision described below.

| Channel | Dev 2021–23 | Gold 2023–25 | Silver 2025–26 | Mean selection | Cold dev cov (n) |
| --- | --- | --- | --- | --- | --- |
| ast_per_36 | -0.1541 | -0.1223 | -0.1315 | candidate_decay_shrunk | 0.930 dev (n=213) |
| blk_per_36 | -0.0607 | -0.0736 | -0.0597 | candidate_decay_shrunk | 0.934 dev (n=213) |
| dreb_per_36 | -0.0664 | -0.1070 | -0.0623 | candidate_decay_shrunk | 0.953 dev (n=213) |
| fg2_pct | -0.0071 | -0.0072 | -0.0074 | candidate_decay_shrunk | 0.945 dev (n=201) |
| fg3_pct | -0.0112 | -0.0103 | -0.0122 | **simpler_career_shrunk (tie)** | 0.995 dev (n=200) |
| fg3_share | -0.0175 | -0.0161 | -0.0169 | candidate_decay_shrunk | 0.942 dev (n=207) |
| fga_per_36 | -0.1238 | -0.1394 | -0.1526 | candidate_decay_shrunk | 0.958 dev (n=213) |
| ft_pct | -0.0108 | -0.0128 | -0.0268 | candidate_decay_shrunk | 0.850 dev (n=187) **HELD BACK** |
| fta_per_36 | -0.1654 | -0.1866 | -0.1646 | candidate_decay_shrunk | 0.906 dev (n=213) |
| midrange_pct | -0.0178 | -0.0145 | -0.0150 | candidate_decay_shrunk | 0.984 dev (n=192) |
| midrange_share | -0.0115 | -0.0104 | -0.0174 | candidate_decay_shrunk | 0.966 dev (n=207) |
| oreb_per_36 | -0.0950 | -0.0953 | -0.0834 | candidate_decay_shrunk | 0.915 dev (n=213) |
| pf_per_36 | -0.0693 | -0.0652 | -0.0529 | candidate_decay_shrunk | 0.915 dev (n=213) |
| rim_pct | -0.0097 | -0.0113 | -0.0112 | candidate_decay_shrunk | 0.932 dev (n=192) |
| rim_share | -0.0126 | -0.0130 | -0.0136 | candidate_decay_shrunk | 0.918 dev (n=207) |
| stl_per_36 | -0.0527 | -0.0623 | -0.0863 | candidate_decay_shrunk | 0.897 dev (n=213) **HELD BACK** |
| tov_per_36 | -0.0749 | -0.0543 | -0.0624 | candidate_decay_shrunk | 0.930 dev (n=213) |

Selection includes `last_10` and `league_lagged` paired intervals and the
`career_shrunk` control for every channel (evidence JSON
`selection_table`). Conclusions, restated accurately: decay+shrinkage
beats every simple control including the shrunk career on 16 of 17
channels in dev, but the margin over `career_shrunk` is very small for
shooting fractions (e.g. −0.0004 NLL/unit for `fg2_pct`/`rim_pct`); for
`fg3_pct` the selected candidate *is* no-decay, its delta against
`career_shrunk` is exactly 0, and the simpler identical control is kept
on the tie. Gold/Silver signs vs prior-season agree with dev on all
channels (descriptive only, never fed selection).

Intervals: predictive 90% coverage (talent + next-game sampling) is
0.85–0.93 by channel on dev pooled (`fta_per_36` lowest at 0.847);
talent-interval coverage against a single game's realized rate is
0.08–0.27, as expected — the talent interval is not a next-game prediction
interval, and the scorer reports both so the two are never conflated.

## Coverage by breakdown (pooled 2021–25, candidate)

`slice_breakdowns_pooled` now carries, per channel and dimension, paired
rows, candidate/prior-season NLL, exposure, and candidate talent- and
next-game predictive-interval coverage with denominator rows, for:
skill (each channel), age band (retrospective proxy), supported-history
exposure bucket (cold_0 / 1_4 / 5_19 / 20_plus covered games), trade
(first game after trade vs not), minutes-role change, universe/debut,
absence proxy (explicitly not injury), and injury-return status
(single value `unavailable_no_witnessed_injury_data`, predictive coverage
null by construction — no witnessed injury data exists in the pins to
condition on). Highlights: predictive coverage is flat across age bands
(0.92–0.94 for `ast_per_36`), across trade status (0.925 first-game-after-
trade vs 0.922 otherwise), and across absence-proxy gaps; exposure
buckets show pooled cold_0 coverage 0.868–0.986 by channel
(descriptive; `ft_pct` lowest — see the dev-based decision below).

**Weak cold intervals / downstream uncertainty.** Mean selection and
the downstream uncertainty decision are separate. The decision rests
**exclusively on dev evidence (2021–22 and 2022–23)** in
`uncertainty_evidence_dev`; pooled Gold/Silver breakdowns are descriptive
only and never feed it (Gold/Silver mutation-invariance is regression-
tested). A channel is held back — reported as uncertified, never as
certified — if either cold bucket fails separately: fewer than 30 dev
denominator rows in cold_0 *or* in 1_4, or observed dev predictive
coverage below the nominal 0.90 level in either bucket. On these pins,
with every bucket at n≥187, exactly two channels are held back:
`ft_pct` (cold_0 dev coverage 0.850, n=187) and `stl_per_36` (0.897,
n=213, just below nominal). All other channels are dev-supported
(no holdback) — a statement about dev evidence, not certification of
future coverage. Consumers must honour `uncertainty_selection` per
channel; the mean recommendation does not endorse the SD. In the
pregame export the same per-channel status travels with every row
(`selected_<channel>_uncertainty_status`); before the 2023-07-01
cutoff it is `no_certification_pre_cutoff` on every channel.

### Counting games with evidence (#589)

Version 2 counts a game for a channel only when the denominator is positive.
A player who took no free throws still appeared, and positive minutes support
a measured zero for attempts per 36. The game supplies no evidence about
free-throw accuracy. The same rule applies to player and league totals,
the last ten games with evidence and the history buckets.

In the original dev sample, up to 429 of 755 rows in the 1–4 game bucket for
free-throw accuracy could have counted games without exposure. Corresponding
upper bounds were 260/927 for midrange accuracy, 221/927 at the rim, 195/755
for threes and 140/755 for twos. These figures describe possible overlap.
The replay moved cold free-throw coverage from 39/52 to 159/187 and left
604 rows in the 1–4 bucket. The 1–4 offensive rebound coverage is close to
the threshold at 0.90066 on 755 rows.

All 17 selected half-lives, shrinkage constants, mean recommendations and
uncertainty decisions matched the original run. Individual estimates and
losses can change. For example, fit loss per unit for turnovers per 36
went from 1.119742 to 1.119738.

## Outputs: scoring CSV vs true pregame export

- **Scoring CSV** (`--scoring-output`, alias `--state-output`): every row
  carries `row_kind=scoring_realized_appearance_diagnostic`. Rows are
  keyed to appearances that actually occurred (scorer targets) for
  review/diagnostics. **Never consume its membership as a pregame roster
  or universe.**
- **Pregame daily export** (`--pregame-origin` + `--pregame-output`, or
  `build_pregame_daily_export`): one row per player in the
  prior-evidence universe at the user-supplied origin — no realized team
  or game (`team_id` empty, `team_source=none_no_realized_team_or_game`),
  all arms' rates/SDs per channel plus the selected arm's rate/SD/interval
  and `selection_label`, plus a per-channel
  `selected_<channel>_uncertainty_status` column (dev-supported or
  held-back-uncertified; `no_certification_pre_cutoff` before the cutoff,
  withheld if no status map is supplied). Age proxy and proxy band are
  dropped from this pregame CSV (the scoring CSV keeps them). Selection
  is dev-derived and admissible only at origins on/after **2023-07-01**;
  earlier origins are refused a selection map and publish the candidate
  provisionally (`unselected_candidate_provisional_no_post_dev_selection_at_origin`),
  and origins not after the fit outcomes (2020 season) are refused
  outright. Real example run: origin 2023-10-01 → 539 players, selected
  arms = candidate everywhere except `fg3_pct=career_shrunk`; `ft_pct`
  and `stl_per_36` carry the held-back uncertainty status.

For each channel, read `selected_<channel>_exposure` in the selected arm's
units, `selected_<channel>_covered` as the number of prior games with
positive exposure, and `selected_<channel>_fallback` to distinguish a
prior estimate from player support. The 2023-10-01 export flagged 47 of
9,163 player-channel estimates as fallbacks. The scoring file also carries
`candidate_<channel>_fallback`. A CLI selection at or after the cutoff
requires both 2021 and 2022 in `--seasons` and in the loaded data.
An unsupported fitted half-life raises an error.

## Reproducible commands

```bash
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_skills.py -q
EV=$(mktemp -d /private/tmp/bil546-final.XXXXXX)
python -m bil.models.m12_skills --data-root "$ROOT/data" \
  --output "$EV/evidence.json" --scoring-output "$EV/scoring-diagnostic.csv" \
  --pregame-origin 2023-10-01 --pregame-output "$EV/pregame-2023-10-01.csv"
```

The loader verifies, before any read: box player/team logs against
`bil.models.lebron.luck.BOX_PINS` (seasons 2018–2025) and the age ledger
manifest + parquet hashes inside `load_pinned_age_records`. For the #485
features pin, each season's manifest SHA-256 is **recorded only** in the
evidence (not checked against an external pin, as in #554 — the manifest
is self-referential for the shot file); what is checked is the pilot
lineage (`pilot_manifest_sha256` against `season_sources()`) and
`shot.parquet` against the manifest's own shot digest. Any checked
mismatch fails closed. The #589 replay took 85 seconds and 0.35 GiB peak
memory with two threads. Each output requires a new file. The evidence
records the module SHA-256
`7520ec85e4ae1482dcf2ee1a16817a0647e204c6fe1bf1ccaa2b1f6fdd51e197`.
The run's JSON SHA-256 was
`d6346ea87ed441499aca92890ca9c0b708c04183091dea4eb1efe0ec41099dc1`.
Timing and memory fields can change across runs.

## Limitations and follow-ups

- Historical proxies throughout: observed dates, box captures and
  birthdates are retrospective; nothing here is witnessed pregame
  evidence, and Gold/Silver are inspected development folds, not
  prospective evidence. A forward-only claim needs a fresh window.
- Strict age is unavailable historically; rookie factors are inert until
  a strict-age source exists, and veteran factors are descriptive only
  (never applied; no-age fallback stands). Injury-return scoring is
  unavailable (no witnessed injury data in the pins); the absence proxy
  must not be relabelled as injury by consumers.
- Raw-control loss floor (above): floored losses for 0%/100% raw rates
  are a scoring convention inherited from #31/#32.
- Regular season only; playoffs are excluded from both history and
  targets. Players absent from all prior evidence (true debuts, signings
  who have never appeared) are outside the published universe until
  their first appearance is observed — pregame exports inherit this.
- `last_10` follows played-date order under the delayed-row guards;
  genuinely delayed revisions are handled by eligibility arrival for
  sums and by game-date guards for recency state.
- The candidate's grid is coarse by design (no per-channel DE fit as in
  #32); a finer earlier-cohort fit is a follow-up, not a tuning pass on
  2021–25.
