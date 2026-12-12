# Opponent-style interactions on shot mix, turnovers and rebounds (#566, M12.7.2)

Parent #48. Implementation: `src/bil/models/m12_style_interactions.py`
(`m12-style-interactions-issue-566-v1`), tests
`tests/test_m12_style_interactions.py`, evidence CLI
`python -m bil.models.m12_style_interactions --data-root <data> --output <new json>`
(refuses to overwrite). Evidence class: retrospective development replay on
pinned private artifacts under the [shared contract](m12-contract.md); every
row is labelled `retrospective_date_proxy`, never a witnessed pregame claim.
No frozen module (`m12_events`, `m12_shooting`, `m12_skills`) is modified;
their public APIs are imported.

**Verdict, per channel (falsification).** No channel qualifies under the
frozen rule; all three interactions are suppressed for adoption and the
main-effects control is retained everywhere.

- `orb_share_box`: Gold-pooled log-loss delta −0.000104 (candidate 0.559095
  vs control 0.559199), Holm-adjusted p = 0.0006 (raw bootstrap p = 0.0002
  with the (k+1)/(B+1) correction),
  MAE window interval wholly below zero, both Gold seasons negative — but
  the unseen-pairing slice is **empty** (0 rows: every unordered pair has met
  on earlier dates by 2023 under the full expanding history; the code keys
  pairs as unordered frozensets, and ordered keys are likewise exhausted —
  435/435 unordered and 870/870 ordered pairs appear in 2019–2022 schedules),
  so the frozen qualification rule fails (`unseen_slice_empty=true`,
  `unseen_slice_rows=0` in the evidence). The effect is also minute in
  absolute terms (−0.28% relative MAE). Recorded as a
  detectable-but-not-qualified signal, not an adoption.
- `rim_share`: Gold-pooled log-loss delta −0.0000090, Holm-adjusted
  p = 0.129 (raw 0.064, trial-weighted bootstrap); MAE interval includes
  zero. Not qualified. The eFG secondary is likewise inconclusive
  (−0.000004 MAE, interval spans zero).
- `tov_rate`: Gold-pooled log-loss delta +0.0000037 (wrong direction;
  2024–25 positive, 2023–24 slightly negative), Holm-adjusted p = 0.201.
  Not qualified. (The diagnostic #486 overlay for this channel, below,
  shows a qualified-*looking* interval against the skills arm; it remains
  diagnostic-only — no witnessed clock — and cannot qualify the channel.)

Fitted Gold coefficients are small in logit units (rim +0.003/+0.005 in
2023/2024 — opposite the predeclared negative sign; TOV +0.0004/+0.0045 —
also opposite the predeclared negative sign though near zero; OREB
+0.011/+0.013 — the predeclared positive sign). Sign mismatch for rim/TOV is
reported, not relabelled: the fitted coefficients are what prior seasons
support, and they do not transfer.

These are development estimates on previously inspected seasons, not a
registered prospective claim.

## Step 0 — API and #486 coverage map (verified before coding)

Channel APIs reused:

- `bil.models.m12_events.CHANNELS` / `forecast_rows` / `expected_event_counts`:
  frozen priors and pseudo-counts (250), logit-additive offence+defence
  combination for probability channels, whole-date-batch expanding state.
  `tov_rate` (prior 0.140) and `orb_share_box` (prior 0.270) baselines are
  this module's candidate forecasts; the main-effects control in #566 is the
  *same* forecast with the interaction coefficient set to zero (not the
  #555 team-only control), so the only difference between arms is the
  interaction term.
- `bil.models.m12_shooting.DEFAULT_MIX` (rim prior 0.32) and
  `chart_category` zone mapping for rim-share counts; mix pseudo-count 250.
- `bil.models.m12_skills.WalkEngine.snapshot` candidate arm
  (`candidate_decay_shrunk`, params from `fit_params` on 2019–2020 targets
  only) for player traits: `fta_per_36`, `fga_per_36`, `rim_share`,
  `blk_per_36`, `tov_per_36`, `stl_per_36`, `oreb_per_36`, `dreb_per_36`.
- `bil.models.team_outcomes.project_minutes` (last ten strictly earlier team
  games, rescaled to 240) as the only minutes control. Realized defenders,
  starters and minutes never enter a forecast.

#486 local builds (inspected in the main checkout
`data/processed/matchups-v2-remediation`, seasons 2017–2025): player-game
rows with `status` coverage in the manifest — observed share 99.2–99.9% per
season (e.g. 2023: 28,129 observed / 73 missing; 2024: 28,199 / 37;
2025: 28,649 / 46), `evidence_tier=retrospective`, `visible_from=None`.
Consequences, frozen into the design:

