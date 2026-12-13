# #545 — Calibration of play/start probabilities and minutes conditional on playing

**Original engineering · [#545](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/545) (M12.2.4) · contract [m12-contract.md](m12-contract.md) availability row · controls [#170 availability-minutes protocol](availability-minutes-protocol.md), [#309 darko follow-up](darko-followup-results.md), [#539 pregame snapshot](m12-pregame-input-snapshot-539.md), [#538 postgame verification](issue-538-postgame-verification.md)**

Retrospective **development calibration only**. This work enrols no games,
selects no dates, and tunes nothing on any future window. It does not modify
any #170/#543/#544 file (`availability_minutes.py`,
`availability_role_minutes.py`, `m12_minutes_loss.py`) and lives in a distinct
namespace (`availability-calibration-issue-545-v1`).

**#544 non-contamination statement.** The blocked prospective #544 trial is
untouched by construction: no #544 file was read as a tuning input or edited,
no prospective window was selected or extended, no freeze/origin was moved,
and every train window below ends before the first scored date of its slice.
The Dec-11 labels were rebuilt into `/tmp` per #538 (below) and used only as
postgame labels after their origins; 2026 history features come only from
games dated before the target game (2025-26 pool, §Limitations), never from
the Dec-11 receipt.

## Verdict summary

| Slice | Verdict (falsification rule) | Headline evidence |
| --- | --- | --- |
| Historical 2024–25 (train 2023–24) | **History probabilities retained as primary** on the historical-proxy basis | Play Brier 0.1712 vs 0.2227 train base; conditional MAE 5.50; 90% coverage 0.896. Reproduces #309 (0.1711, MAE ≈5.5). |
| 2026 Nov 27–30 scenario (retrospective only) | **Retain simple probabilities + wider uncertainty** | History play Brier 0.3795 worse than base 0.1711; 90% coverage 0.782; team-sum MAE vs 240 = 91.0 minutes. |
| 2026 Dec 1 strict | **Retain simple probabilities + wider uncertainty** | Effective n = 161 scored play rows / 5 both-usable games, below the 200 gate; history Brier 0.3445 vs base 0.1747. |
| Absence-shrinkage variant (separate) | **Not retained as primary** | Historical conditional MAE worsens 5.50 → 5.75 (team-sum improves 26.0 → 21.3); mixed on 2026 slices. |
| Moved-interval variant (separate) | **Retain moved-specific intervals where moved slice n ≥ 30 (stable rows pooled)** | Coverage improves only marginally (historical 90%: 0.896 → 0.897; Nov scenario 0.782 → 0.796, still fails). |
| #170 weight diagnostic (labelled only) | **Diagnostic only, never a probability** | On 2026 slices most weights are 0/1: play Brier ≈ base but clipped log loss 0.82–0.87 with 522/527 and 159/161 rows floored at ε=0.01. |
| Later confirmed starters (T−30) | **Zero-row arm** | No pregame-lineup captures exist locally; #539 snapshots carry no starter fields (asserted in code). |

Frozen gates: reliability bins suppressed below n=30; effective-n gate 200
scored play rows; 90%-interval acceptance [0.85, 0.95]; log-loss clip
ε=0.01 with the floored count reported.

## What shipped

`src/bil/models/availability_calibration.py` (plus `tests/test_availability_calibration_545.py`,
24 synthetic tests):

- **Panel builders.** Historical recent-team candidates generalizing
  `pregame_roles` (last-10 team games, previous-season fill, regular season
  only here); and #539 `GameInputSnapshot` members left-joined to #538
  labels on (game, team, player). The snapshot builder asserts no
  starter/outcome fields exist and refuses tier mixing; scoring refuses
  mixed slice/basis rows and any train row dated on/after the test slice.
- **Labels.** `played=1`; explicit `dnp_cd`/`inactive_injured`=0;
  historical-proxy nonappearance=0 under its own label status (never an
  eligible-roster DNP); `unknown`/`not_on_roster`/missing box line are
  excluded from every denominator and counted. The Dec-11 ledger contains
  22 reconciled `played` rows at 0.0 recorded minutes (3 fall in the Nov
  scenario slice, 0 in Dec 1); they stay `played=1` with minutes 0.0.
