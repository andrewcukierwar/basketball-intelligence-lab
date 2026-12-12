# M12 minutes protocol (#542): role-tier redistribution vs. injury-weighted proportional

**Status:** Prospective protocol only. No window is started, no game is enrolled, and no
code is changed by #542. Implementation is #543; enrollment/linking is #535, which links
this protocol by issue number (#542) and must cite the exact commit digest of this file.
**Parent:** #48 (M12). **Frozen controls:** #39 rolling minutes, #170 injury-weighted
proportional minutes (`docs/research/availability-minutes-protocol.md`,
`docs/research/availability-minutes-benchmark-170.md`). **Explicitly excluded:** #489
starters/severity/market inputs and #240 skill-context rotation features (see §7).

## 1. Question and hypothesis

At forecast origin T−30 (scheduled tip minus 30 minutes), does reallocating the minutes
vacated by downgraded players to likely role substitutes — implemented below as the
next lower baseline-minutes rotation tier, capped — beat #170's injury-weighted
*proportional* redistribution, when every other input is held identical?

- **Primary contrast (single, predeclared):** candidate − proportional, on the primary
  loss in §6.
- **Null retained on failure:** keep the proportional arm. A pass (§8) supports the
  minutes redistribution only; it is not a team-outcome, skill-context, or starter claim.

## 2. Frozen controls and shared inputs (identical across all three arms)

The three arms are `rolling`, `proportional`, and `role` (candidate). #543 must reuse
the pinned #170 code paths (`bil.models.availability_minutes.forecast_minutes`,
`roster_minutes`, `freeze_forecast`; commit digest recorded at enrollment) and add the
candidate as a pure function of that call's baseline, status multipliers, and roster.
No arm may use any input the others do not share, except that the candidate's
redistribution stages (§3) are the *only* intended difference from `proportional`.

Shared clock and eligibility, exactly as registered for #170:

- Origin = scheduled tip − 30 min; forecast generated at/after origin and frozen
  (immutable receipt) by T−25 (origin + 5 min). The scorer independently verifies
  origin ≤ generated ≤ frozen ≤ scheduled tip − 25 min. A late/missing freeze receipt
  is a coverage failure even if the actual tip is later (§7).
- Schedule revision, roster snapshot/events, and box history must each be known
  (`available_at ≤ origin`) at origin; box history uses strictly earlier official
  played dates only. Report must be published and captured by origin, less than 24 h
  old at origin, tied to the exact schedule revision/game/team crosswalk; the latest
  eligible report is selected, with a tie for latest resolving to no eligible report.
  Player-name matching, whole-team submission quality checks (including explicit
  "not yet submitted" and malformed/ambiguous rows), and the pinned
  `allow_unmatched_players` handling of the #170 runner are frozen as-is; changing any
  of them is a protocol deviation, not a candidate improvement.
- Roster membership is resolved at origin for the reported team only; a known trade
  removes the player from the old team and seeds the new team from prior earlier
  minutes (§3.4). No realized lineup or minutes may establish pregame membership.

### 2.1 Arm `rolling` (control R)

`roster_minutes(..., seed_trades=True)`: average minutes over each eligible player's
appearances in the team's last 10 earlier team games this season (previous-season last
10 only if no earlier game this season), rescaled to 240 regulation team minutes.
Players with no earlier minutes and no trade seed ("cold") are absent from the
baseline dict (projected 0) and counted.

### 2.2 Arm `proportional` (control P; the #170 candidate)

Adjusted minutes `a_i = b_i · m_i` from baseline `b_i` and the fixed status multipliers
— Available or unlisted in a verified complete submission 1.00, Probable 0.85,
Questionable 0.50, Doubtful 0.25, Out 0.00 (no fitted probabilities) — renormalized so
the team sums to 240: `P_i = a_i · 240 / Σa`. Fallbacks frozen from #170: unusable/
ambiguous/missing team submission, no eligible report, or all-zero adjusted weights →
`P = b` for that team (logged coverage failure); no usable roster or no positive
baseline → both injury-aware arms unavailable for that team-game.

### 2.3 Team-outcome mapping (identical for every arm)