- There is **no witnessed known-at-origin clock** in the pinned #486 build,
  so #486 rows may only be used lagged by played date (strictly earlier
  `game_date`, trailing 365 days), under the same retrospective proxy label
  as every other input here — never as same-game evidence.
- Each #486 row is a defender-game (`team_id` = defending team,
  `opp_team_id` = attacking team). Player-game `observed` status is not
  team-style support. Support is therefore redefined at the level actually
  consumed: aggregates are keyed by defending team (`CAST(team_id)`), and a
  defending team is tracking-supported for an origin only when its
  trailing-365-day lagged #486 aggregate (attackers' two-point makes over
  `two_fga` attempts, or turnovers over `tov_pp` exposure, against that
  team) reaches the frozen denominator gate of 300. The CLI lookup for a
  row's opponent defence uses `row.opp_team_id` — the defending team.
  Coverage on the evaluated schedule is reported per channel in the
  evidence JSON; the manifest player-game share is reported alongside for
  provenance.
- Where the gate fails, the skills-only fallback is used identity-wise
  (tracking arm == skills arm), and primary verdicts are always computed on
  the full fallback schedule. A tracking-subset gain cannot qualify
  (falsification rule below).

## Predeclared interaction forms (frozen before evaluation)

Exactly one interaction per channel. Traits are minutes-weighted #546
candidate-arm aggregates over `project_minutes`; the covariate is the
product of per-role expanding (strictly-prior-date) trait z-scores.

