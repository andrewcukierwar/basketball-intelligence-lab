# M12 minutes protocol (#542, revised): learned substitution shares vs. #170 proportional

**Status:** Prospective protocol only; no window started, no code changed by #542.
Implementation #543; enrollment/linking #535 (links #542 by issue number, cites this
file's commit digest). Parent #48. Controls #39/#170/#55. Excluded: #489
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
(origin+5); scorer verifies origin ≤ generated ≤ frozen ≤ tip−25. Schedule, roster,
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

From pinned #484-format stint ledgers (canonical stint+lineup; complete/accepted
streams only, regular season `002` only; latest stream revision known by origin),
for the forecast team only, over games with Eastern `game_date` in
`[origin_date−365d, origin_date)` **and** `available_at ≤ origin` (strictly prior
games; future stints can never affect earlier shares — unit-tested in §8):
consecutive stints in the same game+revision and **same period** define a direct
transition; interperiod changes are excluded. With `Out`/`In` the team's leaving/
entering sets, require `|Out|=|In|=k≥1`; each `(x∈Out, r∈In)` pair adds fractional
count `W_{x→r} += 1/k` (k-for-k). `N_x=Σ_r W_{x→r}` is x's fractional direct-off
support. A subbed-off player is a rotation event only — never an injury/DNP label.
Player tier for pooling: A `b̄≥25`, B `15≤b̄<25`, C `0<b̄<15`, where `b̄` is minutes
per team-game over the same 365-day window (current-game tiers use final `b_i`).

### 3.2 Shares: direct counts pooled with role and team priors

Receivers `R={r: m_r=1.00, b_r>0, on origin roster for this team}` (available/
unlisted only; downgraded and cold players never receive; traded-away never receive).
For vacated `x` (`b_x>0`, `m_x<1`, vacancy `v_x=b_x−a_x>0`), with `κ=10` frozen
pseudo-count: `u_{x,r}=W_{x→r}+κ·q_{x,r}`, `s_{x,r}=u_{x,r}/Σ_{R}u_{x,·}`, where
`q_{x,r}` is the mean of (i) **role share**: direct entries to `r` from historical
teammates in tier(x), over `R`; and (ii) **team share**: all direct entries to `r`
for this team, over `R` (either term omitted if its denominator is 0; `q=0` if both
are). History to players outside `R` is dropped before normalizing. Increments sum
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

**FX1 (pooling).** X Out (`V=34`, tier A, `N_X=24`). Direct `W_X`: A12, B2, D6, E4
(others 0). Role (tier-A vacated→r): A14 B6 C4 D8 E6 F3 G2 H2 I1 J0 K0 (Σ46).
Team entries to r: A20 B10 C8 D12 E9 F6 G5 H4 I3 J2 K1 (Σ80).
`u=W+10q` (Σu=34): A14.77 B3.28 C0.93 D7.62 E5.21 F0.70 G0.53 H0.47 I0.30 J0.13 K0.06;
shares A.4345 B.0964 C.0275 D.2241 E.1534 F.0206 G.0156 H.0137 I.0087 J.0037 K.0018.
Finals `C`: A46.77 B31.28 C24.93 D29.62 E25.21 F18.70 G16.53 H14.47 I12.30 J10.12
K10.06 X0 (Σ240, max≤48 feasible). Proportional A–K: 37.28 32.62 27.96 25.63 23.30
20.97 18.64 16.31 13.98 11.65 11.65.

**FX2 (simultaneous).** X Out (34) + D Questionable (`a_D=11`, `v_D=11`); `V=45`.
`N_X=26` (`W_X`: A8 B3 C2 D6 E5 F2), `N_D=23` (`W_D`: E8 F5 A3 B2 C2 G2 H1).
Shares over `R` (excl. X,D): X→ A.3436 B.1523 C.1108 E.2243 F.0997 G.0249 H.0221
I.0139 J.0056 K.0028; D→ A.1365 B.0948 C.0922 E.2988 F.1928 G.0919 H.0554 I.0188
J.0125 K.0063. Finals: A45.18 B34.22 C28.78 D11.00 E30.91 F23.51 G17.86 H15.36
I12.68 J10.33 K10.16 X0 (Σ240, feasible). `P`: A39.38 B34.46 C29.54 D13.54 E24.62
F22.15 G19.69 H17.23 I14.77 J12.31 K12.31.

**FX3 (fallbacks).** (a) FX2 with `N_D=7<20` → `thin_history`, emitted = `P` exactly.
(b) Baseline V30 S40 T38 U36 W34 Y32 Z30, V Out, shares S.30/T.70 → would-be
S49.00/T59.00 >48 → `infeasible_cap`, emitted = `P` (S45.71…). (c) Cold L (`b=0`,
`W_X→L=9` in history): `C_L=0` always. (d) All others `m<1` → `no_eligible_receiver` = `P`.

