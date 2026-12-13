# Substitution-split possession specification v1.1

Registered for #493 and #494 before scoring. Source the pinned Gold archives and the
2025–26 Silver archive used by M11. Build into a new directory and retain input
manifest and output hashes. Frozen possession and model-row artifacts are read-only.

**v1.1 closure amendment (2026-12-13, #484):** the v1 text below is retained as the
registered record. v1.1 adds the typed schemas for all four ledgers, the December
replay exposure rule and intercept/disposition diagnosis, and the final AC3/AC4
verdicts (see the last four sections). The `stint-split-v1-reviewed` artifacts are
pinned as built: no in-place rebuild. An FT-aware v1.1 exposure output, if ever
built, is future optional work in a new directory only.

## Accounting

The grain of `possession_segment.parquet` is
`(game_id VARCHAR, stream_revision INTEGER, possession_seq INTEGER, stint_seq INTEGER)`.
For each accepted possession, intersect its half-open event sequence range with the
same-period canonical stints. Keep every nonempty intersection, including those at
a stopped clock. Carry game date and season type, offense and defense team IDs,
home and away lineup IDs, and the clipped start and end sequences. The clock interval
starts at the previous event's elapsed clock bounded by the period start and ends
at the last event in the possession. Intersect that interval with the stint clock
interval to obtain `exposure_ms BIGINT`. Allocate `possession_weight DOUBLE` in
proportion to milliseconds within the possession. If their sum is zero, split
equally across its segments. Each segment has one stint unit for descriptive counts. Its BIGINT columns
`control_points`, `fta` and `fg3a` count matched credit and physical attempts.

Store each control point at its canonical `credited_stint_seq` where that stint
intersects the destination possession. Credit from a stint outside that possession
stays visible in the ledger and is included in the possession target, with no
fabricated lineup overlap. A made FT follows its canonical same-period, same-clock triggering lineup if the
shooter was on court, with the physical event lineup as fallback. Keep canonical
same-clock corrections made to reconcile box plus/minus. Technical and flagrant
FT credit is ledger-only in the canonical target. Count every recorded FT and field-goal attempt at the event sequence
where it occurred, including misses. Use pinned V2 shot descriptions and V3
`shotValue` for 2/3 classification, and the canonical retained
shot and free-throw events. Report observed-versus-box discrepancies explicitly. Track V3 team heaves separately. Keep technical and other unassigned points in
the ledger at their credited stint without allocating a possession unit to them.

Keep the full stint ledger keyed by game, stream revision and stint sequence with
canonical clock intervals and lineup IDs. Link score allocations by credited stint
and attempts by physical event stint. This preserves minutes outside possession
intervals and retains team score and official plus/minus credit. Preserve
unresolved and excluded events as accounting diagnostics. Every accepted game must
pass the existing pilot checks against pinned box inputs, plus coverage checks for
sequence, point, shot and weight conservation.

## Ledger schemas (v1-reviewed, verified 2026-12-13)

Typed column schemas for all four ledgers, verified by read-only DuckDB `DESCRIBE`
against `data/processed/stint-split-v1-reviewed/<season>/`. Exactly one distinct
schema per ledger across all 19 season directories. Parquet columns are nullable
(`DESCRIBE` reports `null: YES` throughout); key columns are populated by
construction in the builder (`src/bil/data/stint_split.py`).

`possession_segment.parquet` — grain
`(game_id, stream_revision, possession_seq, stint_seq)`:

| Column | Type |
| --- | --- |
| `game_id` | VARCHAR |
| `stream_revision` | INTEGER |
| `possession_seq` | INTEGER |
| `stint_seq` | INTEGER |
| `period` | SMALLINT |
| `game_date` | DATE |
| `season_type` | VARCHAR |
| `observed_date` | DATE |
| `offense_team_id` | VARCHAR |
| `defense_team_id` | VARCHAR |
| `home_lineup_id` | VARCHAR |
| `away_lineup_id` | VARCHAR |
| `start_seq` | INTEGER |
| `end_seq` | INTEGER |
| `exposure_ms` | BIGINT |
| `control_points` | BIGINT |
| `fta` | BIGINT |
| `fg3a` | BIGINT |
| `possession_weight` | DOUBLE |

`stint_ledger.parquet` — full canonical stints, keyed by
`(game_id, stream_revision, stint_seq)`:

| Column | Type |
| --- | --- |
| `game_id` | VARCHAR |
| `stream_revision` | INTEGER |
| `stint_seq` | INTEGER |
| `period` | SMALLINT |
| `start_seq` | INTEGER |
| `end_seq` | INTEGER |
| `start_elapsed_ms` | INTEGER |
| `end_elapsed_ms` | INTEGER |
| `home_lineup_id` | VARCHAR |
| `away_lineup_id` | VARCHAR |
| `home_players` | VARCHAR[] |
| `away_players` | VARCHAR[] |

`attempt_ledger.parquet` — physical attempts by event stint, keyed by
`(game_id, stream_revision, seq)`:

| Column | Type |
| --- | --- |
| `game_id` | VARCHAR |
| `stream_revision` | INTEGER |
| `seq` | INTEGER |
| `team_id` | VARCHAR |
| `shot_class` | VARCHAR |
| `points_delta` | SMALLINT |
| `stint_seq` | INTEGER |
| `possession_seq` | INTEGER |

`score_ledger.parquet` — score allocations by credited stint, keyed by
`(game_id, stream_revision, seq)`:

| Column | Type |
| --- | --- |
| `game_id` | VARCHAR |
| `stream_revision` | INTEGER |
| `seq` | INTEGER |
| `scoring_team_id` | VARCHAR |
| `points_delta` | SMALLINT |
| `possession_seq` | INTEGER |
| `credited_stint_seq` | INTEGER |
| `possession_reason` | VARCHAR |
| `attribution_rule` | VARCHAR |

Reproduced row/sum checks over the pinned build (read-only, 2026-12-13):
5,705,050 segments over 4,648,737 distinct accepted possessions;
`possession_weight` sums to the full possession count (4,648,737 within floating
error); 1,159,768 stint-ledger rows; attempt ledger 5,259,029 rows
(`fta` classes `ft` 1,115,247 + `ft_flagrant` 5,530 + `ft_technical` 29,845 =
1,150,622 FTA; `fg3` 1,260,829 3PA); score ledger 2,769,073 rows totalling
5,109,234 points. Segment-column `fta`/`fg3a` sums (1,149,884 / 1,247,439) are
the matched-credit subsets; attempts outside accepted control possessions are
retained only in the attempt ledger.

## Model and advancement

Use one target per possession with lineup columns weighted by segment shares.
Use the 2019–20 through 2022–23 pinned canonical seasons and the R1–R4 and
playoff refits in 2021–22 and 2022–23 from the [W2
protocol](rapm-lineup-exposure-protocol.md). The 2025–26 Silver season participates
only in accounting. Use 4,000 / 8,000 offense / defense penalties and the
existing 2,000-draw paired bootstrap in `bil.models.rapm.multiseason`.
Fit the baseline on frozen single-lineup rows, with common chronological pre-2023
training cutoffs and ridge scaling by row-count ratio as in #164. Evaluate the two
fits on common stable and full-game keys (realized lineup exposure in both arms),
report the playoff slice and paired game-clustered 95% intervals, and require each
interval's upper bound to be at most zero to advance. Compare full-exposure and
stable denominators on identical event numerators, and matched 3P/FT luck baselines
by lineup disposition. Publish a negative result if predictive validation fails,
even if the accounting denominator is suitable for features.

Entry-only assignment ignores players who enter mid-possession. #110 entry and
clock-fractional fits raised pooled regular-season MSE by +1.16 and +0.90. The
playoff increases were +20.68 and +21.15. Both increased training exposure without
rescaling penalties, and the scoring pool contained only stable opportunities.
The v1 accounting weights deliberately retain #110's clock scale, including zero
weight for a stopped-clock lineup. The new evaluation changes row-coverage and
penalty matching while preserving canonical FT attribution in a separate ledger.
(v1.1: the December replay supersedes this clock-only share with FT-aware
shares; stored v1 weights are unchanged — see Replay exposure rule below.)
[Lineup exposure results](rapm-lineup-exposure.md)

#164 tried
event shares on matched coverage to address the latter, with all arms evaluated on
realized event exposure. Mixed MSE improved, but stable (+1.95 [−0.25, +4.25]) and
playoff (−0.74 [−9.90, +7.83]) results missed the advancement gate. Event shares
also trailed clock shares on mixed MSE (+0.233 [0.0013, 0.467]). Scoreless MSE rose
by 680.73 against stable, so mixed gains alone are insufficient evidence that
event weighting generalizes. These comparisons do not isolate FT credit as the
cause. [Held-out results](multi-lineup-heldout-results.md)

## December follow-up diagnostic

The historical follow-up adds a pooled versus segment-target contrast
on the original keys and keeps the registered advancement rule. The
luck replay uses the same admitted attempts for each evaluation arm.
Made ordinary free throws and threes follow the canonical control
credit. Misses must be physically assigned to an accepted possession
owned by the shooting team. The calibration compares all recorded
ordinary attempts in accepted games with the restricted admitted
history. Training history expands from 2019–20, and includes an event
only after both its observed date and game date. The score window is
2021–22 and 2022–23. Prior league shooting rates supply unsupported
shooters. A sensitivity run uses the existing LEBRON priors of
24.11 free throws and 242.61 threes. See the [audit results](m12-data-remediation.md).

## Replay exposure rule (corrected replay; v1.1)

The December corrected replay does **not** use the stored v1 `possession_weight`.
Replay segment shares are recomputed at fit time
(`scripts/stint_split_validate.py:144-145`) as

```
share ∝ exposure_ms + 1000 + 4000 * fta_credited
```

normalised within the possession, where `fta_credited` counts ordinary free
throws credited to that segment's stint (made FTs follow canonical
`credited_stint_seq`; misses follow the physical stint). Rationale: elapsed
milliseconds retain the clock-share signal; the one-second base gives every
segment positive mass, including stopped-clock substitutions; four seconds per
credited FTA gives the free-throw trip's exposure to the credited lineup instead
of dropping it. This is an exposure assumption for the replay, stated as such in
[audit results](m12-data-remediation.md) (lines 18–26; 1,195,304 training and
evaluation segments; 8,503 eligible attempts preserved on stopped-clock credited
stints in the 2019–20…2022–23 development window).

