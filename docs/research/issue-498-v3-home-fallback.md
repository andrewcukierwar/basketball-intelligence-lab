# #498 — `v3_home_undetermined` gate: root cause and box-home fallback

Experimental, data-pipeline evidence only. Labels follow `docs/PROJECT_PLAN.md`: **Documented** (in a cited source or pinned build), **Inferred** (reasoned from documented evidence), **Experimental** (produced by this run; private trial outputs stay in local scratch storage).

## Verdict

| AC | Verdict | Basis |
| --- | --- | --- |
| Root-cause note for `0041300173` and `0020300001` (vote counts, description evidence) | **Done (Experimental)** | Both fail the 90% vote share because pre-2020 V3 running scores reset to `(0,0)` on most rows; each reset drop casts a spurious vote against the *next* row's actor. Details and counts below. |
| Fallback behind the same hard checks (no relaxed invariants); single-game trials on both games + accepted controls | **Done (Experimental)** | `rebuild_game` trusts the pinned box designation only when `derive_home` is inconclusive; confident votes contradicting the box still quarantine (`v3_home_conflict`). Post-fix trials: `0020300001` accepted; `0041300173` quarantines downstream (`unresolved_starters`, its pinned reason) — neither stops at the home gate. |
| Existing V3 adapter tests green; no change to previously accepted games' rows | **Pass** | `test_pilot_v3_events`, `v2slots`, `r4`, pre-2020 vocab, schema inventory, and `test_pilot` suites pass. Control games (`0020300002`, `0021300001`) rebuilt pre-/post-fix: 8/10 parquets byte-identical, the other two identical except `ingested_at`. Logically the fallback can only fire where the old code always quarantined. |

## Root cause (Experimental)

`derive_home` (`src/bil/data/pilot_v3_events.py`) casts one vote per row where exactly one of `scoreHome`/`scoreAway` changed vs. the previous row, credited to the row's acting team; home requires both teams to have ≥5 votes with ≥90% agreement. In the pinned pre-2020 V3 archives the running scores are `(0,0)` on most rows (360/459 in `0020300001`, 391/529 in `0041300173`): they carry cumulative values on scoring rows (consecutive scoring rows keep cumulative scores) and reset to `(0,0)` on the next non-scoring row. A reset drop such as `(3,0) → (0,0)` is a single-side change, so it votes "home scored" for whoever acts next — usually a miss/foul/turnover by the *other* team. Single-side reset votes can only occur while the other side is still 0 (early-game rows), which is why there are exactly 2 and 3 of them. Those spurious votes are exactly the discordant ones:

| Game | Box home | Votes: box-home team [home/away] | Votes: away team [home/away] | Failing share |
| --- | --- | --- | --- | --- |
| `0020300001` (2003–04 R) | 1610612755 (76ers, 89) | 15/0 (100%) | 2/10 (away share 83.3%) | Away share < 90% |
| `0041300173` (2013–14 PO) | 1610612757 (Trail Blazers, 116) | 18/3 (home share 85.7%) | 0/20 (away share 100%) | Home share < 90% |

