# #538 — Actual tip/finalization verification and refreshed postgame labels

Experimental, data-pipeline evidence only. Labels follow `docs/PROJECT_PLAN.md`:
**Documented** (in a cited source, ADR, or pinned build), **Inferred** (reasoned
from documented evidence), **Experimental/Unregistered** (built here). This task
supplies postgame labels only — no forecasts, no outcome grading changes, and no
modification of the frozen #303/#489 closures or any collector.

## Verdict summary

| AC | Verdict | Basis |
| --- | --- | --- |
| Bind game/team/player mappings to exact capture + revision; reproduce archived 303 before a newer receipt | **Done** | `verify_revision_binding` requires every required postgame input digest to match the receipt (stale rejection), hash-verifies objects and parquet outputs. `reproduce_archived_crosswalk` recomputes the 303-game result from parquet bytes. Frozen-builder replay of the Dec 2 capture reproduced all four parquet SHA-256s exactly. |
| Reconcile scores, team minutes incl. OT, positive appearances, explicit nonparticipants; unknowns separate from healthy DNPs | **Done** | Scores and expected team minutes (`5 × (48 + 5·OT)`) are recomputed from crosswalk/team logs and from emitted played-label sums; failures quarantine the game and withhold its labels (counted). Appearance classes reuse the #489 ledger unchanged. |
| Pin independently evidenced actual tip + finalization with provenance; never substitute scheduled tip | **Done with stated single-source limit** | Scheduled tip = ESPN box `game_date_time` (separate field). Actual tip = unique opening jump ball (period-1 `msg_type=10`, `secs_game=0`) `time_actual` in the verified Bentes pbp, corroborated by the period-start feed marker within 1s and by no earlier live action; the feed marker is reported separately as `feed_start_at` and never used as a tip. Finalized = unique final-period Game End (`msg_type=93`) corroborated by the final period-end marker (reported separately as `final_period_end_at`) with no later event timestamps. Missing/duplicated/contradictory/implausible values stay `None` with reasons. See Limitations: the pbp is one source, sanity-checked against scheduled tip, not two-source corroborated. |
| Report unknown clocks alongside scheduled/captured/matched/quarantined/revised | **Done** | Every summary carries all six counts plus per-clock reason counters. Real Dec 11 evidence: 342 scheduled/captured/matched, 0 quarantined, 0 revised, 39 new vs prior; **2 unknown actual tips** (`opening_jump_ball_missing`) and **3 unknown finalizations** (2× `game_end_event_missing`, 1× `events_after_game_end_marker`). |
| Demonstrate deterministic replay, stale rejection, corrected box, ambiguous identity, participant missing from projected roster | **Done (one real, rest synthetic-as-labelled)** | Replay: builder and label payloads byte-identical on rerun (below). Stale: real (Dec 11 receipt + archived v1 crosswalk rejected) and synthetic. Corrected box: synthetic (real overlap showed zero corrections). Ambiguous identity: synthetic (real Dec 11 crosswalk is all-exact). Roster-missing participant: real (68 played rows flagged, kept `played`) and synthetic. |

## What shipped

### New module (`src/bil/data/postgame_verification.py`)

- **`verify_revision_binding(store, receipt, crosswalk)`** — job/season/issue
  checks; per-key digest equality between receipt entries and crosswalk pins
  (`StaleCrosswalkError` on mismatch — this extends #489's player-box-only pin
  check to all five postgame inputs, including the pbp that supplies clocks);
  hash-verification of each captured object; hash + row-count verification of
  all four crosswalk parquets. Returns the full digest binding.
- **`reproduce_archived_crosswalk(crosswalk)`** — recomputes game/admitted/
  exact counts, OT breakdown, and log/crosswalk row counts from the parquets
  and compares them to `ARCHIVED_303_EXPECTED` (303 / 303 / 303 / 14 OT
  {1:13, 2:1} / 6,728 / 606 / 503 / 503). Mismatch raises, it does not warn.
- **`pin_game_clocks(...)`** (pure) — per game: scheduled tip only from ESPN
  box `game_date_time` (conflicting distinct values → unknown); actual tip
  only from a unique opening jump ball with tz-aware `time_actual` whose
  timestamp agrees with the period-start feed marker within 1s, precedes no
  live action (earliest period-1 live timestamp must not precede the jump
  by >1s), is sanity-windowed vs scheduled (−30 min … +4 h) and, when no
  scheduled tip exists, date-checked in ET; finalized only from a unique
  final-period `msg_type=93` Game End agreeing with the final period-end
  marker (−1s…+10s), with no later non-derived event timestamps, after the
  actual tip, with plausible duration (45 min … 8 h).
  `feed_start_at`/`final_period_end_at` are diagnostics, never substitutes.
  Provenance records source key, object SHA-256, field, msg type, period,
  event number and the corroborating marker. A scheduled tip is never
  copied into `actual_tip_at`. Tolerances are evidence-based: in both real
  receipts opening jumps sit −0.03s…+0.01s from their feed markers and Game
  End markers 0.01s…2.9s after final period ends.