- **Frozen estimators.** History: `P(play)=(apps+1)/(G+2)`,
  `P(start|play)=(starts+1)/(pos_apps+3)` over covered appearances only,
  conditional minutes `(Σ active + 32)/(apps+2)` on regulation-normalized
  minutes (`min·48/(48+5·OT)`; raw is a sensitivity), `P(start)=P(play)·P(start|play)`
  (invariant `0 ≤ P(start) ≤ P(play) ≤ 1` asserted), unconditional
  `E[min]=P(play)·cond`. Deviations from `verified_box_forecast` are
  deliberate: its start prior aggregates all 2023+2024 appearances, which
  would leak into a 2024–25 test; here features are strictly-earlier only.
  Train base rates, the #170 weight diagnostic (ε=0.01 clip, floored count
  reported), the absence-bucket shrinkage variant (k = never 8, 0–2d 0,
  3–7d 2, 8–21d 4, 22–45d 6, 46+d 8, toward the train league active mean),
  and the moved-specific residual interval variant (moved rows use
  moved-only train quantiles when ≥30 moved residuals exist, else pooled;
  stable rows always use pooled train quantiles) are implemented as
  **separate** arms.
- **Scoring.** Brier, clipped log loss, 10-bin reliability (bins <30
  suppressed), conditional MAE (normalized primary, raw sensitivity),
  80/90% interval coverage from train residuals, cold/moved/absence/status
  slices, and team-sum reconciliation vs 240 (reported only — probabilities
  are never renormalized to force 240; #170-candidate team sums are `None`
  here because no candidate-minutes field is carried on either real panel).
- **CLI** (`-m bil.models.availability_calibration`) refuses overwrites and
  writes evidence only to a new directory under a temp root (`/tmp` in the
  reproduction below). Importing the module performs no filesystem access
  and loads no heavy dependencies (all data loading is lazy).

## Panel funnels (per basis)

Historical proxy (positive-only box; a candidate absent from the box is a
proxy nonappearance, not a verified DNP):

| Season train/test base | Eligible candidates | Played | Proxy nonappearance | Positive-only rows lost | Outside-pool positive apps |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2023–24 (train) | 38,314 | 25,770 | 12,544 (32.7%) | 12,544 | 629 |
| 2024–25 (test) | 38,595 | 25,679 | 12,916 (33.5%) | 12,916 | 624 |

2026 snapshot panels (eligible = members of usable teams; unknown/missing
are counted, never scored as 0):

| Slice | Games | Usable team-games | Eligible rows | Played | DNP-CD | Inactive-inj. | Unknown label | Missing box line | Scored play rows | Positive-only lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Nov 27–30 scenario (never strict) | 33 expected | 41/66 | 723 | 431 | 93 | 3 | 6 | 190 | 527 | 292 (40.4%) |
| Dec 1 strict | 8 expected | 13/16 (5 both-usable) | 226 | 130 | 30 | 1 | 2 | 63 | 161 | 96 (42.5%) |

These reproduce the #539 funnels (Nov strict 0/26, scenario 15/26
both-usable games and 41 eligible team-games; Dec 1 strict 5/8 both-usable,
13/16 teams; exclusions are the same alias-gated / schedule-unavailable /
unusable-submission reasons). Strict and scenario are scored separately and
never pooled. Among scored rows the known non-play share is 96/527 (Nov)
and 31/161 (Dec 1).

## Metrics

### Historical: train 2023–24 → score 2024–25

Train base rates: P(play)=0.6726, P(start|play)=0.4742, league active mean
22.63 normalized minutes. n_test=38,595 play-scored; start-scored 38,087.