One pinned EI-style rating snapshot (digest, `as_of` strictly before the first enrolled
origin), one pinned pace, and one pinned calibration (`a, b, sigma`) and
win-probability mapping are recorded before enrollment and used unchanged for all
eight weeks and all arms: minutes-weighted rating net per team (cold-rating prior for
players absent from the snapshot), raw margin = (home net − away net) · pace/100,
predicted margin = `a + b · raw`, home-win probability = Φ(margin/σ) with the frozen
probability floor. No rating refresh, recalibration, or pace update during the window;
any such change voids confirmatory status (it starts a new prospective window).

## 3. Candidate arm `role`: capped next-tier redistribution

### 3.1 Vacancy

Per team-game, start from the *same* `b_i` and `m_i` as `proportional` and compute
`a_i = b_i · m_i`, `A = Σa_i`, total vacancy `V = 240 − A`, and per-player vacancy
`v_i = b_i − a_i ≥ 0`. A "vacated player" is any `b_i > 0` with `m_i < 1`; only such
players create vacancy (a cold player with `b_i = 0` vacates nothing). If `V = 0`,
`role = proportional = rolling`. The candidate begins at `c_i = a_i` and allocates
exactly `V`, so `Σc = 240` whenever `A > 0`; the only difference from `proportional`
is *who receives V* (and the caps). Status multipliers themselves are never changed,
fitted, or re-estimated.

### 3.2 Rotation tiers (the role proxy — no position or starter input)

Tier is assigned from the final scaled baseline `b_i` (240-sum, trade seeds included):

| Tier | Baseline minutes `b_i` |
| --- | ---: |
| A (high) | `b_i ≥ 25` |
| B (mid) | `15 ≤ b_i < 25` |
| C (low) | `0 < b_i < 15` |
| Cold | `b_i = 0` (absent from baseline dict) |

These round thresholds (following the 15/25-minute bands already used as role bands
in the box-SPM protocol) are frozen constants of the hypothesis. They are a proxy for
rotation role: *no* listed position, confirmed/predicted starter, or #489/#240 input
is used, and no threshold may be tuned on enrolled outcomes (§7).

### 3.3 Allocation algorithm (deterministic; #543 implements exactly this)

Players with `m_i < 1` keep exactly `a_i` through the primary stages and receive
nothing further except in the final residual stage (§3.3, step 4). Process vacated
players in descending `v_i`, ties by ascending `player_id`. For each vacated player
`v` with vacancy `v_v`, allocate `v_v` through these stages in order, each stage
allocating proportionally to baseline `b_r` by capped water-filling (below):

1. **Primary (next-tier substitutes):** receivers `r ≠ v` with `m_r = 1.00`,
   `b_r > 0`, in the next lower tier than `v` (A→B, B→C; C has no primary tier).
2. **Same tier:** `m_r = 1.00`, `b_r > 0`, same tier as `v`.
3. **Upper tiers:** `m_r = 1.00`, `b_r > 0`, in tiers above `v` (for a C vacancy:
   B then A; for B: A; for A: none).

Leftover from a vacancy (stage empty or all receivers capped) accumulates into a
pooled residual handled after all vacancies, in this order:

4. **Cold stage:** `m_r = 1.00`, `b_r = 0` receivers, equal weights, final-minutes cap
   20.0 each. Cold players never receive in steps 1–3.
5. **Proportional residual:** remaining minutes ∝ `a_r` over all `a_r > 0`, uncapped.
   This guarantees `Σc = 240` iff `A > 0`. (Degeneracy, stated openly: if no
   `m = 1` receiver exists, steps 1–4 allocate nothing and `role = proportional`
   exactly for that team-game.)

