# Possession sequence models vs short-history controls (#647) — repaired

**December 14, 2026 · Original design · retrospective development replay · no prospective or policy claim**

Module: `src/bil/models/m12_sequence.py` (`bil.models.m12_sequence`,
version `m12-sequence-issue-647-v1`), importing the #555 pilot/FT-evidence
loader, the #550 decayed-EBV aggregation and frozen ARC scales, and the
#637 week/Holm machinery. No #640/#643-owned file is modified. Tests:
`tests/test_m12_sequence.py` (32 synthetic, FS-free tests). This revision
repairs the Gemini adversarial review of PR #661 (blockers B1–B5,
non-blocking NB1–NB5; per-item summary in the handoff). Sealed repaired
evidence (exclusive-create, outside the repo):
`/private/tmp/bil647-repair/run1-evidence.json`, SHA-256
`b8ff2c0bb04e66946e5d99249680fb66ca8925a002f442f6a4e4e280698b2d17`;
module SHA-256 `50c475211be4f16917aeae0044f5aad1fb0973beda910de9ee140725cc548585`
(recorded in the evidence, matching the committed module), runtime
1169.9 s, peak RSS 5.56 GiB (2 threads; telemetry non-reproducible). The
superseded evidence is `/private/tmp/bil647/run1-evidence.json`
(SHA-256 `bd6b858a…1376e2`); exact moved numbers are diffed below.

## Question

Does logged action order carry information beyond the last event and
recent counts? Small causal models are tested before any transformer,
adapting hockey possession-aware recurrent history and soccer/VAEP
state-value differences to basketball possession boundaries.

## STEP 0 — baselines reproduced before building (fail-closed)

Prototype constants (train 2019–20 → validate 2020–21 for marginal/
last-event; ARC on dev folds under the **repaired B5 definition** —
sum over lineup, strictly-prior centering players, all-possessions
universe) are embedded in the module and reproduced inside tolerance
1e-6; the run now **raises** if any check exceeds tolerance (NB2):

| Quantity | Expected | Sealed | Δ |
| --- | ---: | ---: | ---: |
| Inner marginal log loss | 2.0891433985 | identical | 4.4e-16 |
| Inner last-event log loss | 0.9043364220 | identical | 0.0 |
| ARC BOS MSE 2021–22 (repaired def.) | 1.4155298845 | identical | 0.0 |
| ARC BOS MSE 2022–23 (repaired def.) | 1.4088391217 | identical | 0.0 |

## Repairs applied in this revision (B1–B5, NB1–NB5)

* **B3 BOS clock (leakage).** BOS context now comes strictly from the
  preceding event (`seq = start_seq − 1`) when in the same period,
  else the period-start clock (720000 ms regulation / 300000 ms OT) —
  never the possession's first event. Audit: 203,866 same-period /
  4,923 period-reset BOS clocks in 2021–22 (analogous other seasons).
  A synthetic test asserts BOS features are invariant to mutating the
  first event's timestamp.
* **B3 value universe.** State-value training and primary scoring use
  **all** possessions; the `value_filter` subset (excl.
  period_end/jump_ball/other + empty-core) is a labelled sensitivity
  scored on its own paired keys, never mixed. Next-event scoring never
  used `value_filter` (step counts unchanged: 594,586 / 596,684).
* **B4 horizon sign.** Extended target is now `remaining + adj`
  (opponent-next: `remaining − opp_pts`; same-team-next:
  `remaining + own_pts`), via a module-level `_ext_matrix` with tests
  for both signs.
* **B5 ARC.** Lineup terms are **sums** over 5 players (upstream ARC
  semantics, not means); centering players are strictly-prior active
  only (zero fallback for unseen); ARC and V(BOS) are scored on
  identical paired keys (primary all-possessions; filtered subset
  paired separately). Action-EV parquet SHA-256s are pinned in the
  evidence (15 tables, 2005–2022 present).
* **B1/B2 transfer.** Evaluation windows are the fold seasons
  themselves: fold 2021 → [2021-10-01, 2022-09-30], fold 2022 →
  [2022-10-01, 2023-09-30] (4,854 dev team-games: 2,438 + 2,416).
  Summaries are exported for 2020–21 (2,144 rows, 2019–20-trained
  models), 2021–22 (2,438) and 2022–23 (2,416) — strictly-before-season
  fits stamped per row. Summary features are sequence/action-bearing
  (exact definitions in `team_game_summaries`): within-possession
  (t>0) mean Δp_tov (short-history − count+last), mean log-return vs
  control on realized next tokens, and per-possession summed core
  immediate rewards `pts + V(next) − V(current)` from v_short_hist and
  v_recurrent. BOS clock features (`mean_p_tov_bos_short`,
  `mean_v0_short_bos`) are exported labelled as BOS-only and are not
  transfer features. Exported-feature SDs: Δp 0.000587, log-ret
  0.013364, core rewards ~0.125 (vs BOS p_tov SD 0.001353).
