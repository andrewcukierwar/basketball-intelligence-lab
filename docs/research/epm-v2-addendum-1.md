# EPM v2 addendum 1: Skills parity reference and the in-memory outcome clock

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Amends [the EPM v2 protocol](epm-v2-protocol.md) (SHA-256 `4caacaf6d4e17309251d22681a512b931a61e012e275cb65c062f02b8cfffa31`)

**Status.** This addendum is outcome-free. It was written before any v2 score existed. The only v2 run so far is an outcome-free plumbing check: the #215 anchor on two raw arms. That check revealed outcomes inside its own process but scored nothing. The addendum takes effect when it lands on `main`, and the runners pin its SHA-256 alongside the protocol's. Everything in the protocol not changed here stands.

## 1. Skills parity reference (replaces the "Skills" item of §7 "Parity gates")

Neither reference named in the protocol exists:

- **No predictions on the common universe.** #148's archived development predictions (`issue-148-v1/predictions_development.npz`: 447,082 possessions in the ten 2021–23 blocks) were made on #148's own row set. That row set is `issue-93-v1` (the #35 rows for row seasons 2019–22, with no #138 anti-join), not the §2 common universe.
- **No per-cutoff prior values.** #148 recorded its fits (`fits.json`), bundles (`bundles.json`) and aggregate results, but not the priors at each cutoff.

Read literally, the gate would make `skills` unavailable because of a missing archive, not because of a failed check. It is therefore replaced with this one:

- **Reference.** The pinned #148 manifest (`6d988c3af63c0034674e50824221de030bf64729928c6f93044a8c96bc91c697`) and its archived `ei` development predictions.
- **Construction under test.** The v2 construction (`bil.models.epm.v2_inputs`), using:
  - the `full` candidate of the dated #148 fits `contiguous@2021-07-21` (for 2021–22) and `contiguous@2022-06-17` (for 2022–23), from `fits.json` under that manifest;
  - the #125 bundles for 2021 and 2022, loaded from the archived `issue-125-v1/results.json` and checked, not refit. Their `fit_id`s must equal #148's `bundles.json` values `8dfa245f8ea16c05` (2021) and `5ded2d1d85c17423` (2022);
  - the §4.1 S-3..S history rule through `skill_prepared`;
  - `W2`, (8000, 8000) and the #35 block calendar.
- **Requirement.** On `issue-93-v1`, the construction must reproduce all ten blocks' archived `ei` predictions to 1e-6, with identical ordered possession identities.
- **What a pass shows.** The v2 code computes #148's Skills priors for #148's player set. Players in the common universe who are absent from `issue-93-v1` go through the same code but have no reference values.
- **On failure.** `skills` is unavailable.
- **Daily Skills reproducibility** (§4.1). This means that at every origin:
  - `check_bundle(bundle, origin, S)` and the pinned source-view check in `bundle_values` pass;
  - the bundle and fit IDs equal those above.

  No reference values exist beyond the ten gated cutoffs.

The raw stage-1 gate (all 35 cells against #215 receipt `569f2e83…`) and the daily v1 anchor are unchanged. The anchor compares fitted arrays against #215's W2 (8000/8000) block fits. The #215 inner output holds 49 per-arm rating arrays for each of the eight inner blocks.

## 2. Universes and the outcome clock (clarifies §5–§7)

Each stage loads its development seasons into memory once, builds the sparse design once, and slices and weights it at each origin.

- **Outcome clock.** Every row in the scored season starts with an absent (NaN) response. At each origin, the runner:
  1. fits all arms on rows dated strictly before the origin;
  2. writes and hashes the frozen forecast keys and predictions;
  3. only then reads that origin's window of outcomes into the in-memory responses, and writes those outcomes to a separately hashed file.

  The window is one day for stages 2 and 3 and one block for stage 1. This is the #218 daily pattern, and it satisfies the protocol's "freeze before outcome access" rule.
- **Separate universes.** Stage 1 and stages 2 and 3 each use their own process and universe. No universe receives outcomes on or after the cutoff before that origin's forecasts freeze.
- **K0 surrogate.** The §6 surrogate is built by the scorer after the stage-2 run is complete, from a separate load of that season's regular-season rows. Its digest is recorded before the frozen opening ratings are joined. Its outcomes never enter a stage-2 or stage-3 universe.
- **Players seen only later.** Their columns are exactly zero in every earlier fit. The offset form passes no prior to the penalty rows, LSQR starts from zero, and the solver sets inactive blocks to zero. Other coefficients can move by floating-point rounding, because a larger design changes summation order. On the 2021–22 R1–R4 plumbing check, the v1 and `CAREER-H365` arms matched #215's per-block fits within 1.5e-14.
- **Tests.**
  - Poisoning tests perturb every unrevealed response and every row after the scored window, keeping the player set. They require bitwise-identical frozen outputs.
  - Tests that add future-only player identities require agreement within 1e-9.