## 5. Chronological offline development screen (gate before enrollment; #543)

Purpose: falsify/advance the *share estimator* offline. It is not confirmatory and
uses no injury labels/DNP inference. Cohort: pinned #484 ledgers, regular season,
complete/accepted streams; dev = final two ledger seasons recorded by digest before
running, after a 365-day burn-in. For each dev game (chronological), compute `b`
(last-10 strictly prior box, origin roster by prior appearances) and shares from
history with `game_date < dev_date` and `observed_date < dev_date` (expanding).
For every direct same-period off→on transition in the dev game and each `x∈Out`,
realized fractional entry share (1/k to each entrant) is the outcome; candidate
share `s_{x,r}` (pooling as §3.2, `R` = on-team `b>0` players) is compared with the
proportional share `b_r/Σ_R b`. Loss: MAE over `R` per x-event, averaged over events.
Primary set = candidate-active events (`N_x≥20`, `s` defined); report active fraction
overall/by slice (advance also requires active fraction ≥50% overall). Slices:
role = tier(x) (A/B/C); vacancy size = x's regulation minutes remaining at the sub
(48 − elapsed regulation minutes; OT subs fall in the <12 bin): [0,12), [12,24), [24,48].
**Gate:** candidate MAE − proportional MAE < 0 (point estimate) and active ≥50%, else
do not advance (no retuning constants on this dev cohort and re-screening). Leakage
unit test: shares at origin `t` are bitwise unchanged when later stints are appended.

## 6. Prospective scoring (unchanged from prior protocol)

Primary loss: actual minutes normalized to 240 per team-game; common union `U` of
`role`/`proportional` positives and `actual_norm>0` (same `U` both arms; zeros count;
fallback games included). `MAE_team-game` → mean over teams = game MAE → mean over
paired games (game-equal; paired = both teams forecasted in both arms + usable actuals;
unavailable/missing-actual games stay in the funnel). Intervals: paired week-block
bootstrap (resample weeks, same draws both arms, fresh `default_rng(170)`, 10,000
replicates, percentile 95%) primary; paired game-cluster bootstrap (same seed/draws)
sensitivity. Secondary: margin RMSE / win log loss via §2 mapping on paired games
(point-estimate safeguards only). Report by week, coverage label, vacancy minutes,
tier, cold/trade involvement, and candidate-active/thin/infeasible fractions.

## 7. Enrollment and prospective decision (#535; gate in §5 must pass first)

Eight consecutive weeks = 56 Eastern dates `[D,D+55]` (7-day blocks = bootstrap
weeks), regular season only; ≥200 expected games in the snapshot pinned (digest +
independent timestamp) before the first origin, with game IDs listed. ≥90% of expected
games both-teams usable (#170 labels `availability[_with_unmatched]`, baseline present)
and ≥8 nonempty weeks, else **inconclusive**. One immutable forecast per game by
T−25; late receipts = coverage failures (later actual tip does not cure). Pinned
snapshot defines the denominator; corrections only as predeclared here: revision
known ≤origin governs that origin (first valid freeze stands, one forecast/game);
post-origin tip/team changes invalidate (no refreeze); cancelled/postponed out of
window stays in denominator, out of paired scoring; in-window same-ID reschedule
keeps one enrollment. Every expected game gets one funnel category; no imputation or
late admission. Code/constants/pins frozen by digest pre-origin; receipt-count
monitoring only, no interim outcome/delta peeking, no early stopping, single scoring
run after window close. Independent pre-enrollment review (non-implementer) verifies
§4 fixtures, thin/infeasible/48/240 guards, dev-screen result, clock guards, pins,
bootstrap spec, no #489/#240/stint-leakage paths, and records sign-off in #535.
#489 starters/severity/market and #240 skill context remain outside all arms.

**Decision:** supported (minutes only) iff dev gate (§5) passed, coverage gates pass,
upper 95% week-block bound for `role−proportional` MAE < 0, and point-estimate
margin-RMSE and win-log-loss deltas ≤ 0. Coverage failure = inconclusive (keep `P`);
CI failure = falsified as specified (keep `P`, no retuning on the window).

## 8. #543 checklist

Implement §3 as one pure function of frozen `b,m`, origin roster, and pinned stint
history (observed cutoff enforced at the loader); emit §3.3 diagnostics. Tests:
FX1–FX3 exact; k-for-k multi-subs; simultaneous absences; thin/no-receiver/infeasible
fallbacks equal `P`; cold stays 0; traded-in/out cases; future-stint leakage invariance;
48/240 assertions fail closed; clock/freeze guards; parity of `rolling`/`proportional`
with #170; §5 dev screen + slices. No enrollment in #543.