| Arm | Play Brier | Play log loss | Start Brier | Start log loss | Cond. MAE norm (raw), n=25,679 | 80% / 90% coverage | Team MAE vs 240 |
| --- | ---: | ---: | ---: | ---: | --- | --- | --- |
| train_base_rate | 0.2227 | 0.6375 | 0.2154 | 0.6223 | 8.9408 (9.0131) | 0.813 / 0.908 | 19.11 |
| history | **0.1712** | **0.5139** | **0.1066** | **0.3491** | **5.4995 (5.5854)** | 0.799 / 0.896 | 26.02 |
| history_absence_shrunk | 0.1712 | 0.5139 | 0.1066 | 0.3491 | 5.7489 (5.8344) | 0.801 / 0.900 | 21.33 |
| history_moved_interval | 0.1712 | 0.5139 | 0.1066 | 0.3491 | 5.4995 (5.5854) | 0.802 / 0.897 | 26.02 |
| weight170_diagnostic | n=0 (no status weights in this pool) | — | n=0 | — | n=0 | unavailable | — |

This reproduces the #309 historical headline (play Brier 0.1711 vs 0.2217
base; positive-only loss 33.1%; conditional MAE ≈5.5) on the 2024–25 test
season; tiny differences come from the regular-season-only previous-season
fill and normalized-primary minutes. Reliability for history is close in
bins 5–9 (e.g. bin 9: mean p 0.917, observed 0.930, n=10,956) with bin 1
understated (0.167 vs 0.257). Moved players (n=1,586) are the weak slice:
play Brier 0.2922 (worse than base 0.2844 there) and conditional MAE 6.47.

### 2026 arms (train = pooled 2023–24 + 2024–25 Gold; features from the 2025–26 pool)

Train base rates: P(play)=0.6690, P(start|play)=0.4746, league active mean
22.65. History features for 2026 rows use strictly-earlier dated games only:
the current-season pool is empty before Nov 27 in the verified historical
logs, so the last-10 fill is the tail of 2025–26 (see Limitations) — the
same prior-season construction as the #309 Nov replay (Brier 0.357 there).

Nov 27–30 retrospective scenario (527 play-scored, 431 played):

| Arm | Play Brier | Play log loss (floored) | Start Brier | Cond. MAE, n=431 | 80% / 90% coverage | Team MAE vs 240 |
| --- | ---: | --- | ---: | --- | --- | --- |
| train_base_rate | **0.1711** | **0.5302 (0)** | 0.2428 | 7.9342 | 0.891 / 0.970 | 27.25 |
| history | 0.3795 | 1.1376 (0) | 0.2541 | 7.3407 | 0.666 / 0.782 | 90.97 |
| history_absence_shrunk | 0.3795 | 1.1376 | 0.2541 | **7.1602** | 0.650 / 0.819 | 85.44 |
| history_moved_interval | 0.3795 | 1.1376 | 0.2541 | 7.3407 | 0.682 / 0.796 | 90.97 |
| weight170_diagnostic | 0.1769 | 0.8187 (522/527) | **0.1951** | 7.3407 | unavailable | 28.76 |

Dec 1 strict (161 play-scored, 130 played; 5 both-usable games):

| Arm | Play Brier | Play log loss (floored) | Start Brier | Cond. MAE, n=130 | 80% / 90% coverage | Team MAE vs 240 |
| --- | ---: | --- | ---: | --- | --- | --- |
| train_base_rate | **0.1747** | **0.5375 (0)** | 0.2482 | 8.3561 | 0.892 / 0.962 | 23.47 |
| history | 0.3445 | 1.0291 (0) | 0.2357 | 6.9115 | 0.715 / 0.785 | 89.36 |
| history_absence_shrunk | 0.3445 | 1.0291 | 0.2357 | 7.2612 | 0.723 / 0.869 | 82.33 |
| history_moved_interval | 0.3445 | 1.0291 | 0.2357 | 6.9115 | 0.715 / 0.823 | 89.36 |
| weight170_diagnostic | 0.1880 | 0.8715 (159/161) | **0.1831** | 6.9115 | unavailable | 26.36 |

