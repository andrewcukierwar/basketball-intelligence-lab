# Agent run: revision-4 adapter and staged registration (#191)

- **Date:** 2026-11-29
- **Status:** Registered (`a0070cf`). Stage R waits for the first 2026–27 archive commit.
- **Related issues:** #191, #133, #166, #167, #169
- **Branch / PR:** `claude/issue-191-r4-adapter` (PR #207, squash-merged as `a0070cf`); `claude/issue-191-r4-admission` (sign-off record)

## Objective and authorized scope

The maintainer's 2026-11-29 decisions on #191:

- Use `v3heavefb` as the candidate, with game-level provenance and the `no_livedata` stratum.
- Classify the Bench foul, and look for general fixes for blank jump balls and the unsupported reorder, with no game-specific hacks.
- Keep the 97% floor and every other requirement.
- Capture 2026–27 locally at no cost, after registering.
- Design staged qualification, so that regular-season acceptance does not wait for the 2027 playoffs.

## Work completed

- **`v3r4` source (`pilot_v3_r4.py`).** `v3heavefb` plus:
  - bench technicals;
  - rule D3 for blank jump balls in fallback games;
  - a last-resort liveData-clock retry for `unsupported_reorder`;
  - per-game provenance strata.

  `--game-ids-file` builds a registered cohort. `_CONDITIONAL_REVISIONS` lets a conditional season use a later provider revision.
- **Scripts.**
  - `scripts/v3_r4_cohort.py`: the mechanical cohort rule.
  - `scripts/v3_r4_verdict.py`: staged verdicts with revision-3 limits.
  - `v3_semantic_flopping.py --subtype Bench`.
- **Decision and protocol.** ADR-0047 and the [revision-4 protocol](../research/v3-event-path-protocol-r4.md).
- **Tracker.** #191 is set to in progress. #169 has a coordination comment: Codex leads it, and Claude Code stays off its files.

## Key decisions and discoveries

- **The Bench foul.** It is a team non-unsportsmanlike technical. V2 codes it as foul action 33, which pbpstats does not classify, the same as flopping. It occurs in all three development seasons: five in total, which revision 2 had quarantined.
- **Blank jump balls.**
  - Only the recovering team matters for possessions. The frozen rebuild already writes the V2 tipped-out-of-bounds form when liveData has no recoverer.
  - The next later field-goal attempt identifies that team: 4,813 jump balls agree with liveData's recoverer and 2 disagree.
  - Turnovers and same-clock shots do not identify it reliably.
- **Reorders.**
  - **Recovered.** The 2025–26 case is a V3 clock error that liveData corrects.
  - **Not recovered.** The 2023–24 case is a rebound and instant-replay order problem, which the retry does not address.
- **2025–26 admission (protocol §5, ADR-0047).** Approved by the maintainer on 2026-11-29, after the registration merge (`a0070cf`) and before any Stage R input existed. If Stage R passes, the 2025–26 regular season is rebuilt with the accepted adapter, with `development_exposed` provenance, for #166. It admits only passing games from the 1,215-game cohort and needs every R1–R8 limit.
- **Independent review (Sonnet subagent, medium effort).** No code blockers. Two policy items were fixed: the 2025–26 admission was marked pending sign-off (later approved, above), and the §6 batch gates now match every stage limit. Nits fixed: the jump-ball error order, the retry wording, the stale help texts, the pin-commit review rule and the tests.

## Verification performed

| Check | Result |
| --- | --- |
| `pytest -q`, ruff, ruff format, mypy (strict) | 612 passed, 3 skipped after merging main; ruff, format and mypy clean |
| `v3r4` vs prior builds, games accepted by both | Identical on 1,301, 1,283 and 1,300 games (2023–26) |
| Bench games vs canonical V2 (2023–25) | 4 of 4 identical possession offense and stint lineups |
| D3 fallback rebuild vs liveData builds | 1,141 / 1,141 and 1,130 / 1,130 identical (event, possession, stint) |
| `pilot check` on the `v3r4` builds | 27 of 27 in all three seasons |
| Staged rehearsal on 2025–26 (development) | Regular stage PASS: 1,205 / 1,215. Playoff stage PASS: 84 / 85 |

Every development output is in the session scratchpad, built with the placeholder commit.

## Blockers and next actions

- **Merge.** Independent review done (two passes). The squash merge of the registration pull request is the registration commit.
- **Stage R.** It waits for a `shufinskiy/nba_data` commit with 2026–27 NBA files. None existed on 2026-11-29; the latest commit was 2026-11-06, WNBA only.
  - Then: download and hash the archive, box logs and corroboration files, run the cohort script, make the pin commit, and run §4.
  - Direct NBA capture is not used. A request with browser headers was blocked in this session, and the protocol does not rely on it.
- **After Stage R passes.** Work moves to #166 and #167.
