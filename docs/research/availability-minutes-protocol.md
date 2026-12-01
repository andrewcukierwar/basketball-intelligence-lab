# Availability-aware pregame minutes benchmark

Proposed registration for [#170](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/170). Test one availability adjustment using the existing [#55](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/55) report and schedule receipts. Hold outcomes and ratings fixed across both arms. At design time, the authorized local archive contains one captured report date. A prospective benchmark starts only after the exact inputs, candidate and fresh schedule cohort have been pinned and independently reviewed.

## Inputs, cutoff and coverage

- Use NBA-attributed private inputs under the project source ledger. Require a valid receipt for the exact PDF bytes, known capture and publication times, a matching schedule snapshot and a verified official game/team/player crosswalk. The local collector pins a game crosswalk and the report PDF. A candidate player-status parser still needs to retain per-row provenance and pass a comparison on exposed development reports. Quality-check a whole team submission, including explicit “not yet submitted” and malformed or ambiguous rows, before interpreting absent player entries.
- Declare forecast origin at scheduled tip minus 30 minutes using the schedule visible at that cutoff. Use the last valid report known by that origin and freeze one forecast no later than scheduled tip minus 25 minutes. Require its PDF publication and capture to be less than 24 hours old, and the exact schedule and player/team mapping to be available by the same cutoff. Reject reports for stale schedule revisions, including postponed and moved games without an unambiguous replacement keyed to the official game ID. The scorer must independently verify origin ≤ generation ≤ freeze < actual tip, and confirm the receipt meets the registered scheduled-tip freeze deadline. Late or missing freeze receipts are coverage failures even when the game tipped later. If actual tip, report, or a required crosswalk is missing, record the particular reason against the full expected denominator.
- Resolve each report player only against the eligible roster for that reported team. For player-name comparison, preserve the printed name components and their order, fold Unicode combining marks, and remove PDF-inserted spaces adjacent to a literal hyphen. Multiple roster players with the same comparison key or multiple report rows resolving to one player trigger the existing whole-team fallback. The normalization cannot add membership, provide a missing player ID, or substitute for evidence of a compound-name reversal or other spelling change.
- Preserve #39's existing same-season last-ten-team-games lookback and previous-season fallback. Read only earlier official played dates with as-of availability evidence. Resolve roster/team revisions independently at each cutoff. Accept an eligible player on the last evidenced team until a verified transaction changes it. Missing box lines alone do not establish departure. A known trade removes the player from the old team; the new team seeds him from prior earlier minutes on his previous team where the history can be resolved. A rookie or new signing without an earlier minute history starts at zero in this first candidate and counts in the cold-player coverage report. No realized lineup or minutes can establish pregame membership.

## Fixed comparator and adjustment

Baseline is #39's last-ten-earlier-games forecast with the registered roster eligibility, including the same trades, cold-seed policy and previous-season fallback. Also reproduce the untouched #39 baseline on eligible historical development data as a lineage check. The comparison between the two prospective arms changes only injury-report weights. For a usable team submission, use this fixed mapping.

| Report status | Multiplier |
| --- | ---: |
| Available or player unlisted in a verified complete team submission | 1.00 |
| Probable | 0.85 |
| Questionable | 0.50 |
| Doubtful | 0.25 |
| Out | 0.00 |

These values define the one candidate as a rule, with no fitted injury probabilities. Conflicting or unrecognized statuses for a roster player, missing team submission, stale report or ambiguous crosswalk trigger the matched baseline for that team and a logged coverage failure. When eligible positive weights remain, renormalize to 240 regulation team minutes in both arms. An all-zero adjusted projection also falls back and is reported. Without a usable as-of roster or positive baseline weight, mark both arms unavailable and count the game against the scheduled denominator. Keep the same independently pinned ratings, cold rating priors, home effect, calibration and win-probability mapping in both arms. Drop any adjustment learned after the forecast exists. Late scratches and returns are outcomes and may be categorized after scoring. Oracle minutes use observed minutes normalized to 240, and are a separate diagnostic only.

## Prospective registration and scoring

Before selecting a new denominator, test the parser, roster transitions, earlier-cutoff filtering, immutable publication and exact baseline parity on public development or synthetic cases. Require a separate scorer, an independently timestamped schedule denominator and predictions before outcomes. Register eight consecutive NBA game weeks with at least 200 expected regular-season games and pin the first and last date and included game IDs. The schedule determines the denominator regardless of capture coverage. A scorer may honor only the predeclared schedule correction rules. Keep #44's existing box-only capture independent. Run only within authorized private capture and retention scope.

Primary outcome is player-minute MAE aggregated first per team-game and then over matched games. The scorer counts predicted roster players who did not play as zero and actual participants omitted by the prediction as zero predicted, using the union of the two forecasts and the scorer's official participating player IDs for a common denominator. The scorer uses regulation-normalized actual minutes for comparability across overtime. Report total minute mass and the fractions assigned to actual participants, missed late scratches, coverage and fallback by team, week, status, trade/cold cohort and injury burden. All games with both team receipts and an eligible baseline remain in an intention-to-forecast comparison, including candidate fallback. Show the fully availability-covered games as a separate diagnostic and report misses over the full scheduled denominator.

Secondary outcomes are paired team margin RMSE and game win log loss. Report all three deltas with paired week-block bootstrap intervals (10,000 resamples, seed 170, reusing sampled weeks across arms), and paired game-cluster intervals as sensitivity. Require at least 90% of the expected games with both teams' usable availability inputs and no fewer than eight nonempty weeks for the primary decision. Recommend the candidate only if the 95% week-block interval for its minute-MAE difference is below zero and neither team metric has a positive point-estimate difference. The team outcomes remain secondary and the point-estimate safeguard is a conservative decision rule. If coverage or precision is inadequate, keep the baseline and report the unavailable or inconclusive result.

## Readiness

The checked #55 capture directory contains one timestamped report snapshot with an accompanying schedule crosswalk. Player-status parsing and an eligible pregame team/player crosswalk are prerequisite implementation. The reported work inspected capture metadata and collector interfaces only. No future denominator was selected and no realized outcomes or forecast scores were inspected.

### First census compatibility check, 2026-12-01

This input-only check used four already captured #55 schedule dates and the first two #256 roster census receipts. It verified the archived schedule and team-map SHA-256 digests, parsed and checked the pinned PDF and crosswalk from each of 43 #55 snapshots, and applied the proposed tip-minus-30-minute clock with the report's exact schedule revision. The denominator includes every regular-season game on the four captured schedule dates. It is a development denominator for input coverage only.

| Eastern game date | Scheduled | Timely report | Census known at cutoff | Both teams usable with the transaction ledger |
| --- | ---: | ---: | ---: | ---: |
| 2026-11-27 | 11 | 4 | 0 | 0 |
| 2026-11-28 | 5 | 5 | 0 | 0 |
| 2026-11-29 | 10 | 10 | 0 | 0 |
| 2026-11-30 | 7 | 7 | 7 | 0 |
| Total | 33 | 26 | 7 | 0 |

Both rosters began with 26 complete teams. Combining each with the exact pinned #217 movement ledger left zero complete teams. The later census still had 69 unknown players after correcting historical supersession, including unresolved older transactions whose destinations exclude otherwise complete teams. A later clean movement can retire an earlier block only when it was known by the forecast origin and agrees with the census. All visible movement source digests and the census receipt digest now travel with the roster provenance, including when an input causes a player to be excluded.

The check opened no outcomes and produced no pregame forecast receipt. A single movement capture gives no independent evidence of transactions after its retrieval. The eight-week prospective benchmark still needs a roster and transaction path whose completeness survives the prescribed joins and a separately pinned schedule cohort. #240 remains dependent on it.
