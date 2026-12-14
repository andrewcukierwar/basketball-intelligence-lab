# Possession sequence models vs short-history controls (#647)

**December 14, 2026 · Original design · retrospective development replay · no prospective or policy claim**

Module: `src/bil/models/m12_sequence.py` (`bil.models.m12_sequence`,
version `m12-sequence-issue-647-v1`), importing the #555 pilot/FT-evidence
loader, the #550 decayed-EBV aggregation and frozen ARC scales, and the
#637 week/Holm machinery. No #640/#643-owned file is modified. Tests:
`tests/test_m12_sequence.py` (21 synthetic, FS-free tests). Sealed evidence
(exclusive-create, outside the repo): `/private/tmp/bil647/run1-evidence.json`,
SHA-256 `bd6b858a630036b65288246f7f635da44c9c038834ba88c299c8b2c3321376e2`;
module SHA-256 `90969d32f113a9ddb28a1e9702e5809c86c2a586d34a49ce0c98377175b201fc`
(recorded in the evidence and matching the committed module), runtime
677.0 s, peak RSS 5.88 GiB (2 threads; telemetry non-reproducible).

## Question

Does logged action order carry information beyond the last event and
recent counts? Small causal models are tested before any transformer,
adapting hockey possession-aware recurrent history and soccer/VAEP
state-value differences to basketball possession boundaries.

## STEP 0 — baselines reproduced before building (mandatory)