* **NB1** game clusters assigned once globally per fold (2,427 pooled).
  **NB3** single governing stop criterion (below). **NB4**
  capacity-matched `count_last_lgbm` control added (same learner +
  features as short-history minus positions 1–3); last one-hot
  deduplicated from short-history (last-4 position 0 is the last token).
  **NB5** row-set manifest and `score_allocation.parquet` pin-verified
  before reads; FT-evidence wording corrected (class/ordinal
  regex-parsed contemporaneously from raw archives by the #555
  extractor; no other description text used); repo guard walks cwd
  parents for `pyproject.toml`.

## Results — next-event log loss (primary; pooled Holm family of 5)

| Arm | 2021–22 | 2022–23 | Pooled | ECE 21/22 |
| --- | ---: | ---: | ---: | --- |
| marginal | 2.094767 | 2.108768 | 2.101780 | .0010/.0001 |
| last_event (table) | 0.909827 | 0.917160 | 0.913500 | .0027/.0075 |
| count_only | 0.894373 | 0.900444 | 0.897414 | .0027/.0083 |
| count_last (logistic) | 0.879798 | 0.886032 | 0.882921 | .0028/.0079 |
| count_last_lgbm (matched) | 0.863712 | 0.868999 | 0.866361 | .0019/.0057 |
| recurrent_linear | 0.879458 | 0.885983 | 0.882726 | .0027/.0086 |
| short_history (LightGBM) | **0.863435** | **0.868731** | **0.866087** | .0020/.0057 |

Pooled contrasts (week 95% CI, Holm p): short-history − count_last
−0.016833 [−0.017252, −0.016410]; **short-history − count_last_lgbm
−0.000273 [−0.000329, −0.000217]** — at fixed learner class, order
beyond last+counts is immaterial (below the 0.005 gate margin), so the
earlier −0.0185 headline was mostly learner class, and **counts explain
the improvement under the governing criterion** (below). Recurrent −
count_last −0.000194. Preserve-last shuffles: count_last and
count_last_lgbm exactly invariant (Δ 0.0); short-history +0.008750
pooled (it does use earlier positions); recurrent +0.000563.

## Remaining-point error, value, ARC (paired), horizon

Primary all-possessions state-value MSE (BOS MSE in brackets):

| Arm | 2021–22 MSE (BOS) | 2022–23 MSE (BOS) |
| --- | ---: | --- |
| v_last | 0.699002 (1.416621) | 0.695553 (1.409196) |
| v_count | 0.707624 (1.416605) | 0.704246 (1.409150) |
| v_count_last | 0.697844 (1.416573) | 0.693998 (1.409110) |
| v_recurrent | 0.697230 (1.416573) | 0.693383 (1.409111) |
| v_short_hist | **0.694340** (1.412667) | **0.689943** (1.404488) |

Filtered-universe sensitivity (separate keys): v_short_hist MSE
0.697545/0.693106 — its BOS advantage disappears there (1.421503 /
1.413238, worst at BOS), confirming the earlier filtered-universe
numbers were terminal-conditioning artefacts. Telescoping/ownership
exact (0.0, 5,000 possessions/fold). Horizon (sign-fixed): recurrent
2.617486 vs count+last 2.617792 (2021–22); 2.611871 vs 2.612292
(2022–23) — tie.

ARC paired (all-possessions): ARC MSE 1.415530 / 1.408839 vs V(BOS)
deltas (ARC − V): 2021–22 −0.00104 to −0.00109 vs count/count_last/
last/recurrent BOS, but **+0.00286 vs v_short_hist BOS**; 2022–23
−0.00027…−0.00036 vs the ridge/table arms, +0.00435 vs v_short_hist.
Filtered-pairing ARC MSE: 1.418171 / 1.411278. ARC remains a
retain-none diagnostic comparator per #643; no placement claim.

## Legal rollouts