Discordant rows (all reset drops, actor = next row's team):

- `0020300001`: actionId 6 — Missed Shot by 1610612748 (Heat) after `(3,0)→(0,0)`; actionId 11 — Offensive Foul by 1610612748 after `(5,0)→(0,0)`. Both vote "1610612748 is home".
- `0041300173`: actionId 8 — Missed Shot by 1610612757 after `(0,3)→(0,0)`; actionId 13 — Missed Shot by 1610612757 after `(0,6)→(0,0)`; actionId 18 — Turnover by 1610612757 after `(0,8)→(0,0)`. All vote "1610612757 is away".

In both games the majority of votes already agrees with the box orientation; the gate fails on reset artefacts, not on genuine ambiguity about which team is home. Final V3 scores match the box in both games (89–74 and 116–121), and both games carry a designated box home (`home=True/False` flags in the pinned team logs), which `pilot.py` already passed into `rebuild_game` — it was only used as a conflict check, never as a fallback.

A vote-logic fix (e.g. ignoring score decreases) was considered and deliberately not taken: it would change `derive_home` for games across all archives and put the "previously accepted games unchanged" property at risk. The box fallback is inert by construction for any game the vote decides.

## Fix

In `rebuild_game` (`src/bil/data/pilot_v3_events.py`), when `derive_home` returns `None`:

- `home` designated by the box and in `teams` → use it (pinned input evidence).
- Otherwise → quarantine `v3_home_undetermined` exactly as before.

A confident derived home contradicting the box still quarantines `v3_home_conflict`; no threshold, check, or invariant was relaxed. The fix sits in the shared `rebuild_game`, so all five V3 event sources (`v3`, `v3v2`, `v3native`, `v3heavefb`, `v3r4`) inherit it with no `pilot.py` change. `EVENT_SOURCE_VERSION` is unchanged by this PR (it stands at `v3-live-events-3` via the stacked #508 base, whose season-gating of the pre-2020 pairs is behavior-identical on the archives at issue here): the fallback fires only on games the old code quarantined unconditionally, so no previously accepted game's rows can change; new build manifests still distinguish runs via `code_commit`. (Freeze coordination corrected on review: `pilot_v3_events.py` is actively hashed by the pulse freeze — v1 left byte-identical for `m11-final-freeze.json`, live binding is `pulse-freeze-v2.json` (ADR-0073, PR #512) with this PR's amendment #5 appended on the stacked base.) Downstream hard checks remain the safety net for a wrongly-trusted designation: the box final-score check (quarantine `v3_box_final_mismatch` — a swapped designation swaps the expected `(home, away)` points tuple, which can only match on a tie) and period-score reconciliation still run before acceptance. (The substitution-signature check is orientation-invariant and does not catch a swap; it is not part of this argument.)

Regression tests (`tests/test_pilot_v3_events.py::test_box_home_fallback_when_running_scores_are_inconclusive`): flat `(0,0)` scores (limiting case of the reset pattern) rebuild under the box home with correct description sides; the same game undesignated still raises `v3_home_undetermined`; a split-vote variant (one discordant basket pushing a share below 90%) falls back. Existing confident-vote and conflict tests are unchanged.

## Single-game trials (Experimental, `v3v2` + `--same-clock-rule --free-throw-miss-rule --control-ownership`)

| Game | Pre-fix | Post-fix |
| --- | --- | --- |
| `0020300001` (2003–04 regular; accepted in pinned pilot) | Quarantined `v3_home_undetermined` | **Accepted** — box final matched, 4/4 periods matched, substitutions matched |
| `0041300173` (2013–14 playoffs; pinned reason `unresolved_starters`) | Quarantined `v3_home_undetermined` | Quarantined `unresolved_starters` (downstream only; substitutions now matched) |
| `0020300002` (control, 2003–04) | Accepted | Accepted — parquets identical to pre-fix build except `ingested_at` in `game`/`game_stream` |
| `0021300001` (control, 2013–14) | Accepted | Accepted — parquets identical to pre-fix build except `ingested_at` in `game`/`game_stream` |

No playoff cohort is recovered by this fix (as #498 states): `0041300173` still fails its downstream hard check, and the other eleven #490 quarantines are unaffected. The value is adapter correctness for pre-2020 V3 work — a gate that blocked *accepted* games no longer does.

## Reproduction

```sh
# Trials (scratch outputs; designs mirror the #490 AC2 trial). The trials in
# this doc ran with the fix as uncommitted changes on HEAD; --code-commit is
# accurate as written only from a committed tree.
uv run python -m bil.data.pilot build data/raw/2003-04/batch4-v1 <scratch>/0020300001 \
  --code-commit $(git rev-parse HEAD) --event-source v3v2 --game-id 0020300001 \
  --same-clock-rule --free-throw-miss-rule --control-ownership
uv run python -m bil.data.pilot build data/raw/2013-14/issue-98-v1 <scratch>/0041300173 \
  --code-commit $(git rev-parse HEAD) --event-source v3v2 --game-id 0041300173 \
  --same-clock-rule --free-throw-miss-rule --control-ownership
uv run python -m pytest tests/test_pilot_v3_events.py tests/test_pilot_v3_v2slots.py tests/test_pilot.py -q
```

## Limitations and consequences

- **Fallback games are not labelled in outputs.** `rebuild_game` exposes no provenance channel for fallback use; a game accepted via fallback is indistinguishable in the build artifacts except by recomputing `derive_home`. If provenance labelling is ever wanted, it needs its own plumbing (a follow-up, not this fix).
- **Inconclusive ≠ mis-voted.** When votes split genuinely (not just reset artefacts), the box designation decides. That is the intended semantics — the box is pinned official evidence — and the downstream final/period checks bound the risk.
- **Unchanged.** `derive_home` thresholds and vote logic; every hard check; all pinned builds on disk; canonical eligibility (ADR-0022) and the #490 playoff verdicts.
