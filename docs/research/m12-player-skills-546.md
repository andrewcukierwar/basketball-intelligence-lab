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
observed date. The walk engine is monotonic: backward advance/snapshot is
refused. Pinned `observed_date` equals played date, so all outputs are
labelled `retrospective_proxy_development` — historical proxies, not
witnessed pregame availability.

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
injury label.

**Age.** The pinned birthdate ledger was captured in 2026, so strict age
(known before origin) is unavailable at every historical origin (0 of
131,291 targets). Age is used only as a labelled
`retrospective_capture_bound` proxy for scoring slices; missing/conflicting
records are missing attributes (613 targets), never zeros. Age-band
cold-start factors are fitted on the fit cohorts only and applied only
with a strict age at the origin — hence never in these pins.

## Estimator and controls

Arms, all from strictly prior regular-season games: `candidate_decay_shrunk`
(exponentially day-decayed sums shrunk to the lagged league rate),
`prior_season` (strong control), `season_to_date`, `career`, `last_10`,
`league_lagged`. Per-channel half-life and shrinkage `k` are selected on
targets from **2019 and 2020 only** (history from 2018) over the frozen
grid half-life ∈ {none, 30d, 90d, 365d}, k ∈ {10, 50, 200} attempts
(fractions) or {2, 10, 50} 36-minute units (per-36), then frozen for
2021–25. Pre-trade evidence is preserved (team is never a filter). When
prior evidence shows a minutes-role change (recent-10 mean minutes vs
prior-season mean minutes outside [0.5, 2.0]), player-arm SDs inflate by
1.5×. A query/target team is **never** a forecast input: it only labels
the retrospective trade slice, and changing it cannot move any arm (tested).

Selected fit (2019–20 targets): fractions mostly 365d with k=10–50
(`fg3_pct`: no decay, k=200); creation/usage 90d with k=2; rebounds/blocks
365d with k=2. Full table, fit NLL and age-factor evidence are in the
evidence JSON (`fit` block).

## Chronological evaluation

Regular season only (`002`), scored next-game: binomial/Poisson NLL per
exposure unit, rate MAE, exposure-weighted MSE, talent- and
predictive-interval coverage. Paired candidate-minus-control intervals
resample complete Monday–Sunday Eastern weeks (10,000 draws, seed 535).
Dev = 2021–22, 2022–23; Gold = 2023–24, 2024–25; Silver = 2025–26 — all
development evidence, previously inspected, labelled as such.

Candidate minus prior-season NLL per exposure unit (negative = candidate
better); the selection column uses the 2021–22 pooled folds only, Gold and
Silver are descriptive and never feed selection:

| Channel | Dev 21–22 | Gold 23–25 | Silver 25–26 | Selection (dev rule) |
| --- | --- | --- | --- | --- |
| ast_per_36 | -0.1964 | -0.1499 | -0.1673 | candidate_decay_shrunk |
| blk_per_36 | -0.0780 | -0.0917 | -0.0869 | candidate_decay_shrunk |
| dreb_per_36 | -0.0803 | -0.2218 | -0.0474 | candidate_decay_shrunk |
| fg2_pct | -0.0109 | -0.0151 | -0.0111 | candidate_decay_shrunk |
| fg3_pct | -0.0177 | -0.0141 | -0.0184 | candidate_decay_shrunk |
| fg3_share | -0.0226 | -0.0215 | -0.0196 | candidate_decay_shrunk |
| fga_per_36 | -0.1302 | -0.1714 | -0.1620 | candidate_decay_shrunk |
| ft_pct | -0.0129 | -0.0184 | -0.0319 | candidate_decay_shrunk |
| fta_per_36 | -0.1904 | -0.2226 | -0.1666 | candidate_decay_shrunk |
| midrange_pct | -0.0251 | -0.0239 | -0.0248 | candidate_decay_shrunk |
| midrange_share | -0.0131 | -0.0130 | -0.0201 | candidate_decay_shrunk |
| oreb_per_36 | -0.1129 | -0.1298 | -0.1004 | candidate_decay_shrunk |
| pf_per_36 | -0.1084 | -0.1202 | -0.0944 | candidate_decay_shrunk |
| rim_pct | -0.0134 | -0.0152 | -0.0156 | candidate_decay_shrunk |
| rim_share | -0.0164 | -0.0182 | -0.0191 | candidate_decay_shrunk |
| stl_per_36 | -0.0783 | -0.1024 | -0.1165 | candidate_decay_shrunk |
| tov_per_36 | -0.1039 | -0.1289 | -0.0911 | candidate_decay_shrunk |

