# #543 — M12 learned substitution shares: estimator (§3) and dev screen (§5)

Experimental development evidence only. Protocol: `docs/research/m12-minutes-protocol.md`
at `368e1d5` (file SHA-256 `62adab26…bd8`); contract #535
(`73d7c78f…b0d`). No enrollment, no live forecast, no injury/DNP inference
from historical nonappearances. Enrollment and the independent scorer are
#544; nothing here advances the arm beyond the §5 gate.

## §3 estimator (`src/bil/models/availability_role_minutes.py`)

Pure function of frozen `b`/`m`, origin roster and pinned direct history:
proportional `P` is byte-identical arithmetic to #170 (`a=b·m` applied once,
rescaled to 240, `Σa=0 → P=b`); candidate shares pool `W` with role/team
priors at `κ=10`, tiers A `≥25` / B `[15,25)` / C `(0,15)` minutes per team
game. Fallbacks fail closed to unchanged `P` in the order
`no_vacancy` → `no_eligible_receiver` → `thin_history` (incl. no source,
`N_x<20`, `Σ_R u_x=0`) → `infeasible_cap` (48 cap / 240 budget, would-be
logged) → `role_redistribution` (assertions pass). Cold `b=0` players stay
0; downgraded (`m<1`) players keep exactly `a_i`. Loader clock helpers
enforce `available_at ≤ origin` (prospective) or `observed_date < dev_date`
(proxy) at selection time.

Protocol §4 fixtures reproduce exactly (2 dp): FX1 finals
A41.19 … K10.00 with shares A.2703…K0; FX2 finals A45.06 … D11.00 (D keeps
`a_D`, vs `P_D` 13.54); FX3 thin/infeasible/cold/no-receiver fallbacks emit
`P` exactly. Proportional parity with frozen #170 `_adjust` is unit-tested.
FX3c connects its nine entries to the cold player (id 99, `b=0`), never to
K (`b=10`).

`build_prospective_history` is the minimal pure builder joining supplied
#484 game/stream/stint records at an origin (strict regular/team/Eastern
365-day window, latest complete/accepted revision with
`available_at ≤ origin`, official-revision join, supplied historical
`b_bar`); ambiguous evidence (duplicate games, tied revisions, missing
official game revision, duplicate `stint_seq`, team on both sides) is
rejected. End-to-end fixture tests prove later revisions, future/same-day
games and late captures cannot change the history or the forecast at origin.

**Absent live rolling ledger:** there is currently no live rolling #484
ledger for a prospective season, and the historical bulk captures carry
`available_at` after historical origins — so the prospective builder joins
no games on those captures (correctly `has_source=False` → thin fallback).
Nothing was collected or installed for this; prospective use awaits
independently ready rolling ledgers gated in #544 (§7).

## §5 dev screen (`src/bil/models/availability_role_dev_screen.py`)

Predeclared before outcomes were computed (no retuning; digests below were
verified against the pinned manifests/`BOX_PINS` *at load, before scoring*):

- Cohort: final two reviewed #484 ledger seasons 2024-25 (1,205 games) and
  2025-26 (1,221), regular `002`, complete/accepted streams, one eligible
  revision per game (asserted). History seasons 2022-23/2023-24 loaded so the
  365-day windows and the burn-in guard are real: earliest history game
  2022-10-18, burn-in start 2023-10-18, **0 transitions excluded by burn-in**
  (both dev seasons evaluated in full, chronologically).
- Proxy clocks only: history needs `game_date ∈ [d−365d, d)` and
  `observed_date < d`. The captures' `available_at` (2026 bulk) is *not*
  used; this screen makes no prospective as-of claim.
- Dev `b`/tiers from historical `player_game_logs.parquet` (`002` rows):
  last-10 earlier team games (prev-season last-10 only if none current),
  traded-away omitted by most-recent-positive-appearance team, zeros
  included, rescaled to 240; `b̄` = 365-day minutes / observed `002` team
  games in window.
- Whole-transition unit on `E` (off-court, positive dev `b`): `q,u,s`
  recomputed entirely on `E`; target `1/|In∩E|`; candidate-active requires
  **every** `x∈Out` to have positive `b`, `N_x≥20`, defined `s_x`.

### Denominators and result

| Funnel (pooled) | n | % of all |
| --- | ---: | ---: |
| All direct transitions | 122,701 | 100 |
| Candidate-active (scored) | 108,875 | 88.73 |
| zero_eligible_target | 2,582 | 2.10 |
| inactive: no positive baseline (any x) | 1,698 | 1.38 |
| inactive: thin support `N_x<20` | 9,546 | 7.78 |
| inactive: undefined share on E | 0 | 0 |
| Malformed (unequal Out/In) / burn-in excluded | 0 / 0 | — |