**Stored-weight limitation (inherited knowingly).** The pinned v1-reviewed
`possession_weight` still uses the v1 clock rule above: proportional to
`exposure_ms`, zero for a segment whose clock interval is empty unless every
segment of the possession is empty (equal split). Reproduced read-only
2026-12-13 over all 19 seasons: **776,193 zero-weight segments holding 241,548
segment FTA** (plus 71 fg3a and 3,337 control points in the segment columns).
Downstream studies inherit this limitation knowingly:
[#547](m12-luck-issue-547.md) states it explicitly (canonical clock weights give
stopped-clock segments zero weight, so FT shooters in those segments receive no
exposure from that possession; its Limitations section) and #548 trains on the
same stored fractional split-ledger exposures under #547's `raw` verdict
([#548](m12-impact-issue-548.md), Priors/targets). No weights were rewritten in
place; an FT-aware persisted output is future optional work in a new directory.
That build was produced for #628 as `stint-split-v1.1-ftaware`; see
[FT-aware v1.1 results](stint-split-ftaware-results.md).

## Intercept/disposition diagnosis (v1.1)

The original pooled-vs-stable paradox (all-possession Δ −19.20 vs stable Δ +2.28
in the historical results table) is an intercept artefact, diagnosed in the
[#495 adversarial review](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/495)
and corrected in the December replay. Mixed-lineup possessions score far higher
than stable possessions — driven by foul/FT selection, not player skill: #495
verified mixed at 132.89 (2021–22) / 136.84 (2022–23) pts/100 vs stable at
108.77 / 111.12 (a +24 to +26 pts/100 gap). A single global intercept fit near
the stable level (~110) therefore mechanically favours the split arm on mixed
rows and penalises it on stable rows regardless of player coefficients. A
read-only reproduction from segment `control_points` (2026-12-13) gives the same
diagnosis: 2021–22 mixed 132.89 vs stable 108.81 (+24.1); 2022–23 mixed 138.20
vs stable 111.18 (+27.0). The 2022–23 mixed level differs from the #495-reported
value by 1.4 pts/100 under this definition; the direction and magnitude class —
and hence the diagnosis — are unaffected.

The corrected replay removes the artefact by construction: every arm shares the
same training-only scoring level by stable/mixed disposition ×
regular-season/playoff stage (`group = 2*stable + playoff`; per-group training
means and per-arm recentering on the same prior strata,
`scripts/stint_split_validate.py:199-241`), and every arm is scored on identical
realized exposure per evaluation possession. The earlier large intercept-driven
swing disappears under this control (see Final verdict).

## AC3 luck decision (v1.1, retrospective)

The causal-luck replay (`split-causal-luck.json`; design in December follow-up
above and [audit results](m12-data-remediation.md) lines 48–73) gives, for the
pooled full pool under admitted raw rates, **+0.096 pts/100
[−0.145, +0.333]** (512,473 possessions, 2,598 games). Decision: this pooled
estimate is declared sufficient **for denominator purposes** — the split ledger
is adopted as the feature/denominator source with the full-pool denominator
(removing the 15.12% stable-row inflation on identical numerators).

Heterogeneity is carried as a stated limitation, not averaged away silently:
stable-minus-full gap −0.781 [−0.867, −0.697]; pooled estimate +0.443 in
2021–22 vs −0.251 in 2022–23; regular season +0.002 vs playoffs +1.473;
prior-padding moves the pooled estimate to +0.598 [+0.359, +0.829]. Downstream,
[#547](m12-luck-issue-547.md) already embodies this reading: its dev-only choice
rule selects `raw` (no FT/3P luck adjustment) and #548 trains on raw targets
under that verdict.

The word "eliminates" in the AC3 criterion ("eliminates the −1.0 pts/100
selection shift") is here **retrospectively defined** — after inspecting
2021–23 — as: the pooled causal CI contains 0 **and** the pooled swing magnitude
is < 0.35 pts/100. Both hold (+0.096; CI [−0.145, +0.333]). This is a recorded
post-hoc tolerance for closing AC3 on denominator grounds, explicitly **not** a
preregistered pass, and it does not upgrade the heterogeneous slices above.

## Final verdict: AC4 gate and #484 closure decision (v1.1)

Corrected-replay segment-arm MSE changes vs the baseline (game-clustered 95%
CIs; `split-rapm-paired.json`; [audit results](m12-data-remediation.md)
lines 28–37, 66–73). The baseline is a **refit on frozen single-lineup keys**
(stable training rows with frozen offense/defense lineups, ridge rescaled by
exposure ratio, `scripts/stint_split_validate.py:186-193, 208-209`) — not frozen
R-model predictions. All arms share the disposition/stage level and realized
exposure above, so these contrasts isolate player contrasts, not intercepts.

| Cohort | n | Segment ΔMSE vs refit baseline | 95% CI | Gate (upper ≤ 0) |
| --- | ---: | ---: | --- | --- |
| Full | 512,473 | −0.605 | [−1.145, −0.069] | Pass |
| Stable | 447,082 | −0.297 | [−0.906, +0.287] | **Fail** (upper > 0) |
| Mixed | 65,391 | −2.705 | [−4.162, −1.255] | Pass |
| Playoffs | 32,692 | −0.407 | [−2.518, +1.796] | **Fail** (upper > 0) |

Segment-vs-pooled on identical possessions: −0.073 [−0.258, +0.103] overall
(stable −0.094 [−0.294, +0.094]; playoffs −0.153 [−0.750, +0.506]) — every
interval spans zero, so segment-level fitting is not shown to beat simply
pooling the recovered possessions. The registered advancement gate (each
interval's upper bound at most zero, stable and playoff slices included) is
therefore **not met**: AC4 is recorded negative/inconclusive. The issue's
falsification clause is **not triggered** — every segment-vs-baseline point
estimate is negative and nothing is shown worse — but noninferiority is likewise
not established. Any
retrospective "no worse" margin confirmatory rerun would be fit on the already
inspected 2021–23 cohorts; it is explicitly **not pursued**.

**Decision (recorded in ADR-0076):** close #484 with this negative/inconclusive
AC4 record. The v1-reviewed ledger is adopted as a feature/denominator/accounting
source (100% reconciliation stands); the frozen single-lineup RAPM remains the
default RAPM design. Data ACs are done; the predictive gate is not.
