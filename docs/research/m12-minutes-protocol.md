# M12 minutes protocol (#542, revised): learned substitution shares vs. #170 proportional

**Status:** Prospective protocol only; no window started, no code changed by #542.
Implementation #543; enrollment/scoring #544. Contract #535 (`m12-contract.md` at
`6ec4af0`) governs clocks and week blocks. Pin both document digests before enrollment. Parent #48. Controls #39/#170/#55. Excluded: #489
starters/severity/market, #240 skill context, and any inference of injury from a
historical DNP/nonappearance (vacancy comes only from the #55 report at origin).

## 1. Question

At T−30, does reallocating vacated minutes by **learned direct-substitution shares**
(prior same-team stints, pooled with role/team tendencies) beat #170's injury-weighted
**proportional** redistribution, all other inputs identical? Single primary contrast:
`role − proportional`. Failure in §5 (dev screen) or §7 (prospective) retains proportional.

## 2. Frozen controls and shared inputs (all arms identical)

Reuse pinned #170 paths (`availability_minutes.forecast_minutes`/`roster_minutes`/
`freeze_forecast`; digest at enrollment). Origin = scheduled tip−30; freeze ≤ tip−25
(origin+5); scorer verifies origin ≤ generated ≤ frozen ≤ tip−25 and separately
**frozen < independently witnessed actual tip** (scheduled tip/fetch never proves actual tip), with predictions
**and** denominator independently timestamped (#535 contract). Schedule, roster,
box and report must be known by origin (report <24 h old, exact schedule/game/team
crosswalk, latest eligible selected, tie → none; name matching and whole-team checks
frozen as #170, incl. pinned `allow_unmatched_players` handling).

- **Rolling `b`:** last-10 earlier team games (prev-season last-10 if none this
  season), origin roster only, trade-seeded, rescaled to 240. Cold (`b=0`) absent = 0.
- **Proportional `P` (#170):** `a_i=b_i·m_i`, `m` = Available/unlisted 1.00, Probable
  0.85, Questionable 0.50, Doubtful 0.25, Out 0.00 (applied **once**); `P_i=a_i·240/Σa`.
  Unusable/ambiguous/missing submission, no eligible report, or `Σa=0` → `P=b`;
  no roster/baseline → unavailable. Logged as coverage failures.
- **Team mapping:** one pinned rating snapshot (digest, `as_of` before first origin),
  pace, calibration `a,b,σ`, Φ(margin/σ) — identical all arms/weeks, never refreshed.

## 3. Candidate `role`: pooled direct-substitution shares (single algorithm)

### 3.1 History: direct off→on transitions (#484 stint ledgers)

From pinned #484-format stint ledgers (canonical stint+lineup), joined to
`game_stream` on `(game_id, stream_revision = revision)` for `available_at`,
`complete`, `quality` (and game table for `game_date`/regular season; complete/
accepted streams, regular `002` only; latest revision with `available_at ≤ origin`
per game), for the forecast team only, over games with Eastern `game_date` in
`[origin_date−365d, origin_date)` **and** `available_at ≤ origin` (strictly prior
games; future stints can never affect earlier shares — unit-tested in §8):
consecutive stints in the same game+revision and **same period** define a direct
transition; interperiod changes are excluded. With `Out`/`In` the team's leaving/
entering sets, require `|Out|=|In|=k≥1`; each `(x∈Out, r∈In)` pair adds fractional
count `W_{x→r} += 1/k` (k-for-k). `N_x=Σ_{all r}W_{x→r}` (including receivers now
outside `R` — traded/cold/downgraded) is x's fractional direct-off support. A
subbed-off player is a rotation event only — never an injury/DNP label. Tiers:
*historical* tier of each `x'` from its 365-day total minutes divided by all observed team games in the window `b̄`
(A `≥25`, B `[15,25)`, C `(0,15)`); the *current* vacated player's tier, which
selects the role pool in §3.2, from current final `b_x`.

### 3.2 Shares: direct counts pooled with role and team priors

Receivers `R={r: m_r=1.00, b_r>0, on origin roster for this team}` (available/
unlisted only; downgraded and cold players never receive; traded-away never receive).
For vacated `x` (`b_x>0`, `m_x<1`, vacancy `v_x=b_x−a_x>0`), with `κ=10` frozen
pseudo-count: `u_{x,r}=W_{x→r}+κ·q_{x,r}`, `s_{x,r}=u_{x,r}/Σ_{R}u_{x,·}`, where
`q_{x,r}` is the mean of (i) **role share**: `Σ_{x': hist-tier(x')=current-tier(x)}W_{x'→r}`
(x itself included in its own pool) over denominators restricted to `R`; and
(ii) **team share**: `Σ_{all x'}W_{x'→r}` over `R` (either term omitted if its
denominator is 0; `q=0` if both are). History to players outside `R` is dropped
only at this normalization (it still counts in `N_x`). Increments sum
over simultaneous vacancies (order-free): `c_i=a_i+Σ_x v_x·s_{x,i}` on `R`, else `c_i=a_i`.

### 3.3 Support, feasibility, fallbacks (fail closed to unchanged proportional)

Constants: `Nmin=20`, `κ=10`, hard cap **48.0** regulation minutes, budget **240**.
Emit per player: `b_i, m_i, a_i, P_i, c_i, tier, W, N_x, s, increment`, plus team label:

- `no_vacancy` (`Σv=0`): `role=P=b`.
- `thin_history`: any vacated `x` with `N_x<20`, or no stint source, or `Σ_R u_x=0`
  → whole team-game `role=P` (unchanged #170, incl. its baseline fallback cases).
- `no_eligible_receiver`: `V>0` but `R` empty → `role=P`.
- `infeasible_cap`: would-be `c_i>48` for any `i` (incl. `a_i>48`), or `|Σc−240|>1e-6`
  → never emitted as a valid candidate; team falls back to `P` with this label and the
  would-be values logged. There is **no uncapped residual and no cold expansion**:
  cold `b=0` players stay 0 in `role` exactly as in `P`, even with stint history.
- Trades: history counts only on the forecast team, so a traded-in vacated player
  normally has `N_x≈0` → `thin_history`; a traded-in receiver has no same-team
  entries (`W=q=0`) and receives 0. Departed players are never projected.
- Otherwise `role_redistribution`, with scorer assertions `Σc=240`, `0≤c_i≤48`,
  increments only on `R`, `m<1` players exactly `a_i`. Any assertion failure in
  emitted candidate minutes is a coverage/validity failure, never a scored pass.

## 4. Numerical fixtures (display 2 dp; #543 tests must reproduce)

Baseline §4.1/4.2 (Σ240): X34, A32, B28, C24, D22, E20, F18, G16, H14, I12, J10, K10.

Source prior table (365-day same-team `W_{x'→r}`; blanks = 0). Historical tiers by
`b̄`: X31/A29/B27 = A, D21/E19/Z18 = B (Z departed, outside every current `R`).
`N_{x'}` sums **all** columns incl. outside-`R` (Z, X): X28, A28, B23, D25, E25, Z13.

| x' | A | B | C | D | E | F | G | H | I | J | K | Z | X |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| X (A) | 8 | 3 | 2 | 6 | 5 | 2 | | | | | | 2 | |
| A (A) | | 4 | 3 | 5 | 6 | 3 | 2 | 1 | | | | 1 | 3 |
| B (A) | 5 | | 4 | 3 | 4 | 2 | 2 | 1 | 1 | | | | 1 |
| D (B) | 3 | 2 | 2 | | 8 | 5 | 2 | 1 | | | | 1 | 1 |
| E (B) | 4 | 3 | 3 | 5 | | 4 | 3 | 2 | 1 | | | | |
| Z (B) | 2 | 1 | 1 | 2 | 3 | 2 | 1 | | | 1 | | | |

Role numerators (rows pooled by historical tier, including the vacated player when tiers match):
A-pool (X+A+B): A13 B7 C9 D14 E15 F7 G4 H2 I1 J0 K0 Z3 X4. B-pool (D+E+Z):
A9 B6 C6 D7 E11 F11 G6 H3 I1 J1 K0 Z1 X1. Team totals (all rows):
A22 B13 C15 D21 E26 F18 G10 H5 I2 J1 K0 Z4 X5 (Σ142=ΣN). Denominators in `q`
restrict these to current `R` (FX1: role 72, team 133; FX2: X role 58 / D role 54, team 112).

**FX1 (pooling).** X Out (`V=34`, current tier A, `N_X=28`). `u_X=W_X+10q`
(Σ_R u=36): A9.73 B3.97 C3.19 D7.76 E7.02 F3.16 G0.65 H0.33 I0.14 J0.04 K0.00;
shares A.2703 B.1104 C.0886 D.2156 E.1950 F.0879 G.0182 H.0091 I.0040 J.0010 K0.
Finals `C`: A41.19 B31.75 C27.01 D29.33 E26.63 F20.99 G16.62 H14.31 I12.14 J10.04
K10.00 X0 (Σ240 before rounding, max≤48). Proportional A–K: 37.28 32.62 27.96 25.63
23.30 20.97 18.64 16.31 13.98 11.65 11.65.

**FX2 (simultaneous).** X Out (34) + D Questionable (`a_D=11`, `v_D=11`); `V=45`.
`N_X=28` (8 to outside-`R` incl. D6/Z2), `N_D=25` (2 outside-`R`: Z1/X1).
Shares over `R` (excl. X,D): X→ A.3368 B.1395 C.1149 E.2485 F.1136 G.0264 H.0132
I.0058 J.0015 K0; D→ A.1459 B.0950 C.0977 E.3085 F.2067 G.0910 H.0455 I.0055 J.0042 K0.
Finals: A45.06 B33.79 C28.98 D11.00 E31.84 F24.14 G17.90 H14.95 I12.26 J10.10 K10.00
X0 (Σ240 before rounding, feasible). `P`: A39.38 B34.46 C29.54 D13.54 E24.62 F22.15
G19.69 H17.23 I14.77 J12.31 K12.31. Note D=11.00 vs `P_D`=13.54 is **not** learned
sharing: downgraded players keep `a_i` in `role` but are scaled up by `P`; §6 reports
this downgraded (`m<1`) slice separately so redistribution mechanics are not credited
to substitution learning.

**FX3 (fallbacks).** (a) FX2 with `N_D=7<20` → `thin_history`, emitted = `P` exactly.
(b) Baseline V30 S40 T38 U36 W34 Y32 Z30, V Out, shares S.30/T.70 → would-be
S49.00/T59.00 >48 → `infeasible_cap`, emitted = `P` (S45.71…). (c) Cold L (`b=0`,
`W_X→L=9` in history): `C_L=0` always. (d) All others `m<1` → `no_eligible_receiver` = `P`.

## 5. Chronological offline development screen (gate before enrollment; #543)

Purpose: falsify/advance the *share estimator* offline. Not confirmatory; no injury
labels/DNP inference. Cohort: pinned #484 ledgers, regular season, complete/accepted
streams; dev = final two ledger seasons (digests recorded pre-run) after 365-day
burn-in, expanding chronologically. **Availability caveat:** historical builds are
capture-bound bulk captures (their `available_at` postdates historical origins —
e.g. the Nov-23 capture fails as an as-of clock), so §5 history uses
`game_date < dev_date` and `observed_date < dev_date` as a *retrospective proxy*
only, labeled as such; it never claims prospective as-of validity (§7 readiness).
For this screen only, use a prior-box roster proxy. Take the players with positive
minutes for this team in its last ten completed earlier games (use the previous
season's last ten only if no current games), omitting those whose most recent
earlier appearance was for another team. Use minutes per team game over those games,
including zeros, rescaled to 240 as dev `b`. Do not use the target box, final
active list, later lineups or a same-day trade to select players. Count a missing
baseline or a leaving player without positive baseline as inactive in the denominator.
Unit = the whole direct transition (`Out→In`, `k=|In|`; no invented x→r pair labels):
eligible set `E` = on-team players off-court in the pre-transition lineup with
dev-baseline `b>0` known right before the event (no lookahead to who enters).
**Both** arms are restricted/renormalized to `E`: candidate prediction = mean of
`s_x` over `x∈Out`; proportional = `b_r/Σ_E b`; target = `1/k` on each entrant in
`In∩E`, 0 else on `E` (renormalized only if `In∩E` nonempty). If `E` is empty or
`In∩E` is empty, the transition is `zero_eligible_target`: excluded from MAE,
counted/reported, and counted against the active fraction. Primary set =
candidate-active transitions (every `x∈Out` has `N_x≥20`, `s_x` defined); loss =
MAE over `E` per transition, averaged over transitions. Slices: **vacancy size** =
mean baseline minutes of `Out` players, bins [0,15)/[15,25)/[25,∞) (also the role
slice); separately, **time remaining** = regulation minutes left at the sub
(48 − elapsed; OT → <12 bin): [0,12)/[12,24)/[24,48]. **Gate:** candidate −
proportional MAE < 0 and active fraction ≥50% of *all* direct transitions, else do
not advance (no retuning on this cohort and re-screening). Leakage unit test: shares
at `t` bitwise unchanged when later stints are appended.

## 6. Prospective scoring (#544 implements/tests; not the #170 runner scorer)

The independent scorer is built in #544 (§8) — not `availability_170_runner`'s pooled
scorer/bootstrap. Primary loss: actual minutes normalized to 240 per team-game;
common union `U` of `role`/`proportional` positives and `actual_norm>0` (same `U`
both arms; zeros count; fallback games included). `MAE_team-game` → mean over teams
= game MAE → mean over paired games (game-equal; paired = both teams forecasted in
both arms + usable actuals + witnessed actual tip after freeze; unavailable/missing
games stay in the funnel). Intervals: paired week-block bootstrap (resample
Monday–Sunday ET weeks, same draws both arms, fresh `default_rng(170)`, 10,000
replicates, percentile 95%) primary; paired game-cluster bootstrap (same seed/draws)
sensitivity. Secondary: margin RMSE / win log loss via §2 mapping on paired games
(point-estimate safeguards only). Report by week, coverage label, vacancy minutes,
tier, cold/trade, candidate-active/thin/infeasible fractions, and a **downgraded
slice** (`m<1` players, who receive no redistribution in `role`) separately from
receiver (`m=1`) players.

## 7. Enrollment and prospective decision (#544; dev gate §5 must pass first)

**Prerequisite:** §3 needs genuinely rolling stint ledgers (`available_at ≤ origin`
at forecast time). No 2026–27 #484 ledger exists at protocol time; enrollment is
blocked until rolling ledgers for the current season are independently ready
(coverage/quality receipts verified in #544). Historical dev (§5) is exempt (proxy).
Window: eight consecutive **Monday–Sunday ET blocks** (56 dates, `D` a Monday;
blocks = bootstrap weeks), regular season only; ≥200 expected games in the
**independently timestamped** denominator snapshot (digest + game IDs) pinned before
the first origin. ≥90% of expected games both-teams usable (#170 labels
`availability[_with_unmatched]`, baseline present) and ≥8 nonempty weeks, else
**inconclusive**. One immutable, independently timestamped forecast per game by
T−25, verified `frozen < witnessed actual tip`; late receipts = coverage failures
(later actual tip does not cure). Pinned
snapshot defines the denominator; corrections only as predeclared here: revision
known ≤origin governs that origin (first valid freeze stands, one forecast/game);
post-origin tip/team changes invalidate (no refreeze); cancelled/postponed out of
window stays in denominator, out of paired scoring; in-window same-ID reschedule
keeps one enrollment. Every expected game gets one funnel category; no imputation or
late admission. Code/constants/pins frozen by digest pre-origin; receipt-count
monitoring only, no interim outcome/delta peeking, no early stopping, single scoring
run after window close. Independent pre-enrollment review (non-implementer) verifies
§4 fixtures, thin/infeasible/48/240 guards, dev-screen result, clock guards, pins,
bootstrap spec, rolling-ledger readiness, no #489/#240/stint-leakage paths, and
records sign-off in #544.
#489 starters/severity/market and #240 skill context remain outside all arms.

**Decision:** supported (minutes only) iff dev gate (§5) passed, coverage gates pass,
upper 95% week-block bound for `role−proportional` MAE < 0, and point-estimate
margin-RMSE and win-log-loss deltas ≤ 0. Coverage failure = inconclusive (keep `P`);
CI failure = falsified as specified (keep `P`, no retuning on the window).

## 8. #543 / #544 checklist

**#543 (estimator):** implement §3 as one pure function of frozen `b,m`, origin
roster, and pinned stint history joined to `game_stream` (availability enforced at
the loader); emit §3.3 diagnostics. Tests: FX1–FX3 exact (incl. table-derived priors,
`N` over all receivers); k-for-k multi-subs; simultaneous absences; thin/no-receiver/
infeasible fallbacks equal `P`; cold stays 0; traded-in/out; future-stint leakage
invariance; 48/240 assertions fail closed; clock/freeze guards; `rolling`/
`proportional` parity with #170; §5 dev screen (whole-transition comparator, slices).
No enrollment in #543. **#544 (enrollment + scorer):** rolling-ledger readiness gate;
Monday-start denominator pin + independent timestamps (denominator, predictions,
actual tip); enrollment/funnel per §7; independent scorer implementing §6 exactly —
common-union regulation-normalized MAE, team-game→game averaging, fallbacks/zeros
counted, paired set incl. witnessed-tip rule, seed-170/10,000 week-block primary +
game sensitivity, secondary safeguards, downgraded-slice reporting — with unit tests
for each (explicitly *not* reusing the #170 runner's pooled scorer/bootstrap) and the
§7 pre-enrollment review recorded in #544.