- **`reconcile_games(...)`** (pure) — builder-non-admitted games stay
  quarantined with their builder status; admitted games must also pass
  recomputed Bentes-vs-ESPN-vs-team-log scores, zero builder conflict counts,
  crosswalk ESPN minute sums and emitted played-label minute sums against the
  OT-aware expected total (6.0 min rounding tolerance, the #303 constant).
- **`build_postgame_labels(...)`** — binds the revision, reuses
  `load_appearance_evidence` (#489) for appearance classes, loads pbp
  tip/end candidates and the captured roster from the *same verified
  receipt*, pins clocks, reconciles games, flags
  `missing_from_captured_roster` against only the roster object evidenced
  in that same verified receipt — never a projected/pregame roster, and
  classification never depends on the join (played evidence wins; the flag
  never relabels), withholds labels of recompute-quarantined games, and returns a
  deterministic `{labels, clocks, games}` payload plus an aggregate summary
  (disposition counts, clock reason counters, coverage loss, status counts,
  per-game fingerprints vs a prior crosswalk → new/revised counts).
- **CLI** writes the payload as one immutable content-addressed JSON object
  plus a 0444 `manifest.json` carrying the binding and payload hash. Output
  directory must be new (caller-owned, e.g. under `/tmp`); nothing is written
  into the repository data tree by this module.

The frozen #303 builder still stamps `espn-box-crosswalk-issue-303-v1` on
every build, including the Dec 11 refresh below. #538 therefore identifies
revisions by manifest/input/output digests, not by that version string, and
the Dec 11 build exists only as a private temp artifact — promoting it to a
versioned closure is a maintainer decision outside this issue.

## Real-data evidence (private captures, aggregate numbers only)

Archived Dec 2 revision reproduced, then refreshed from the Dec 11
`postgame_github` receipt (candidate crosswalk built with the unmodified
#303 builder into temp storage):

| | Archived v1 (Dec 2 receipt) | Refreshed candidate (Dec 11 receipt) |
| --- | --- | --- |
| Scheduled / captured / matched games | 303 / 303 / 303 | 342 / 342 / 342 |
| Quarantined (coverage loss) | 0 (0.0) | 0 (0.0) |
| Revised vs prior / new vs prior | — / — | 0 / 39 |
| OT matched games | 14 | 14 |
| Labels: played / dnp_cd / inactive_injured / unknown | 6,728 / 1,172 / 61 / 45 | 7,557 / 1,325 / 67 / 51 |
| Withheld label rows | 0 | 0 |
| Unknown scheduled / actual / finalized clocks | 0 / **2** / **3** | 0 / **2** / **3** |
| Played rows missing from captured roster (flagged, kept played) | 22 | 68 |
| Nonparticipant rows missing from captured roster | 52 | 74 |

Clock empirics: actual-minus-scheduled tip delay is 2.25–24.13 min
(median ≈11.0 min) over the 340 Dec 11 games with a pinned actual tip;
pinned durations are 1.96–3.04 h over 337 games with both clocks pinned.
Two games have no opening jump ball in either receipt — one records only a
held-ball jump ≈19s after its feed marker (with first live action then),
the other no period-1 jump at all — so their actual tips are honestly
unknown (`opening_jump_ball_missing`) even though a feed-start marker
exists; labels remain matched. Three finalizations are unknown: two games
lack a Game End marker in both receipts, and one game's period-1 tail
events carry timestamps ≈663s after its Game End marker
(`events_after_game_end_marker`), contradicting the marker. Strict grading
must withhold the union (5/342 games, 1.5%) when it requires both clocks;
the summary counts each unknown class separately.

Overlap check Dec 2 → Dec 11: zero score, period, minute, or point
differences across the 303 previously admitted games — the newer receipt
adds 39 games and corrects none. No real corrected box was observed in this
window; the corrected-box path is demonstrated synthetically (below).

Deterministic replay (all runs into temp storage outside the repository):

- #303 builder rerun on the Dec 2 capture reproduced all four archived
  parquet SHA-256s exactly (manifest differs only in `built_utc` and the
  capture-path string form). Rerun on the Dec 11 capture likewise reproduced
  all four output SHA-256s.
- #538 label payload rerun on Dec 11 produced a byte-identical payload
  (same `labels_object_sha256`, identical manifest).

Hashes (private artifacts; aggregates only are published here):

- Archived v1: capture manifest `056f1258…77432dd`, crosswalk manifest
  `ad2bc945…7fbd93f8`, label payload `8bab6e73…abb4edcf`.
  Outputs: game_crosswalk `3e79a944…`, player_crosswalk `9e2cff53…`,
  player_game_logs `80fc1dc5…`, team_game_logs `aa811119…`.
- Dec 11 candidate: capture manifest `f573f230…53dc`, crosswalk manifest
  `ec3b9a1d…97a1e` (this build), label payload `262fde5a…90cdd`.
  Inputs include pbp `3f125235…ab8142`, player box `d231bbda…7395dea`;
  outputs: game_crosswalk `69692a4b…`, player_crosswalk `caf050d7…`,
  player_game_logs `98913a18…`, team_game_logs `00bed898…` (full digests in
  the temp manifests).

## Synthetic demonstrations (`tests/test_postgame_verification_538.py`)

- **Stale crosswalk**: corrected receipt + original crosswalk (and, live,
  Dec 11 receipt + archived v1) raises `StaleCrosswalkError`.
- **Corrected box**: a second fixture revision with corrected player minutes
  supersedes — labels carry the corrected minutes, the game is flagged
  `revised_vs_prior`, prior version preserved untouched.
- **Ambiguous identity**: a game whose athlete is `ambiguous` in the player
  crosswalk is builder-quarantined; it emits no labels and no zero-minute
  invention, and the coverage loss is counted (1 of 2 captured games).
- **Participant missing from projected roster**: a played participant absent
  from the captured roster snapshot keeps `played` with
  `missing_from_captured_roster=true`.
- **Clock falsification**: no opening jump ball → actual unknown despite
  known scheduled tip and feed-start marker; duplicated jumps, a jump 19s
  after the feed marker, live action before the jump, a jump before the
  feed marker, events after the Game End marker, Game End/final-period-end
  disagreement, and a wrong-period Game End marker each → unknown with a
  distinct reason.
- **OT minutes / score recompute**: 265-minute OT expectation passes;
  altered final score or short label minutes quarantine the game.

## Falsification and limits

- **Withholding works as specified**: inconsistent games are quarantined,
  their labels withheld from the payload, and the loss counted
  (`quarantine_reasons`, `coverage_loss_quarantined_over_captured`,
  `withheld_label_rows`). In the real Dec 2/Dec 11 windows the recompute
  layer quarantined nothing beyond the builder — the builder had already
  admitted only exact games.
- **Actual tip is single-source pbp evidence.** `time_actual` is populated
  in the 2026–27 Bentes pbp from this supplier (the earlier pilot files had
  it entirely null, per `docs/research/nba-source-validation.md`); within
  the receipt the jump ball is corroborated by the feed-start marker and
  earliest live action, and sanity-checked against the independently
  captured ESPN scheduled tip. Feed markers (`feed_start_at`,
  `final_period_end_at`) are diagnostics only. There is no second
  wall-clock receipt in `postgame_github` to corroborate it — the CDN
  `postgame` job state is empty in this store. If a future receipt lacks
  `time_actual`, every actual tip becomes unknown by construction; that is
  the intended fail-closed behaviour, and scheduled/feed markers must
  still never be substituted.
- **`finalized_at` here means the corroborated Game End wall clock**,
  distinct from label `available_at` (the #489 bound: later of receipt
  observation and crosswalk build). Consumers needing a known-final bound
  for a strict cutoff should use `available_at`; consumers needing horizon
  closure use `finalized_at` and must withhold the games where it is
  unknown (3/342 real).
- **Roster flags are capture-time evidence.** `sdv_nba_rosters` is the
  snapshot in the same receipt, not a roster at the pregame origin;
  post-game transactions can explain some of the 68 real flags. The flag is
  diagnostic only and never changes a classification.
- **No new feeds were collected and nothing was promoted.** The Dec 11
  crosswalk/labels are temp artifacts identified by digest; installing them
  as a versioned processed closure remains a maintainer decision.

## Reproduction

```sh
ROOT="/Volumes/Mini SSD/code/basketball-intelligence-lab"

# Unit verification (no live data)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m pytest \
  tests/test_postgame_verification_538.py \
  tests/test_appearance_ledger.py tests/test_appearance.py -q

# Archived Dec 2 labels (reproduces the 303-game v1 result first)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.postgame_verification \
  "$ROOT/data/raw/local-captures" \
  "$ROOT/data/raw/local-captures/captures/postgame_github/20261202T083005Z/manifest.json" \
  "$ROOT/data/processed/2026-27/issue-303-espn-box-crosswalk-v1" \
  /tmp/bil-538-labels-20261202 --reproduce-archived-303

# Build the refreshed candidate crosswalk from the Dec 11 receipt (temp only)
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.espn_box_crosswalk \
  "$ROOT/data/raw/local-captures" /tmp/bil-538-xwalk-20261211 \
  --manifest "$ROOT/data/raw/local-captures/captures/postgame_github/20261211T083005Z/manifest.json"

# Refreshed labels, diffed against the archived prior revision
PYTHONPATH=src "$ROOT/.venv/bin/python" -m bil.data.postgame_verification \
  "$ROOT/data/raw/local-captures" \
  "$ROOT/data/raw/local-captures/captures/postgame_github/20261211T083005Z/manifest.json" \
  /tmp/bil-538-xwalk-20261211 /tmp/bil-538-labels-20261211 \
  --prior-crosswalk "$ROOT/data/processed/2026-27/issue-303-espn-box-crosswalk-v1"
```