| Channel | Outcome | Own trait | Opponent trait | Expected β sign |
| --- | --- | --- | --- | --- |
| `rim_share` | rim attempts / all chart attempts | `fta_per_36/fga_per_36 + rim_share` | `blk_per_36 + allowed_rim_pct` (prior chart defence) | − (protection deters rim attempts beyond main effects) |
| `tov_rate` | box TOV / true possessions (#555) | `-tov_per_36` (security) | `stl_per_36` (pressure) | − (security blunts pressure) |
| `orb_share_box` | OREB / (OREB+opp DREB) (#555) | `oreb_per_36` | `-dreb_per_36` (weakness) | + |

Secondary (rim channel only, excluded from primary claims): true box eFG%
with its own main-effects baseline and the same interaction covariate,
scored by MAE only.

Fitting: one ridge-penalized binomial coefficient per channel/target season
(offset `logit(p0)`, ridge 10, clip ±2), fitted on strictly prior seasons
only and frozen for the target season (expanding window). Suppressed to
zero with a recorded reason when training rows < 500, trait coverage < 0.80,
or interaction SD < 0.10.

Scoring: binomial log loss per trial (primary) and per-row rate MAE;
paired Monday–Sunday week bootstrap, 10,000 draws, seed 535. Folds mirror
#555/#554: dev 2021–22, dev 2022–23, dev pooled, Gold 2023–24, Gold 2024–25,
Gold pooled (primary), Silver 2025–26 (exposed). Multiple testing: Holm
step-down over the three predeclared Gold-pooled log-loss tests.

Qualification rule (all required): Gold-pooled log-loss delta < 0 with
Holm-adjusted p < 0.05; Gold MAE week interval wholly below zero; both Gold
seasons' log-loss deltas negative; unseen-pairing slice (pair never met on a
strictly earlier date) log-loss delta negative with ≥ 50 rows; Gold-season
coefficients not suppressed. Team-strength control is by construction (the
baseline already contains shrunk team offence/defence main effects); the
excluding-prior-season-top-4 slice is reported as a check.

## Results

Real-data run (repair rerun): 51.0 s wall, 617,775,104 bytes peak RSS
(≈618 MB / 589 MiB), no gaps flagged. Opportunities
from 2019 (history) through 2025; scored Gold rows are the 4,507 admitted
team-games (2,303 games, 50 Monday weeks) per channel. Intervals are paired
Monday-week bootstrap (10,000 draws, seed 535; log-loss intervals are
trial-weighted so their estimand matches the pooled paired delta);
deltas are candidate minus control (lower is better). Primary skills-only
numbers in this run are programmatically identical to the pre-repair
evidence (all fold/channel MAE and log-loss deltas and all primary/secondary
β fits unchanged; only bootstrap log-loss intervals/p-values, tracking
overlay diagnostics, and runtime/RSS fields changed).

### Primary Gold-pooled results (Holm family of three)

| Channel | Δ log loss/trial [95% week CI] | Holm p | Δ MAE [95% week CI] | Qualified? |
| --- | --- | --- | --- | --- |
| `rim_share` | −0.0000090 [−0.0000189, +0.0000005] | 0.129 | −0.000017 [−0.000039, +0.000005] | No |
| `tov_rate` | +0.0000037 [−0.0000020, +0.0000097] | 0.201 | +0.000009 [−0.000005, +0.000023] | No |
| `orb_share_box` | −0.000104 [−0.000151, −0.000063] | 0.0006 | −0.000167 [−0.000243, −0.000090] | No (unseen gate empty) |

Raw (unadjusted) week-bootstrap p-values ((k+1)/(B+1)-corrected, never
exact 0): rim 0.064, TOV 0.201, OREB 0.0002 (no resampled week-mean ≥ 0 in
10,000 draws; corrected floor 2/10001 ≈ 0.0002).

### Time stability (Δ log loss per fold)

| Fold | rim_share | tov_rate | orb_share_box |
| --- | --- | --- | --- |
| dev 2021–22 | +0.0000045 | +0.0000006 | +0.0000055 |
| dev 2022–23 | +0.0000023 | −0.0000000 | −0.0000146 |
| dev pooled | +0.0000034 | +0.0000003 | −0.0000044 |
| Gold 2023–24 | −0.0000052 | −0.0000012 | −0.0000432 |
| Gold 2024–25 | −0.0000129 | +0.0000088 | −0.0001665 |
| Gold pooled | −0.0000090 | +0.0000037 | −0.0001040 |
| Silver 2025–26 (exposed) | −0.0000287 | +0.0000061 | −0.0004283 |

OREB is negative in both Gold seasons, dev 2022–23, and exposed Silver, but
positive in dev 2021–22 and its magnitude grows with the fitted coefficient
(+0.005 → +0.020 by the 2025 fit) — consistent with a small real but
slowly-emerging effect that the frozen unseen-pairing gate still blocks.
Rim is positive throughout dev and negative only in Gold/Silver. TOV flips
sign across folds and is effectively zero (fitted |β| ≤ 0.0045).

### Slices (Gold pooled)

- **Unseen pairing:** 0 scored rows for every channel. Under the full
  expanding history every pair has met on an earlier date long before 2023;
  the slice is structurally empty in a mature round-robin league. This is
  reported as an empty-slice finding, and it alone blocks qualification
  under the frozen rule — most consequentially for OREB, which passes every
  other check.
- **Excluding prior-season top-4 teams (either side), n = 3,378:** OREB
  Δ log loss −0.000137 (stronger), rim −0.000002, TOV −0.000001. The OREB
  signal is not driven by top teams; rim/TOV remain negligible. Team
  main effects are already in the baseline by construction.
- **Tracking-supported (#486 gate; scores the tracking arm vs control on
  supported rows, diagnostic only):** rim and TOV opportunities are 100%
  supported on the Gold schedule (4,846/4,846 rows per channel including
  non-admitted schedule rows; scored supported rows 4,507) — with a full
  trailing year of matchups the 300-attempt/exposure gate is essentially
  always met. On supported rows the tracking arm vs control gives rim
  Δ log loss −0.000051 [−0.000109, +0.000004] (spans zero) and TOV
  −0.000002 [−0.000007, +0.000003] (spans zero). OREB has no tracking trait
  by design (0%), so its overlay is the skills fallback identity.
- **Tracking overlay (diagnostic only, Δ log loss vs skills candidate,
  separate labelled comparison):** rim −0.000042 [−0.000101, +0.000015]
  (spans zero), TOV −0.000006 [−0.000011, −0.000002] (interval wholly below
  zero — a qualified-*looking* diagnostic signal), OREB 0.0 exactly
  (identity). Plainly: the TOV overlay interval does **not** qualify
  anything. The overlay has no witnessed known-at-origin clock
  (`visible_from=None`; lagged retrospective proxy only), the magnitude is
  minute (≈6×10⁻⁶ log loss), and the falsification rule bars
  tracking-subset/overlay gains from qualifying a channel. Verdicts remain
  diagnostic-only for every overlay number.

### Coefficients (prior-seasons fit, frozen per target season)

Dev fits are near zero with unstable signs (rim −0.003/−0.001 for
2021/2022 targets; TOV −0.001/+0.0001). Gold fits: rim +0.0034 (2023),
+0.0046 (2024); TOV +0.0004, +0.0045; OREB +0.0105, +0.0131. No Gold fit was
suppressed (training rows 8,554–10,852, trait coverage 1.000, interaction SD
≈ 1.03–1.13). Tracking-overlay coefficients (diagnostic, defender-keyed
after repair): rim +0.024/+0.023, TOV +0.002/+0.006.

### eFG secondary (rim channel, MAE only)

Gold-pooled Δ MAE −0.000004 [−0.000009, +0.000001], n = 4,507 — inconclusive,
consistent with the primary rim verdict. Dev pooled is positive
(+0.000023).

### #486 coverage (this run)

Manifest player-game observed shares: 2021 99.88%, 2022 99.91%, 2023 99.74%,
2024 99.87%, 2025 99.84%. Opportunity-level lagged support (trailing-365-day
defending-team aggregate ≥ 300 denominator units — `two_fga` attempts for
rim, `tov_pp` exposures for TOV — strictly earlier dates): rim 100%,
TOV 100%, OREB 0% by design on the Gold schedule. The #486 build present
locally was used lagged only; no same-game or realized-defender information
enters any arm.

## Limitations

- Retrospective date proxies only; pinned feeds have no witnessed release
  clocks (including `visible_from=None` throughout #486).
- Traits are projected-minutes skills aggregates, not realized lineups;
  cold/debut players contribute league-prior candidate rates.
- Allowed-rim-% opponent trait is an expanding chart-defence rate, not a
  defender-level matchup estimate; the #486 overlay is a team-level lagged
  aggregate and is diagnostic only.
- The frozen rim-protection trait `blk_per_36 + allowed_rim_pct` sums two
  components with opposite polarities (blocks are good for the defence,
  allowed rim % is bad), so the sum partly cancels by construction. It is
  left untouched to preserve the predeclaration; a future frozen test
  should standardize and sign-align the components first.
- Upstream note (not modified here): the frozen #555 `orb_share_box`
  candidate double-swaps DREB — its defence cell for a team accumulates that
  team's own DREB rather than opponents' DREB against it, so the candidate
  denominator is own-OREB + own-DREB instead of the true own-OREB +
  opponent-DREB (max |Δp| = 0.0311 on Gold, reviewer-verified). The
  reviewer verified the verdict impact is negligible (β and deltas nearly
  identical under true denominators). `m12_events.py` is intentionally not
  modified in this issue; the follow-up belongs upstream.
- Beta is frozen per season; within-season coefficient drift is not modelled.
- The unseen-pairing gate is structurally empty under a full expanding
  history in a round-robin league (all pairs meet every season); a future
  registered design wanting a non-empty unseen slice must define the
  training window/season restriction before seeing outcomes.
- Gold/Silver seasons were previously inspected in #554/#555/#546 lineages;
  this is a development verdict, not a prospective registration.

## Reproduce

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_style_interactions.py -q
"$ROOT/.venv/bin/ruff" format --check src/bil/models/m12_style_interactions.py tests/test_m12_style_interactions.py
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_style_interactions.py tests/test_m12_style_interactions.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.m12_style_interactions \
  --data-root "$ROOT/data" --output /tmp/m12566/evidence-repair.json
```