| Set | candidate MAE | proportional MAE | Δ |
| --- | ---: | ---: | ---: |
| Pooled (108,875) | 0.16341 | 0.16866 | **−0.00525** |
| 2024-25 (51,898) | 0.16197 | 0.16683 | −0.00487 |
| 2025-26 (56,977) | 0.16473 | 0.17033 | −0.00560 |

Vacancy/role slices (pooled Δ): `[0,15)` −0.00381 (n=22,945),
`[15,25)` −0.00532 (38,739), `[25,∞)` −0.00589 (47,191) — negative in every
bin. Time-remaining Δ: `[0,12)` −0.00206 (29,652), `[12,24)` −0.00806
(24,626), `[24,48]` −0.00571 (54,597). Per-season slice tables are in the
run summary (`availability_role_dev_screen` output JSON).

**Gate (§5): PASS** — Δ < 0 and active fraction 88.73% ≥ 50%. This advances
the estimator to #544's enrollment decision only; it is not confirmatory
evidence and the effect is small (≈3% of the proportional MAE, no interval
is predeclared for §5). Prospective use still needs rolling ledgers whose
`available_at ≤ origin` (none exist for 2026-27 at protocol time).

### Pins (verified pre-screen; full set recorded in the run summary)

- Stint ledgers (reviewed): 2024-25 `6e8cf858…6835`, 2025-26 `4e5401a0…b6d`
  (2022-23 `d6451d34…750`, 2023-24 `3b6539c4…cdb6`).
- Box player logs: 2023-24 `73ad4a13…851`, 2024-25 `e974d0e9…bb`, 2025-26
  `df9cd24a…801` (from `BOX_PINS`).
- Pilot `game`/`game_stream` per season: digests from each pilot manifest,
  verified at load (2024-25 `396dff1c…780`/`effa6c86…76`; 2025-26
  `99eb5f76…e7c`/`573bcfd5…926`; full values in the summary JSON).

### Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.availability_role_dev_screen \
  --data-root "$ROOT/data" --output /tmp/m12-543-screen/summary.json
```

Independent check (temp script, not committed): recount of all direct
transitions = 122,701 with 0 malformed; sliding `HistoryWindow`/`BoxWindow`
match brute-force `window_contributions`/`historical_bbar` at first/mid/last
dev dates for three teams; one game's brute-force snapshot reproduces its
transition MAEs.

## Lead-review fixes (follow-up commit on `ed58654`)

- **Support roundoff:** `N_x` is mathematically integral, but repeated
  `1/3`/`1/5` additions/removals could leave `19.999999999999996` for a true
  20. `snap_support` (tolerance `1e-9`, integer-only) is now applied in
  `build_direct_history`, `snapshot_history`, the screen driver, and at every
  `N_MIN` comparison in both `role_minutes` and `evaluate_transition`, with
  regression tests (builder accumulation at k=3/k=5, window expiry, threshold
  behaviour in both paths).
- **All-zero baseline:** rejected as unavailable (`ValueError`) in both
  `role_minutes` and `proportional_minutes`; no longer labelled `no_vacancy`.
- **Backward traversal:** `HistoryWindow`/`BoxWindow` snapshots now require
  non-decreasing days and raise explicitly instead of reusing future rows.
- **Stint continuity:** `direct_transitions` requires `stint_seq` to advance
  by exactly 1. Real-pin check first: reviewed ledgers for 2022-23..2025-26
  have **0** `stint_seq` gaps/duplicates and 0 same-period tiling gaps, so the
  guard invents nothing and excludes nothing on real data.

Constants, cohorts, bins and gate are unchanged (no tuning). The screen was
rerun once after the fixes: **output byte-identical** to the pre-fix run —
denominators (122,701 all / 108,875 active), pooled Δ −0.00525, per-season
and slice figures, and gate PASS all unchanged. The fixes therefore change
no real-data count; they close edge cases the previous run did not hit.

## Limitations

- §5 is a retrospective proxy (observed-date clock, prior-box roster
  proxy); §3's prospective `available_at` loader path is unit-tested on
  synthetic records, not exercised on live rolling ledgers.
- Denominator games are the complete/accepted regular ledger games
  (1,205/1,230 and 1,221/1,230); incomplete/quarantined games never enter.
- `b̄` denominators count `002` box team games in the window; the last-10
  baseline counts positive-minutes box games, matching the #170 convention.
- Gate uses the protocol's point-delta/active-fraction rule only — no §5
  interval, and no tuning was performed or is permitted on this cohort.