A prototype was run before the module was written: train 2019–20 →
validate 2020–21 (527,126 steps) for the marginal and last-event
transition baselines, and the frozen ARC season-opening lineup predictor
(imported #550 decayed EBV, scales `s_O = 1.4627`, `s_D = 2.3294`) on the
2021 and 2022 dev folds. The final module reproduces all four values
inside the declared tolerance (abs 1e-6; evidence `step0_reproduction`):

| Quantity | Prototype | Sealed module | Δ |
| --- | ---: | ---: | ---: |
| Inner marginal log loss | 2.0891433985 | identical | 4.4e-16 |
| Inner last-event log loss | 0.9043364220 | identical | 0.0 |
| ARC BOS MSE 2021–22 | 1.4161746732 | identical | 0.0 |
| ARC BOS MSE 2022–23 | 1.4088489875 | identical | 0.0 |

A 200-draw smoke run (unreconciled pilot, not evidence) preceded the
sealed run and was used only to fix a decay-feature bug, add the
preserve-last shuffle placebo, and record the revised gate diagnostic
below; every number in this doc is from the sealed 10,000-draw run.

## Design (frozen in the module docstring)

**Universe/vocabulary.** Regular-season model-row possessions joined to
pilot core events (`shot`, `free_throw`, `rebound`, `turnover`, `foul`) on
`start_seq <= seq < end_seq`. Frozen 24-token vocabulary (BOS + 23
targets incl. EOS; vocab SHA-256 in the evidence) from contemporaneous
fields only: kind, team relative to possession offense, points on the
event, slot-1/slot-2 actor presence, plus the #555 structured FT
class/ordinal evidence. Terminal results, final totals and description
text are never selected by the loader. Audit (all five loaded seasons):
0 substitutions inside possession intervals (non-core events inside
intervals are jumps/timeouts/replays/period markers only, counted per
season in the evidence); `revises_seq` corrections 0; duplicate
game/seq groups 0; clock inversions within a period 0 (ties are
dead-ball clusters, 147k–174k per season, ordered by seq); credited
points reconcile to `model_points` on every possession (0 mismatches).
Repeated FTs keep #555 semantics: non-final attempts are distinct
tokens, the dead-ball placeholder rebound between attempts is
`REB_O_TEAM`, technical/flagrant FTs are retained-possession tokens.

**Clocks/splits.** Whole games blocked; no cross-game attention or
features anywhere. Dev folds 2021–22/2022–23 earlier-only; every fit is
fail-closed strictly before its fold origin and before 2023-07-01
(#637 `DEV_CUTOFF`, imported and asserted). Inner gate uses earlier data
only (2019–20 train → 2020–21 validate). 2023–24 Gold is exposed
post-selection stress only (no inference attached).

**Arms.** Next-event: marginal; last-event transition table (pseudo-count
10 × marginal); count-only logistic (prefix counts + clock context,
order-invariant); count+last logistic (strongest simple control);
short-history LightGBM (counts + last-4 one-hots + context); small
recurrent model (multinomial logistic on multi-decay recurrent-state
features, decays 0/0.5/0.85/0.97, + counts + context — a linear RNN in
numpy/sklearn; torch is absent, nothing was installed). ML arms train on
every second step (stride 2, stated) and score on every test step
(594,586 and 596,684 steps). State value V(prefix) → realized remaining
credited points (terminal 0): last-token table, count ridge,
count+last ridge, recurrent ridge, short-history LightGBM. Placebos:
full same-prefix shuffles and preserve-last shuffles (earlier positions
shuffled, last token fixed; count+last is exactly invariant to the
latter). Primary family (pooled Holm, 4 contrasts vs prespecified
controls): recurrent vs count+last, short-history vs count+last,
count+last vs count-only, count-only vs last-event. Week-cluster
(Mon–Sun ET) paired bootstrap, 10,000 draws, seed 535, plus whole-game
sensitivity.

**Transformer gate (in code).** Predeclared on earlier data: recurrent
log loss at least 0.005 below both count-only and last-event on the
2020–21 inner validation. It passes (recurrent 0.8750 vs count-only
0.8907 and last-event 0.9043), and the recorded outcome is
`skipped_torch_absent_after_gate_pass`: torch is absent from the
inspected environment, no download/install is authorized, and a
hand-rolled numpy transformer is recorded infeasible within bounded
compute. A post-pilot diagnostic recorded in the evidence adds the
beyond-last-and-counts comparison (short-history vs count+last inner
Δ −0.0148, passes the same margin; recurrent vs count+last inner
Δ −0.0004, fails it). The outcome is unchanged under either definition.

## Results — next-event log loss (primary; pooled Holm family)

| Arm | 2021–22 | 2022–23 | Pooled | ECE 21/22 |
| --- | ---: | ---: | ---: | --- |
| marginal | 2.094767 | 2.108768 | 2.101780 | 0.0010 / 0.0001 |
| last_event (table) | 0.909827 | 0.917160 | 0.913500 | 0.0027 / 0.0075 |
| count_only | 0.894594 | 0.900417 | 0.897511 | 0.0026 / 0.0084 |
| count_last (control) | 0.879774 | 0.886031 | 0.882908 | 0.0028 / 0.0080 |
| recurrent_linear | 0.879476 | 0.885916 | 0.882702 | 0.0028 / 0.0080 |
| short_history (LightGBM) | 0.861801 | 0.867068 | **0.864439** | 0.0021 / 0.0058 |

Pooled contrasts (candidate − control, week 95% CI, Holm p): recurrent −
count_last **−0.000206** [−0.000253, −0.000161], Holm 0.0 (real but below
the 0.005 gate margin — counts+last explain the linear recurrent gain);
short-history − count_last **−0.018469** [−0.018903, −0.018039], Holm 0.0;
count_last − count_only −0.014603; count_only − last_event −0.015989.
Whole-game intervals agree. Max per-class calibration gaps are ≤0.0054
in every cell.

Order placebos (pooled Δ shuffled − true): full shuffle destroys every
order arm (+0.886 count+last, +0.515 recurrent, +0.776 short-history).
Preserve-last shuffle isolates order beyond last+counts: count+last is
exactly invariant (Δ 0.0, as constructed), recurrent degrades only
+0.0005 (to 0.883242, i.e. no beyond-last signal), short-history degrades
**+0.0087** (to 0.873162) — roughly half its advantage over count+last is
genuine earlier-position order; the remainder is nonlinear
counts/context modelling in the boosting class. Reading: logged order
beyond last event + counts exists, but only as finite-state/short-history
position information exploited by boosting; the linear recurrent state
adds nothing material beyond counts+last.

## Remaining-point error, value, ARC, horizon

State-value MSE (MAE in evidence; BOS-only MSE in brackets):

| Arm | 2021–22 MSE (BOS) | 2022–23 MSE (BOS) |
| --- | ---: | --- |
| v_last table | 0.698354 (1.418996) | 0.694582 (1.410924) |
| v_count ridge | 0.707074 (1.418958) | 0.703382 (1.410844) |
| v_count_last ridge | 0.697030 (1.418947) | 0.692758 (1.410826) |
| v_recurrent ridge | 0.696608 (1.418947) | 0.692345 (1.410826) |
| v_short_hist LightGBM | **0.696109** (1.418132) | **0.691563** (1.409282) |

Order/value gains over count+last are ≤0.0012 MSE — negligible next to
the next-event signal, and zero at BOS (no lineup information in any
count/order feature). Telescoping and ownership conservation are exact
(max abs error 0.0 on 4,952/4,944 checked possessions per fold; the
EOS-closure identity is asserted in tests). Frozen next-possession
horizon sensitivity: extended-target MSE ties (recurrent 2.567259 vs
count+last 2.567356 in 2021–22; 2.569377 vs 2.569630 in 2022–23) — no
order gain survives the horizon change.

ARC comparator (diagnostic only; #643 retain-none governs placements):
season-opening EBV lineup predictor BOS MSE 1.416175 / 1.408849 vs train
mean 1.416618 / 1.409186 (Δ −0.00044 / −0.00034, corr 0.028 / 0.021).
It marginally beats the context-only V-at-BOS (~1.4189 / 1.4108) because
it carries lineup information the sequence features do not — consistent
with the #550 stress sign and with #643's dev-fold retain-none verdict,
under which it is not a candidate here. Immediate rewards
`pts + V(next) − V(current)` are reported as constructions with exact
telescoping/ownership accounting, not as policy values: all values are
observed conditional expectations under logged behaviour.

## Legal rollouts (separately reported diagnostic)

Observed transitions are strict-legal at 99.976% / 99.969% (top illegal
observed pairs are rare PBP anomalies: final-FT-made → shot,
foul → EOS). Free-running sampled rollouts (2,000 possessions/fold/arm,
seed 535, BOS context frozen): last-event legal rate 0.9935 / 0.9940
(its failures concentrate on the ambiguous `REB_O_TEAM` placeholder
state); count+last, recurrent and short-history are ≥0.9995 in every
fold (recurrent 2021–22 exactly 1.0000), EOS rate 1.000, mean generated
length 2.83–2.86 tokens vs 2.85 observed. Illegal transitions do not
persist for the order arms.

## Pregame transfer (exported summaries; stop rule fires)

Past-only per team-game summaries (4,582 exported dev team-games; each
from a model fitted before that season) were tested in a bounded
#640-style diagnostic: weekly ridge refits of pilot turnover rate on the
shrunk trailing control plus trailing exported summary features, scored
on strictly later team-games. Challenger MAE 0.032375 vs control
0.032189, Δ **+0.000186** [week 95% CI −0.000066, +0.000443], p = 0.15 —
held-out transfer fails point-wise. Per the issue stop rule
(`held_out_transfer_fails = true`) the sequence model is **not advanced**
despite the within-game next-event order signal, and no transformer is
advanced. The full #556 margin-channel transfer is recorded skipped
(bounded compute; single-channel turnover diagnostic only, labelled as
such in the evidence).

## Post-selection stress (exposed; separate; no inference)

2023–24 Gold with 2022-fold models frozen: next-event log loss
short-history 0.8617, recurrent 0.8815, count+last 0.8816, count-only
0.8955, last-event 0.9114, marginal 2.0927; state-value MSEs repeat the
dev ordering (short-history best, 0.7041). Direction persists on the
exposed season; no gate, Holm or advancement claim attaches.

## Verdict

**Order information beyond last event + counts is real but narrow, and
the stop rule still fires.** Short-history boosting beats the strongest
counts+last control by −0.0185 pooled log loss in both folds (Holm
rejected, preserve-last shuffle destroys ~half the gain), while the
linear recurrent model's increment is −0.0002 (below the 0.005 gate
margin; counts explain it). State-value gains are ≤0.0012 MSE, the
next-possession horizon ties, ARC remains a retain-none diagnostic
comparator, rollouts are legal, and the bounded pregame transfer
diagnostic fails (+0.000186 MAE). Therefore: do not advance a sequence
model or a transformer on this evidence; record the short-history
within-game signal for a later cycle only. No policy-optimization,
off-ball, tracking or unlogged-pass claim is made.

## Limitations

* Tokens are coarse (no shot location/type beyond made-2/made-3/miss, no
  lineup/player identity in sequence features); `REB_O_TEAM` conflates
  dead-ball placeholders with team offensive rebounds, which is exactly
  where the last-event rollout fails.
* ML arms train on stride-2 steps (stated subsample); evaluation covers
  every step on identical keys (coverage 1.0 by construction).
* Rollout context (clock) is frozen at BOS; rollout legality is a
  transition diagnostic, not a game simulator.
* Transfer is a single-channel pilot-turnover diagnostic with a
  simplified shrunk control, not the full #640 weekly benchmark or the
  #556 margin channel.
* Dev priors/models are season-block fits; Gold/Silver are exposed.
  Retrospective date proxies only; no deployment claim.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"
# output must not exist and must stay outside the repo:
PYTHONPATH=src OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 \
"$ROOT/.venv/bin/python" -m bil.models.m12_sequence \
  --data-root "$ROOT/data" \
  --output /private/tmp/bil647/run1-evidence.json \
  --bootstrap-draws 10000 --stress-season 2023
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest tests/test_m12_sequence.py -q
"$ROOT/.venv/bin/ruff" check src/bil/models/m12_sequence.py tests/test_m12_sequence.py
PYTHONPATH=src "$ROOT/.venv/bin/mypy" src/bil/models/m12_sequence.py
```

Evidence JSON pins pilot manifest/per-table, model-row and
score-allocation SHAs per season, the vocabulary SHA, library
availability (torch absent recorded), module SHA, STEP-0 reproduction,
inner gate, per-fold/pooled next-event and value results, placebos,
rollouts, ARC/horizon audits, exported transfer summaries and the
exposed stress block. Bounded compute: 677 s wall, 5.88 GiB peak RSS,
2 threads, at the sealed settings above.