The candidate also beats `season_to_date` and `career` on every channel in
the dev pooled folds (evidence JSON, `selection_table`). Per the
falsification rule the simpler rate is retained wherever the dev week
interval does not exclude zero against the best simple control; on these
folds that never triggers — shrinkage toward the league with ≥90d decay
reproduces better than any raw ratio, most strongly for per-36 counting
channels and least for shooting fractions. Gold/Silver signs agree with
dev on all 17 channels (descriptive only).

Intervals: predictive 90% coverage (talent + next-game sampling) is
0.85–0.93 by channel on dev pooled (`fta_per_36` lowest at 0.847);
talent-interval coverage against a single game's realized rate is 0.08–
0.27, as expected — the talent interval is not a next-game prediction
interval, and the scorer reports both so the two are never conflated.

## Slices (pooled 2021–25, candidate minus prior-season, descriptive)

- Trade (target team ≠ last prior team): 1,185 targets; candidate retains
  its edge (e.g. `ast_per_36` −0.149, `fg3_pct` −0.036) using preserved
  pre-trade evidence; the flag itself never enters the forecast.
- Absence proxy (not injury): edge persists across gap buckets; smallest
  after >60 days (`ast_per_36` −0.053, 2,527 targets).
- Minutes-role change: 7,845 targets, candidate edge larger than steady
  role (with the 1.5× SD inflation applied).
- History: cold/debut rows tie at the league fallback by construction;
  gains concentrate at 5–19 covered games.
- Age (retrospective proxy): candidate ahead in every band; strict-age
  scoring is unavailable historically (see Limitations).

## Reproducible commands

```bash
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
export PYTHONPATH=src PATH="$ROOT/.venv/bin:$PATH" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
python -m pytest tests/test_m12_skills.py -q
EV=$(mktemp -d /private/tmp/bil546-final.XXXXXX)
python -m bil.models.m12_skills --data-root "$ROOT/data" \
  --output "$EV/evidence.json" --state-output "$EV/daily-state.csv"
```

The loader verifies, before any read: box player/team logs against
`bil.models.lebron.luck.BOX_PINS` (seasons 2018–2025), each #485 features
manifest SHA-256 and its pilot lineage via `season_sources()`, each
`shot.parquet` against its manifest digest, and the age ledger manifest +
parquet hashes inside `load_pinned_age_records`. Any mismatch fails closed.
Replay cost on the pinned folds: ~70 s wall, ~0.35 GiB peak (macOS
`ru_maxrss`), 2 threads, DuckDB capped at 2 GiB — inside the 3 GiB /
2-thread budget. Outputs stay outside the repo; the reviewed run is at
`/private/tmp/bil546-final2.H7q8z4/evidence.json` (SHA-256
`895ee0f9e06496333c76ffc8e5b2f54147c7bd913b5c2375b0585c3a154b0e97`) with
the 131,291-row daily-state CSV beside it.

## Limitations and follow-ups

- Historical proxies throughout: observed dates, box captures and
  birthdates are retrospective; nothing here is witnessed pregame
  evidence, and Gold/Silver are inspected development folds, not
  prospective evidence. A forward-only claim needs a fresh window.
- Strict age is unavailable historically; age-band factors are fitted but
  inert until a strict-age source exists. Injury-return scoring is
  unavailable (no witnessed injury data in the pins); the absence proxy
  must not be relabelled as injury by consumers.
- Regular season only; playoffs are excluded from both history and
  targets. Players absent from all prior evidence (true debuts, signings
  who have never appeared) are outside the published universe until
  their first appearance is observed.
- `last_10` and the minutes-role recent window follow eligibility
  (arrival) order, which equals game order on the pins
  (observed = played) but would need a dated ordering rule under
  genuinely delayed revisions.
- The candidate's grid is coarse by design (no per-channel DE fit as in
  #32); a finer earlier-cohort fit is a follow-up, not a tuning pass on
  2021–25.
