# EPM v2 addendum 1: Skills parity reference and the in-memory outcome clock

[Issue #438](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/438) · Amends [the EPM v2 protocol](epm-v2-protocol.md) (SHA-256 `4caacaf6d4e17309251d22681a512b931a61e012e275cb65c062f02b8cfffa31`)

**Status.** This addendum is outcome-free. It was written before any v2 fit, prediction or score existed. It takes effect when it lands on `main`, and the runners pin its SHA-256 alongside the protocol's. Everything in the protocol not changed here stands.

## 1. Skills parity reference (replaces the "Skills" item of §7 "Parity gates")

The input check found that neither reference named in the protocol exists:

- **No predictions on the common universe.** #148's archived development predictions (`issue-148-v1/predictions_development.npz`: 447,082 possessions in the ten 2021–23 blocks) were made on #148's own #125/#35 row set, not on the §2 common universe.
- **No per-cutoff prior values.** #148 recorded its SPM fits (`fits.json`) and Skills bundles (`bundles.json`), but not the priors at each cutoff.

Read literally, the gate would make `skills` unavailable because of a missing archive, not because of any failed check. The gate is therefore replaced with this one:

- **What is checked.** The v2 Skills-prior construction must reproduce the archived #148 `ei` development predictions on #148's own row set to 1e-6 at all ten blocks, with the same ordered possession identities. The construction uses:
  - the dated #148 fits `contiguous@2021-07-21` and `contiguous@2022-06-17` from `fits.json`, under the pinned #148 manifest;
  - the #125 bundles rebuilt by `spm_skills.source_inputs`;
  - the §4.1 S-3..S history rule;
  - `W2` and (8000, 8000), with the #35 block calendar.
- **What it shows.** Passing shows that the v2 code computes #148's Skills priors exactly. Only then are those priors applied to the common universe.
- **On failure.** If the gate fails, `skills` is unavailable, as the protocol already states.

The raw stage-1 gate (all 35 cells against #215 receipt `569f2e83…`) and the daily v1 anchor (fitted arrays against #215's W2 (8000/8000) block fits) are unchanged. The audit confirmed that the #215 inner output holds per-arm fitted rating arrays for every inner block.

## 2. Implementation of daily stages 2 and 3 (clarifies §5 and §7)

Stages 2 and 3 load the common universe for each development season into memory once. They build the sparse design once and then slice and weight it at each origin.

- **The outcome clock.** Every row in the scored season starts with an absent (NaN) response. At each origin the runner:
  1. fits all arms on rows dated strictly before the origin;
  2. writes and hashes that day's frozen forecast keys and predictions;
  3. only then reads that day's outcomes into the in-memory responses, before moving to the next origin.

  This is the #218 daily pattern. It meets the protocol's "freeze before outcome access" rule at daily granularity.
- **Players seen only later.** Players who appear only after an origin have all-zero columns in that origin's window. In this solver their coefficients stay exactly zero, so the shared design does not change any fit. The daily v1 anchor and the poisoning tests check this.
- **Tests.** The same-day and future-row poisoning tests perturb every not-yet-revealed response and future row and require identical frozen outputs.