Why history fails here, in one/bin: with the stale prior-season pool, 228 of
527 scored Nov rows (103 of 226 Dec rows) are `cold` (apps=0 → p=0.083) yet
played at 0.776 (Dec: 0.726) — those players' Oct/Nov 2026 appearances are
not in the verified pool available at the origin, so the history arm calls
regulars near-impossible. The weight arm degenerates the other way: 519 of
527 scored Nov rows carry weight 1.0 (mostly `unlisted`) and played at
0.823, so Brier looks base-like while clipped log loss is punished by the
522 floored extremes. Conditional minutes (history/weight components) still
beat the league-mean base on played rows (7.34/6.91 vs 7.93/8.36), but that
does not rescue the play probabilities; per the falsification rule the
simple base probabilities plus wider uncertainty are retained for 2026.

## Later-starter arm

Explicit zero rows: `later_starter_t30_arm` returns rows=0 with reason *no
pregame-lineups captures exist locally; postgame `started` is a label only,
never a T−30 feature*. Starter receipts after the origin are counted as
excluded (synthetic-tested); any starter arm needs its own registered later
origin (#489). The snapshot builder asserts the #539 objects carry no
starter-named fields.

## Reproduction (aggregates + digests only; evidence stays in /tmp)

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# 1) Dec-11 crosswalk + labels into /tmp (never reuse the v1 crosswalk on
#    Dec-11 bytes; stale-crosswalk rejection is enforced by #538)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.espn_box_crosswalk \
  "$ROOT/data/raw/local-captures" /tmp/bil-545-xwalk-20261211 \
  --manifest "$ROOT/data/raw/local-captures/captures/postgame_github/20261211T083005Z/manifest.json"
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.postgame_verification \
  "$ROOT/data/raw/local-captures" \
  "$ROOT/data/raw/local-captures/captures/postgame_github/20261211T083005Z/manifest.json" \
  /tmp/bil-545-xwalk-20261211 /tmp/bil-545-labels-20261211 \
  --prior-crosswalk "$ROOT/data/processed/2026-27/issue-303-espn-box-crosswalk-v1" \
  --prior-receipt "$ROOT/data/raw/local-captures/captures/postgame_github/20261202T083005Z/manifest.json" \
  --require-archived-prior
# 2) Calibration evidence (new /tmp directory; refuses overwrite)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.models.availability_calibration \
  --data-root "$ROOT/data" --labels-dir /tmp/bil-545-labels-20261211 \
  --expect-content-sha256 e0fb1b14ab8db0192078dbcdb5a6a9c9ddd4f745252d3201e7071e79d5e5847e \
  --availability-root "$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55" \
  --output-dir /tmp/bil-545-evidence-v2
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_availability_calibration_545.py -q
```

Pinned digests from this run (private artifacts; hashes only published):

- Dec-11 capture manifest `f573f230…53dc`; crosswalk manifest
  `1771c8666df0bd838e95c648e4384b5f2e974596b1cb1a5b1db99344d633ca87`;
  outputs game `69692a4b…5bfb6ae`, player `caf050d7…42861701e`,
  player_game_logs `98913a18…1602161b44`, team_game_logs `00bed898…8673b8caa`
  (all four identical to the #538 archived rebuild targets).
- Labels `content_sha256=e0fb1b14ab8db0192078dbcdb5a6a9c9ddd4f745252d3201e7071e79d5e5847e`
  (identical to #538's Dec-11 content hash — from-scratch replay verified);
  labels object `47d966d8…fb6557`; labels manifest file `4574c990…2cf372`.
  Status counts: played 7,557 / dnp_cd 1,325 / inactive_injured 67 /
  unknown 51 over 342 matched games. The calibration CLI enforces this pin
  when `--expect-content-sha256` is passed (#595, opt-in): it recomputes the
  #538 content hash over the labels payload and fails closed before
  building any panel on mismatch; without the flag the digests are
  recorded only.
- Evidence v2: `summary.json` SHA-256
  `6fd14d5b7654a61d0da01e1158596c6a9ba212813b27b248fde7697994ab3fca`;
  `panel.csv` (39,544 rows) `2d275a56…519861a` (unchanged from v1; only the
  verdict field changed between runs). History parquet digests, starter
  coverage (2022–23 2,416/2,460; 2023–24 2,436; 2024–25 2,410; 2025–26
  896/2,460 team-games with opening lineups), and snapshot provenance are
  recorded inside the evidence summary.
- Runtime ≈17 s for the full real run.

## Gate predeclaration note

Process note from the #545 review, recorded in #595: the acceptance gates
used above — effective-n 200 scored play rows, 90%-interval acceptance
[0.85, 0.95], reliability-bin suppression below n=30, and log-loss clip
ε=0.01 — were set in the implementing brief for this study and committed
together with these results; they were not recorded on main before the
real-data run. The verdicts are threshold-insensitive, so no number above
changes: Dec 1 effective n=161 is below the 200 gate, but Dec 1 fails the
Brier gate regardless of n (history 0.3445 vs base 0.1747); on the Nov
scenario slice the history play Brier (0.3795) is 2.2× the train base
rate (0.1711), far from any plausible flip point. Future calibration
studies should commit their gates on main before running evidence.

## Limitations and deviations

- **2026 history pool lag (the main limitation, and the 2026 failure cause).**
  No at-origin-verified 2026–27 box pool exists locally, so 2026 features use
  the 2025–26 tail (games dated before each target, the #309 prior-season
  construction). Using Dec-11-receipt 2026 boxes as features would violate
  `available_at ≤ T−30`. A future at-origin box pool is the fix, not a
  different estimator.
- **Historical basis is a proxy.** Candidate nonappearance (33%) mixes
  healthy DNPs, inactives and unlisted reserves that a positive-only box
  cannot separate; only the 2026 snapshot slices have explicit
  `dnp_cd`/`inactive_injured` labels, and only for box-listed players
  (missing-box-line rows are 26–28% of eligible 2026 rows).
- **Played-at-0.0 recordings** (22 Dec-11 rows) are scored as played with
  0 minutes; excluding them would change Nov conditional MAE negligibly
  (3 rows) but the frozen mapping is followed literally.
- **Module size.** The brief targeted ~500–650 LOC; the delivered module is
  ~1,480 lines after `ruff format`, because the lazy real-data loaders
  (historical parquet/starters, Dec-11 labels, #539 replay adaptation, CSV
  evidence) live in the module alongside the pure core. The pure core still
  imports with zero filesystem access (clean-archive and installed-layout
  imports verified; no `duckdb` needed at import).
- **No #170-candidate team-sum column.** Neither real panel carries a
  per-row #170 candidate-minutes field, so `mae_vs_candidate170_sum` reports
  `None` with n=0 rather than inventing a candidate; the vs-240
  reconciliation is reported for every arm.

## Validation

- `tests/test_availability_calibration_545.py`: 24 synthetic tests (17
  original plus 7 #595 labels-pin tests: correct pin passes, wrong /
  tampered-payload / tampered-manifest / malformed pins fail closed before
  any panel or output, absent pin preserves the default provenance, hash
  determinism) — unknown
  never scored as 0; P(start) product invariant/bounds; later-box mutation
  leaves earlier features identical (leakage); post-origin starter receipt
  excluded from the T−30 arm; strict/scenario pooling refused by builder
  (including any-single-strict-usable-team) and scorer; OT normalization;
  cold/moved/absence slices; empty-bin suppression; team-sum reconciliation
  without renormalization; empty-train fail-closed.
- Clean-archive (`git archive` + new files, no `data/`) import + tests pass;
  installed-layout wheel (uv-built, `PYTHONPATH` to the install target, no
  `src/`) import passes.
- Full suite in the worktree: **2222 passed, 4 skipped** (baseline main
  2205/4 + 17 new; the 17th is the PR #593 mixed-team scenario-guard test).
  `ruff check`, `ruff format --check`, and `mypy` (strict) pass on the new
  module. The PR #593 repair rerun reproduced byte-identical evidence
  digests (`summary.json` `6fd14d5b…`, `panel.csv` `2d275a56…`).