Observed legal rate 99.976% / 99.969%. Sampled rollouts: last-event
0.9935/0.9940; count_last 0.998/0.998; count_last_lgbm 1.0000/0.9995;
recurrent 0.9985/0.9990; short_history 0.9990/0.9995. No persistent
illegal transitions.

## Pregame transfer (repaired; passes point-wise, CI touches zero)

4,854 evaluated team-games (2021–22: 2,438, ΔMAE **−0.000219**;
2022–23: 2,416, Δ **−0.000102**; pooled Δ **−0.000161**
[week 95% CI −0.000355, +0.000030], p = 0.097). `held_out_transfer_fails`
is now false on the point criterion — but the governing stop criterion
below still blocks advancement. The full #556 margin channel remains
skipped (bounded compute, labelled diagnostic).

## Stop-rule verdict (NB3 — single governing criterion)

**Governing criterion:** `counts_explain_improvement` is governed by
materiality — short_history must beat *both* count controls (logistic
count+last and capacity-matched count_last_lgbm) by ≥0.005 pooled log
loss. It beats count_last_lgbm by only 0.000273, so
`counts_explain_improvement = true` (Holm significance alone does not
govern). `advance_sequence_model = false` and
`advance_transformer = false` (also torch absent; transformer gate
passes on inner data under both the original and revised checks, but
advance additionally requires materiality + no transfer failure).
**Verdict: do not advance.** Post-repair, logged order beyond
last+counts carries no material next-event or value information at
fixed learner class; the repaired transfer diagnostic improves
turnover-rate MAE point-wise in both folds (CI touches zero) but cannot
rescue a counts-explained order signal. No policy/off-ball/tracking
claims.

## Exact diffs vs superseded evidence `bd6b858a…`

* Short-history pooled log loss 0.864439 → **0.866087** (+0.00165;
  BOS-clock leakage removal + last-one-hot dedupe). Its advantage over
  count+last shrinks −0.018469 → −0.016833; over the new
  capacity-matched control it is −0.000273.
* Count-only 0.897511 → 0.897414; count+last 0.882908 → 0.882921;
  recurrent 0.882702 → 0.882726; tables unchanged (exact).
* State-value primary universe changes (all possessions): e.g.
  v_short_hist 2021 MSE 0.696109 (old filtered) → 0.694340 (all);
  BOS 1.418132 → 1.412667. Filtered sensitivity reported separately.
* ARC MSE 1.416175 → **1.415530** (2021), 1.408849 → **1.408839**
  (2022); paired comparisons replace the unpaired claim.
* Horizon MSEs move with the sign fix (e.g. count+last ext 2021:
  2.567356 → 2.617792); recurrent−count_last ext remains ≈0.
* Transfer: n 4,582 → **4,854**, ΔMAE +0.000186 → **−0.000161**
  (window + sequence-bearing summaries; verdict flips to pass
  point-wise, CI [−0.000355, +0.000030]).
* Game clusters 2,444 → 2,427. Runtime 677.0 s → 1169.9 s (added
  capacity-matched arm, inner value fits, 2020 summaries, filtered
  sensitivity, paired ARC).

## Post-selection stress (exposed; separate)

2023–24 Gold, 2022-frozen models: short-history 0.863523,
count_last_lgbm 0.863678, count_last 0.881630, recurrent 0.881550,
count-only 0.895502, last-event 0.911368, marginal 2.092735 — the
capacity-matched tie persists. No inference attaches.

## Limitations

* Tokens are coarse; `REB_O_TEAM` conflates dead-ball placeholders with
  team offensive rebounds (where last-event rollouts fail).
* ML arms train on stride-2 steps; scoring covers every step.
* Rollout clock context is frozen at the (now causal) BOS clock.
* Transfer is a single-channel pilot-turnover diagnostic, not the full
  #640 benchmark or #556 margin channel; its CI touches zero.
* Gold/Silver exposed; retrospective date proxies only.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_sequence \
  --data-root "$ROOT/data" \
  --output /private/tmp/bil647-repair/run1-evidence.json \
  --bootstrap-draws 10000 --stress-season 2023
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_sequence.py -q
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_sequence.py tests/test_m12_sequence.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/models/m12_sequence.py
```

Bounded compute: 1169.9 s wall, 5.56 GiB peak RSS, 2 threads at sealed
settings. Evidence pins pilot/row-set/score-allocation/action-EV SHAs,
vocabulary SHA, library availability (torch absent), module SHA,
STEP-0 reproduction (fail-closed), gate, per-fold/pooled results,
placebos, rollouts, paired ARC, horizon, exported summaries, stress.
