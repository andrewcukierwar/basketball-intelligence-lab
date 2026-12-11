# #489 — Pregame starters, injury severity/DNP ledger, and eval-only closing lines

Experimental, data-pipeline evidence only. Labels follow `docs/PROJECT_PLAN.md`: **Documented** (in a cited source, ADR, or pinned build), **Inferred** (reasoned from documented evidence), **Experimental/Unregistered** (built here; prospective claims require registration and live captures by the maintainer — agents author and test scripts, the maintainer installs and runs them, per ADR-0051).

## Verdict summary

| AC | Verdict | Basis |
| --- | --- | --- |
| Pre-tip lineup capture path (launchd, content-addressed 0444, UTC receipts, ≥95% canonical join verification) | **Path built and unit-verified; live join rate pending maintainer runs** | `run_pregame_lineup_capture` polls ESPN scoreboard → summary fetches only for games tipping within the window and strictly before tip; objects 0444 with UTC manifests; `lineup_join_coverage` reports canonical join rates. No live pre-tip window was run in this change, so the ≥95% figure is **not** claimed — the ceiling is documented below. |
| Structured injury-severity & DNP schema | **Classifier done (code + unit tests); ledger production unwired** | `availability_report` captures printed reasons (incl. link-keyed wrapped joins) with deterministic tier classification; `bil.data.appearance` classifies `played/dnp_cd/inactive_injured/not_on_roster/unknown` under declared precedence and the contract is amended — but no postgame capture job emits ledger rows yet (no `src/` caller), so this AC's production half remains future work. |
| Evaluation-only closing-line store, segregated, receipt < tip, lineage-guarded | **Done (code + tests)** | `bil.data.market_eval`: strictly-pre-tip acceptance guard, immutable segregated store (`data/raw/external/market-eval/`), per-capture manifests; AST + path-scan guard (`tests/test_market_eval_lineage.py`) mirroring the EPM lineage test. |
| Prospective ablation ≥50–100 live games | **Not run — harness shipped, registration required** | `bil.models.availability_489_eval` scores predeclared arms (baseline/#170 status/severity/starters) with paired cluster-bootstrap deltas and a closing-spread diagnostic. A prospective claim needs the maintainer's live captures over weeks plus protocol registration (origin/clock re-registration — see Falsification). No ablation numbers are claimed here. |

## What shipped

### 1. Injury severity (`src/bil/data/availability_report.py`)

`PlayerStatus` now carries the printed `reason` (empty when none printed) and a `severity` property backed by `classify_injury_reason`: deterministic regex rules in declared precedence — `g_league_two_way` → `personal_suspension` → `illness` → `major_surgery_return` → `rest_load_mgmt` → `minor_soft_tissue` → `unknown` (empty/unmatched, fail-closed). Single-line reasons are captured from the player row; wrapped two-line reasons are joined via per-page fragment→player links (`_wrapped_reason_links`: a fragment joins only when exactly one player row claims it), keyed by the owning player's page+ordinate so team-boundary and neighbour cases cannot misattach. The major tier requires surgery/post-op context — bare "ACL"/"Achilles" reasons (usually sprains/tendinitis) classify minor. The CLI gains a severity counter. Existing status/weight behaviour (#170) is untouched: `PlayerStatus` gained only a defaulted trailing field.

### 2. Appearance ledger (`src/bil/data/appearance.py`, contract amended)

Pure, stdlib-only classification from evidence bundles (box minutes, roster membership at origin, report status/severity, ESPN inactive flag, started flag) under declared precedence: `played` (positive minutes) > `unknown` (no roster evidence) > `not_on_roster` > `inactive_injured` (explicit `out` or ESPN inactive) > `dnp_cd`. `docs/data-contracts.md` `appearance.status` is amended to the five-value enum with the legacy mapping (`dnp_cd→dnp`, `inactive_injured→inactive`, `not_on_roster→unknown`). This closes the historical gap where `MIN=0`/absent appearances vanish: rostered non-players now have explicit rows distinguishing healthy scratches from injured-inactives.

### 3. Pre-tip lineup capture (`src/bil/data/local_capture.py` + launchd)

`run_pregame_lineup_capture`: fetches the ESPN scoreboard through the existing polite/allow-listed client, then fetches summaries **only** for games whose scheduled tip is within `window_minutes` (default 90) and strictly after a freshly-read clock — checked before the fetch, re-checked after it (a tip crossed mid-fetch discards the payload), and events with unknown tips are never fetched (explicit IDs included; all three dispositions are recorded in the manifest). Naive clocks are refused. Payloads are content-addressed 0444 objects with UTC receipts (existing store machinery), and parsed lineup rows are persisted as their own immutable object. `parse_pregame_lineups` extracts ESPN roster rows (starter/did-not-play/position); `lineup_join_coverage` reports athlete/event join rates against canonical mappings plus, when given a scheduled-event denominator (e.g. the manifest's wanted events — the crosswalk loader itself is caller responsibility), the scheduled-game join rate the AC requires. New launchd template (`capture-pregame-lineups`, `StartInterval` 600s — tip-relative timing cannot be expressed as calendar intervals; market recording on by default into `<store>/market-eval`) and installer label/runtime updated; dry-run by default.

### 4. Eval-only closing lines (`src/bil/data/market_eval.py`)

`record_market_lines` parses ESPN scoreboard odds (provider fields verbatim; home spread derived **only** from a `details` string whose abbreviation matches the home or away competitor — anything else, including the raw `spread` field whose sign convention is unverified live, is recorded verbatim with basis `unavailable` and never sign-assumed; the evaluator likewise only trusts `details`-basis spreads), accepts rows **only** when `captured_at` is strictly before the event's *scheduled* tip (explicit tip map or payload date; unknown tip rejected — the AC phrases this as `actual_tip_at`, but pre-tip the actual tip is unknowable, and scheduled tip is the enforceable proxy: a capture before scheduled tip precedes any plausible actual tip), and persists payload + rows as immutable, digest-verified objects with a per-capture manifest under a segregated store root (`data/raw/external/market-eval/`). Timestamps must be tz-aware. The lineup job records into it when `--market-store` is set (the launchd template sets it by default). `tests/test_market_eval_lineage.py` guards the whole `src/bil` tree (alias-aware AST import scan plus store-path text scan, mirroring `test_audit_checkpoint2_lineage.py`) against imports/references outside the allow-list (store, capture job, #489 evaluator).

### 5. Ablation harness (`src/bil/models/availability_489_eval.py`)

Scores finished games against predeclared arms with no fitting: per-arm minutes MAE/RMSE over the union denominator (the #170 convention), paired cluster-bootstrap Δ vs baseline (week clusters only when *every* game is week-labelled, else game clusters — labelled in output, with a degenerate-CI warning below 2 clusters), margin RMSE per arm when predictions exist, and the closing diagnostic (closing-spread RMSE vs actual margin; BIL-vs-market spread-agreement RMSE; non-`details` spreads rejected and counted). Arm constructors `apply_severity` / `apply_starters_floor` carry **experimental, unregistered** constants (documented in-module). `validate_pregame_clocks` fails closed on naive/late inputs and is wired into `evaluate`/CLI via `--origin` + `--pregame-records`. The module is the only sanctioned market-store consumer outside capture. **Explicit harness gaps:** no win log-loss (margin RMSE only — log-loss needs the #170 calibration/sigma machinery), and no record-builder that turns captured market/lineup objects into evaluator game records (provider/latest-line selection and sign convention are future glue).

## Falsification and ceilings (Documented/Inferred)

- **Live join rate (≥95% AC) is unmeasured.** ESPN summary rosters exist only after lineups are announced (typically ~30 minutes pre-tip, sometimes later for late scratches); the 10-minute polling interval plus 90-minute window bounds capture latency, but some games will announce inside the final poll gap or not at all in the ESPN feed. Until the maintainer installs the job and runs it across scheduled games, the achievable ceiling is unknown — `lineup_join_coverage` is the measurement instrument, and the AC should be judged on its output over a registered window, not on synthetic fixtures (which verify the mechanism only).
- **Closing-line capture ceiling.** With 10-minute polling, the last pre-tip capture lands 0–10 minutes before tip by construction of the strictly-before-tip guard; provider odds shape is taken from the ESPN scoreboard schema as documented in code comments and parsed defensively (missing odds → zero accepted rows, counted — never guessed). If ESPN changes the shape, coverage falls to zero visibly rather than silently corrupting the benchmark.
- **Prospective ablation cannot be completed inside a code change.** 50–100 live games require weeks of maintainer-run captures (lineups, #55 reports, closings) plus a registered protocol: the #170 origin (tip−30, freeze ≤ tip−25) predates typical starter announcements and closing captures, so a starters/closing arm at that origin would leak. Registration must move the origin (e.g. tip−5 with its own freeze rule) or score starters/closing arms at a separately declared later origin. Until then, harness outputs are retrospective diagnostics only, and the severity/starters constants above must not be tuned on the evaluation games.
- **Paid Tier-1 decision trigger.** If, after a registered live window, pre-tip starter coverage or join rate falls below the AC thresholds for structural reasons (announcement latency, ESPN feed gaps), the falsification path in #489 applies: document the ceiling and evaluate a paid lineup/injury API before M12 live deployment. Nothing in this change prejudges that decision.

## Reproduction

```sh
# Unit verification (no live data)
uv run python -m pytest tests/test_availability_report.py tests/test_appearance.py \
  tests/test_pregame_lineup_capture.py tests/test_market_eval.py \
  tests/test_market_eval_lineage.py tests/test_availability_489_eval.py -q

# Dry-run launchd rendering (installs nothing)
bash scripts/install_local_capture_launchd.sh --store /abs/path/to/local-captures \
  --render-dir /tmp/bil-render

# Maintainer live runs (Mac mini, after review + --install):
#   python -m bil.data.local_capture <store> pregame-lineups --window-minutes 90 \
#       --market-store data/raw/external/market-eval
```

## Limitations and consequences

- **No live numbers are claimed.** Join rates, capture coverage, and all ablation metrics await registered prospective collection; synthetic fixtures verify mechanisms and guards only.
- **Severity tiers are lexical.** Printed reasons are short ("Left Ankle Sprain", "Rest", "Illness"); the classifier is exact on such text by construction and deliberately returns `unknown` off-pattern rather than guessing. Wrapped-reason joins cover the paired-continuation layout only.
- **Appearance `dnp_cd` is the residual category** (rostered, no minutes, no out/inactive evidence). A doubtful-status player who then sits is `dnp_cd` by the declared rule — recorded with its report status/severity fields for downstream ramp-up modelling rather than forced into `inactive_injured`.
- **Unchanged.** #170 status weights, clocks, and fallback semantics; pilot/appearance canonical builds; ADR-0051 access rules (ESPN remains a private-research corroborator, zero redistribution); no training code reads market lines (guard-tested).
