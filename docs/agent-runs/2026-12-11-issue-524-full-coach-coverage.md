# Agent run: #524 full coaching-appointment coverage (agent swarm)

- **Date:** 2026-12-11
- **Status:** Completed (awaiting independent review / PR)
- **Related issues:** #524
- **Branch / commit / PR:** `claude/issue-524-full-coach-coverage`

## Objective and authorized scope

Raise #524 coverage from the 14-team pilot (18.2% of historical team-games)
toward the acceptance criterion of 100% head-coach coverage for 2004–26,
then rerun the rebuild and the pre-2023 diagnostic. The user asked for a
large free OpenCode Ember swarm, 20–30 agents at a time.

## Work completed

- **Research.** 30 Ember researcher agents, one per franchise, each produced
  a fully cited timeline. Every citation was fetched in-session and carries a
  verbatim quote. `nba.com`, Sports Reference and Wikipedia were forbidden as
  citations.
- **Verification.** 30 Ember verifier agents in fresh contexts re-fetched
  citations, re-derived dates, flags and identities, and searched for
  missing coaches and absences.
  - 16 of 30 drafts failed, with 23 blockers.
  - The verifiers then wrote corrected files containing only the blocker
    fixes.
  - Reviewed pilot records could only gain `excluded_dates`.
- **Same-day pass.** 7 Ember agents adjudicated 21 games left uncovered by a
  change announced on the game day.
  - Four boundaries moved by one day, each with evidence: post-game
    announcements, or same-coach promotions.
  - Two more moved on verifier evidence found outside that pass: Brooklyn's
    2022-11-09 promotion and Keefe's 2026-11-28 post-game firing.
- **Amendments.** One Ember agent added absences to reviewed records:
  Spoelstra ×2. Its Toronto edit was discarded because it changed a reviewed
  source URL.
- **Merge and build.** The lead merged everything with a script (kept
  privately with the build) that:
  - checks that reviewed records changed only by added `excluded_dates`;
  - auto-corrects `identity_season_end_year` to a matching season;
  - drops null-identity records;
  - applies the adjudicated same-day fixes;
  - runs `load_coaches`.

  The lead then rebuilt `data/processed/game-context-v3-coach-full-v3` and
  ran `scripts/game_context_coach_validate.py`.
- **Docs.** `docs/research/game-context-coach-appointments.json` now holds
  277 records. `docs/research/game-context-coaching-pilot.md` was rewritten
  with the new results, and `game-context-ledger.md` link text updated.

## Key decisions and discoveries

- **Identity matching stays same-team strict.** Five mid-season interim
  coaches have no same-team SportsDataverse row: Tomjanovich, Cooper, Corbin at
  Sacramento, Miller and Ollie. They leave 157 games null. Corbin appears
  under two coach IDs, so cross-team matching would be ambiguous.
- **Two exact-spelling fixes.** The SDV spelling "Lindsay Hunter" is used,
  because identity keys must match verbatim. Blatt's ID typo was corrected
  from 204023 to 204003.
- **Absences are a lower bound.** Web search was heavily rate-limited for
  the 30 parallel agents. That mostly hurt absence discovery, not appointment
  dates. Verifiers caught 11 missing absences.
- **No predictive signal.** Coaching terms show no pregame predictive value
  on 4,767 paired games: margin RMSE +0.007 [−0.023, +0.038], log loss
  +0.0012 [−0.0007, +0.0031].

## Verification performed

| Check | Actual result |
| --- | --- |
| `load_coaches` on the merged ledger | Pass, 277 records, 30 teams |
| Identity audit (`verify_identities` in the validation script) | Pass |
| Coverage | 56,283 / 56,684 historical (99.3%); 683 / 684 in 2026–27 |
| Non-coach columns compared with `game-context-v3-release` | Schema identical; 65,064 rows; zero multiset differences in either direction |
| Forbidden-domain scan of 781 cited URLs (including Wayback targets) | None |
| `pytest -k 'game_context or coach'` | 2 passed |

## Independent review (PR #533)

- **Reproduction reviewer (Ember, fresh context): REQUEST CHANGES.** It
  reproduced every coverage, replay and style-window number, the
  non-coach-column identity, and the reviewed-record diff, and found zero
  unexplained gaps. One blocker: the doc said 775 cited URLs; the final count
  is 781. Fixed, along with three wording minors.
- **Four random-sample spot-checkers (Ember, 80 records): no wrong coach, flag
  or game-affecting date.**
  - Citation blockers fixed: Bzdelik's source returned 503 and was swapped
    for its Wayback copy; Vandeweghe's end source didn't name him and was
    replaced with the New York Post report of June 10, 2010.
  - The Gentry evidence-bounded promotion date and the ongoing-appointment
    evidence window are now stated in the research doc.
  - Remaining minors on reviewed pilot records were left unchanged.
- **Rebuild:** `game-context-v3-coach-full-v3`. Validation is identical to v2
  apart from the ledger hash.

## Blockers and remaining risks

- The 100% AC is not met. 157 games lack identity rows, 18 are same-day
  announcements under the strict rule, and 227 are documented absences
  (coach correctly null).
- Undocumented absences remain.
- All coverage is retrospective. Prospective appointment receipts (#483) and
  a timestamp contract for same-day pre-tip announcements are still open.

## Next actions

- Decide whether to admit a second identity source for the five interim
  coaches.
- Decide on a timestamp-based rule for pre-tip same-day appointments.
- Optionally run a polite, game-recap-based absence sweep for the COVID-era
  seasons.