**Capped water-filling (steps 1–3, cap = final 40.0):** receivers with `c_r ≥ 40`
get no increment (a player's `a_r` is never reduced); repeatedly split the remaining
amount ∝ `b_r` among uncapped receivers, fix any receiver whose share would exceed
40 at exactly 40, and redistribute the excess among the rest, until the amount is
allocated or all receivers are capped. Arithmetic is float64 with no rounding;
#543's scorer must fail that team-game's forecast closed if `|Σc − 240| > 1e-6`.

### 3.4 Cold players and trades

- **Cold** (`b_i = 0`: rookie/new signing with no earlier minutes, no trade seed):
  projected 0 in `rolling`/`proportional`; in `role` reachable only via the cold
  stage (step 4, cap 20). Cold roster players are counted in coverage diagnostics.
- **Trades:** identical to the frozen controls. A traded player's seeded baseline
  (prior team's earlier last-10 average, where resolvable) places them in a tier by
  that seeded `b_i`, both as a vacated player (tier of the seeded load) and as a
  receiver (tier of the seeded load, on the new team). A traded player with no
  resolvable earlier minutes is cold. The old team never projects the departed player.

### 3.5 Candidate labels and diagnostics (per team-game, emitted by #543)

`role_label`: `unavailable` (no baseline; matches `proportional`) →
`fallback_baseline` (unusable/ambiguous/missing submission, no eligible report, or
`A = 0`; candidate inherits the #170 baseline fallback, *not* the residual stage) →
`no_vacancy` (`V = 0`) → otherwise `role_redistribution`. Also emit stage totals
(primary / same / upper / cold / proportional-residual minutes), per-player
`b, m, a, c`, tier, vacancy, caps-hit count, cold count, and trade-seed count, so the
scorer can report fallback/residual minutes and replicate every worked example in §4.

## 4. Worked examples (arithmetic checks for #543; display rounded to 2 dp)

All baselines below sum to 240. `P` = proportional, `C` = role candidate.

### 4.1 Example 1 — one high-tier player Out

Baseline: A34, B32, C30, D28, E22, F18, G16, H12, I8, J25, K15, cold L0.
A is Out (`m=0`); everyone else Available (`m=1`). `A=206`, `V=34`, vacated tier A →
primary receivers are tier B {E22, F18, G16, K15} (weights sum 71), each `+34·b/71`,
no cap binds. Proportional scale is `240/206`.

| Player | b | P | C |
| --- | ---: | ---: | ---: |
| A | 34 | 0.00 | 0.00 |
| B | 32 | 37.28 | 32.00 |
| C | 30 | 34.95 | 30.00 |
| D | 28 | 32.62 | 28.00 |
| E | 22 | 25.63 | 32.54 |
| F | 18 | 20.97 | 26.62 |
| G | 16 | 18.64 | 23.66 |
| H | 12 | 13.98 | 12.00 |
| I | 8 | 9.32 | 8.00 |
| J | 25 | 29.13 | 25.00 |
| K | 15 | 17.48 | 22.18 |
| L (cold) | 0 | 0.00 | 0.00 |

Stage totals: primary 34.00, all other stages 0. Cold L receives nothing in either arm.

### 4.2 Example 2 — Questionable high-tier + Doubtful mid-tier

Same baseline without L. A Questionable (`a=17.00`, vacancy 17.00), F Doubtful
(`a=4.50`, vacancy 13.50); `V=30.50`. Vacancy order: A (17.00), then F (13.50).
A (tier A) → primary tier B excluding F (`m=0.25`): {E22, G16, K15} (sum 53) get
7.06 / 5.13 / 4.81. F (tier B) → primary tier C {H12, I8} (sum 20) get 8.10 / 5.40.
Downgraded A and F receive no redistribution in `role` (contrast P, which scales
them back up). No cap binds; stage totals: primary 30.50.

| Player | b | a | P | C |
| --- | ---: | ---: | ---: | ---: |
| A | 34 | 17.00 | 19.47 | 17.00 |
| B | 32 | 32.00 | 36.66 | 32.00 |
| C | 30 | 30.00 | 34.37 | 30.00 |
| D | 28 | 28.00 | 32.08 | 28.00 |
| E | 22 | 22.00 | 25.20 | 29.06 |
| F | 18 | 4.50 | 5.16 | 4.50 |
| G | 16 | 16.00 | 18.33 | 21.13 |
| H | 12 | 12.00 | 13.75 | 20.10 |
| I | 8 | 8.00 | 9.16 | 13.40 |
| J | 25 | 25.00 | 28.64 | 25.00 |
| K | 15 | 15.00 | 17.18 | 19.81 |

### 4.3 Example 3 — caps saturate, cold and residual stages (synthetic stress case)

Baseline: P1 44 (Out), P2 40, P3 36, P4 38, P5 38, P6 44 (all Available), cold C1 0;
`V=44`, all non-cold players tier A, so primary is empty. Same-tier water-filling at
cap 40 allocates only P3 +4, P4 +2, P5 +2 (P2 already at 40, P6 above cap gets 0):
same-tier 8.00. Pooled cold stage: C1 +20.00 (cap). Proportional residual 16.00 ∝ `a`
(P2 3.27, P3 2.94, P4 3.10, P5 3.10, P6 3.59). Finals: P1 0.00, P2 43.27, P3 42.94,
P4 43.10, P5 43.10, P6 47.59, C1 20.00 (Σ=240). This case is a stress test of the
waterfall, not a typical rotation.

### 4.4 Fragments: trade seed, fallback, degeneracy

- **Trade-seeded vacancy:** a newly traded player seeded at `b=20` (tier B) who is
  Out vacates 20.00 to tier-C receivers on the new team; e.g. receivers b12/b8
  (`m=1`) receive 12.00/8.00 (∝ baseline, caps not binding) → finals 24.00/16.00.
  A trade-seeded receiver is tiered by their seeded baseline the same way.
- **Fallback:** unusable/ambiguous submission, no eligible report, or `A=0` → both
  injury-aware arms equal `rolling` for that team (label `fallback_baseline`),
  still scored (§6) and counted.
- **Degeneracy:** if every roster player is Probable, no `m=1` receiver exists;
  steps 1–4 allocate 0 and the proportional residual reproduces `proportional`
  exactly. Diagnostics must show residual = V so such team-games are identifiable.

### 4.5 Scoring fragment (union and zeros)

Using Example 1 with invented regulation-normalized actuals summing to 240
(A0, B22, C33, D31, E30, F22, G19, H15, I10, J28, K16, cold L14 — L played despite a
0 projection in both arms), the union has 12 players and team-game MAE is
**P 3.5761** vs **C 4.6667**. This single invented game favors P; it illustrates only
the arithmetic (omitted participants and projected non-players both count as zeros),
not evidence for either arm.

## 5. Frozen constants for #543 (copy into code/config; changing any is a new protocol)

| Constant | Value |
| --- | --- |
| Team minutes / history games | 240 / 10 (existing `TEAM_MINUTES`, `HISTORY_GAMES`) |
| Status multipliers | Available/unlisted 1.00, Probable 0.85, Questionable 0.50, Doubtful 0.25, Out 0.00 |
| Tier thresholds on `b` | A ≥25, B [15, 25), C (0, 15), Cold = 0 |
| Redistribution final cap (steps 1–3) | 40.0 regulation minutes |
| Cold-stage cap (step 4) | 20.0, equal weights |
| Vacancy order | Descending vacancy, then ascending `player_id` |
| Origin / freeze | Tip−30 min / frozen ≤ tip−25 min; report <24 h old at origin |
| Bootstrap | 10,000 replicates, seed 170 (§6) |
| Enrollment gates | 8 weeks, ≥200 expected games, ≥90% both-teams usable (§7) |

## 6. Scoring

### 6.1 Primary loss (regulation-normalized player-minute MAE)

For each team-game, normalize actual minutes to 240 regulation minutes
(`actual_norm = actual · 240 / Σactual` for that team; undefined if Σactual = 0).
The player set is the *common union* `U` of players projected >0 by `role` or by
`proportional`, and players with `actual_norm > 0` — the same `U` and denominator for
both arms in that team-game. Missing dict entries count as 0 projected; projected
players who did not play count as 0 actual; actual participants omitted by a
projection count as 0 projected. No player is dropped for being cold, traded,
fallback, or a late scratch.

`MAE_team-game(arm) = (1/|U|) · Σ_{p∈U} |proj_arm(p) − actual_norm(p)|`;
`MAE_game(arm)` = mean of the two team-game MAEs; primary arm MAE = mean of
`MAE_game` over paired games (game-equal weighting — *not* the pooled player-row
weighting used diagnostically in #170). Primary delta = `role − proportional` on
paired games. The paired set is intention-to-forecast: every enrolled game where both
teams have any forecast (including `fallback_baseline`) in both arms and a usable
actual box for both teams. Games with an `unavailable` team, or no usable actual, are
excluded from the paired delta but remain in the enrollment/coverage funnel (§7) and
are reported by reason; they are never silently dropped from the denominator.

### 6.2 Intervals (paired, seed 170, 10,000 replicates)

- **Primary interval:** paired week-block bootstrap — resample the enrolled weeks
  (the eight 7-day blocks of §7) with replacement, the same resampled weeks applied
  to both arms (fresh `numpy.random.default_rng(170)`; each replicate draws week
  indices of size = number of nonempty weeks), recomputing the game-equal mean delta
  per replicate; report the 2.5/97.5 percentiles as the 95% interval. This reuses
  #170's paired week-block specification (10,000 draws, seed 170) at the game-equal
  weighting above.
- **Sensitivity:** paired game-cluster bootstrap — resample paired games with
  replacement (fresh `default_rng(170)`, 10,000 draws), same delta definition.
  Report both intervals and per-week deltas; the decision uses the week-block interval.

### 6.3 Secondary outcomes and diagnostics

Margin RMSE and win log loss per arm (§2.3 mapping) on the same paired games, with
`role − proportional` point-estimate deltas (week-block intervals reported, but the
decision safeguard in §8 is the point estimate only). Also report, descriptively:
`rolling` on all metrics (no decision contrast), coverage/fallback/residual minutes,
trade-seed and cold counts, and deltas sliced by week, team coverage label, status
burden (vacancy minutes), and cold/trade involvement. One primary contrast and one
primary endpoint: no other contrast may be promoted post hoc. No oracle arm enters
the decision; if computed at all it is a separately labeled diagnostic file.

## 7. Prospective enrollment (executed by #535/#543 before any outcome is scored)

- **Window:** eight consecutive weeks = 56 consecutive Eastern dates `[D, D+55]`
  (Week 1 = `D..D+6`, …, Week 8 = `D+49..D+55`), regular-season games only (`002`
  prefix; playoff games in the span are excluded from the denominator and listed).
  **Expected denominator:** ≥200 regular-season games in the schedule snapshot pinned
  at enrollment, with first/last date and included `game_id`s recorded by digest and
  an independently timestamped receipt before the first enrolled origin. A window
  with <200 expected games must not enroll.
- **Coverage gate:** ≥90% of expected games with *both teams usable* — each team's
  #170 coverage label in {`availability`, `availability_with_unmatched`} with an
  available baseline — and ≥8 nonempty weeks in the paired set. Below either gate the
  result is **inconclusive** (§8), however favorable the paired subset looks.
- **Freeze:** one immutable forecast receipt per game by T−25 (§2); late or missing
  receipts are coverage failures against the full denominator, even if the actual tip
  moves later. Late scratches/returns after the freeze are outcomes, categorized only
  after scoring.
- **Schedule corrections (predeclared, exhaustive):** the pinned snapshot defines the
  denominator regardless of capture coverage. A revision known ≤ origin (tip/team
  change) is the schedule of record for that game's origin; at most one scored
  forecast per `game_id` — the first valid freeze stands. A revision after origin
  changing tip/teams/matchup invalidates that forecast (coverage failure, no
  refreeze). Cancellation/postponement with no replacement tip inside the window
  removes the game from paired scoring but not from the expected denominator
  (funnel category reported); a same-`game_id` reschedule inside the window keeps the
  game enrolled once, with origin recomputed from the new scheduled tip (a forecast
  already frozen for the old tip stands per the first-freeze rule, and the move is
  reported). Postponement after freeze: frozen forecast retained, game unpaired if
  not played in-window.
- **Missed deadlines / failures:** every expected game lands in exactly one funnel
  category (paired; fallback-scored; unavailable roster/history; no/late schedule; no
  eligible or stale report; unusable/ambiguous submission; missed T−25 freeze;
  schedule-invalidated; cancelled/postponed; missing actual box). No imputation, no
  late admission, no substituting a later report.
- **No interim tuning or peeking:** code, constants (§5), pins (§2.3), and this
  protocol are frozen by commit/config digest before the first origin. Capture-health
  monitoring may use receipt *counts only* — never outcomes joined to arms, never
  interim deltas, no early stopping for efficacy or futility, window runs its full
  eight weeks. Any post-pin change, rating refresh, or outcome peek before the
  after-window scoring run is a logged deviation forfeiting confirmatory status.
  Scoring runs once, after the window closes and all enrolled actuals are complete.
- **Independent pre-enrollment review (gate, not optional):** a reviewer who is not
  the implementer verifies, before the first enrolled origin: (i) constant-for-constant
  match with §5 and the §4 examples reproduced from code; (ii) `rolling`/`proportional`
  parity with pinned #170 behavior on synthetic/development cases (`role` with
  `V=0`, all-Probable degeneracy, and fallback cases must match `proportional`/
  `rolling` exactly); (iii) clock/freeze guards fail closed; (iv) denominator, rating,
  pace, and calibration pins; (v) bootstrap seed/draws/weighting; (vi) no #489/#240
  imports or inputs anywhere in the forecast path (AST/path guard, as in
  `tests/test_market_eval_lineage.py`); (vii) this falsification rule (§8) is the
  scorer's pass condition. Sign-off (reviewer, date, commit + config digests) is
  recorded in #535 before enrollment.
- **Exclusions:** #489 confirmed starters, severity tiers, pregame-lineup/market
  captures, and the #489 experimental arms are outside this comparison (they also
  postdate the T−30 origin). #240 skill-context features (`tm_rot`/`opp_rot`, skill
  ratings as contexts) are outside: ratings enter only through the frozen §2.3 team
  mapping, identical in every arm. Either exclusion breached = deviation.

## 8. Decision rule and falsification

The candidate is **supported (minutes only)** iff *all* hold; otherwise it is not adopted:

1. **Coverage gates pass:** ≥200 expected games, ≥90% both-teams usable, ≥8 nonempty
   weeks. If any fails → **inconclusive**: report coverage and the paired diagnostics,
   keep `proportional`, and do not interpret the MAE delta either way.
2. **Primary minutes gate:** upper bound of the 95% paired week-block interval for
   `role − proportional` MAE (§6.1–6.2) is **strictly below 0**.
3. **Team-outcome safeguards (point estimates only):** `role − proportional` margin
   RMSE ≤ 0 **and** win-log-loss delta ≤ 0 on the paired games.

Gate 2 failing with gates 1/3 passing falsifies the hypothesis as specified (retain
`proportional`; the tier rule, caps, and thresholds may not be retuned on this window
and re-claimed — a variant needs a new prospective window). A pass supports only the
redistribution for minutes projection; team-outcome CIs are reported but no
team-outcome improvement is claimed, and nothing here validates #489 starters or
#240 skill context. Insufficient coverage is inconclusive, never a pass.

## 9. Limitations

- Tiers proxy rotation role from baseline minutes alone; they are not positions,
  lineups, or matchups. Two players in the same tier need not be physical
  substitutes — that coarseness is part of the hypothesis being falsified.
- Thresholds (15/25), caps (40/20), and the next-tier-first order are frozen round
  constants chosen for legibility, not fitted values; the protocol tests this rule,
  not the family of tier rules.
- The candidate coincides with `proportional` whenever `V=0`, on every
  `fallback_baseline` team-game, and in the all-downgraded degeneracy (§4.4); the
  effective sample for the contrast is the set of team-games with usable reports and
  positive vacancy, which #543 must report (stage-minute totals make this auditable).
- Eight weeks / ≥200 games gives week-block precision similar in spirit to #170's
  registration; team-outcome safeguards are point-estimate guards, so a pass does not
  establish a margin/log-loss improvement.

## 10. #543 implementation checklist (derived from this protocol)

1. Add `role` minutes + `role_label` + stage diagnostics (§3.5) to the #170 forecast
   path as a pure function of frozen `b`, `m`, roster tiers; no new inputs, no #489/#240
   imports (guard-tested).
2. Unit tests reproducing §4.1–4.3 exactly (totals 240, stage minutes), §4.4 fragments,
   degeneracy and fallback equalities, caps/water-filling, cold/trade-seed handling,
   and clock/freeze fail-closed behavior.
3. Scorer implementing §6 (common-union normalized MAE, game-equal weighting, week-block
   primary + game sensitivity at seed 170 × 10,000, secondary safeguards, full funnel).
4. Parity tests: `rolling` vs. #39 lineage and `proportional` vs. pinned #170 on
   synthetic/development cases, recorded for the §7 pre-enrollment review.
5. No enrollment, capture changes, or window selection in #543 beyond what §7 pins
   require; enrollment itself is #535.
