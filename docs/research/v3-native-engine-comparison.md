# V3-native possession engines compared with BIL's V3 adapter

[#133](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/133), 2026-11-28. Development evidence on already exposed games (Experimental). It informs whether to adapt a V3-native engine instead of translating V3 into the legacy V2 schema. No 2025–26 value was read. No model rows, labels or EPM were used.

## Implementations and licenses

All four are ordinary public GitHub repositories. Licenses were checked in each repository's files and with the GitHub license API before any reuse decision.

| Project, inspected commit | License | What it is | Can its code be reused? |
| --- | --- | --- | --- |
| [deep_rapm](https://github.com/aaronjdanielson/deep_rapm) `0d9ac55` | MIT | Main data from pbpstats (data.nba). From 2025–26, a fallback PlayByPlayV3 state machine. Lineups come from NBA GameRotation, else from substitutions plus box rosters | Yes, with its notice |
| [nba-lineup-model](https://github.com/EvanZ/nba-lineup-model) `e565f77` | None published | Full engine on CDN liveData: event normalization, lineup batches, possessions, and lineup segments within possessions | No. Ideas only, unless the author adds a license |
| [nba_data](https://github.com/llimllib/nba_data) `1b05746` | None published | Bill Mill's data pipeline: rotations, `game_events`, team `poss` counts. It has no lineup-possession engine | No. Its published data is already used as corroboration (#160, #174, ADR-0044) |
| [hoopR](https://github.com/sportsdataverse/hoopR) `1cf240e` | MIT (R) | API wrappers. On-court players come from GameRotation for V3 and from substitution inference for V2. It has no possession segmentation | Not as an engine. Its lineup source is the GameRotation data that C1 already uses |

## Method

Both runnable engines were run offline on BIL's archived inputs. They never called a network fetch.

- **deep_rapm.** `parse_possessions` was run on the pinned `nbastatsv3` archives with Bill Mill rotations. One line was added in memory to record the offense at each action. Run it with `scripts/compare_deep_rapm.py`.
  - Its `accepted_only` summary gives the possession, points and self-correction figures below. Its top-level fields give ownership.
  - The 2017–18 rows use all games, split by `bil_accepted_game`.
- **nba-lineup-model.** `reconstruct_game_payloads` was run on the pinned `cdnnba` liveData archive. The boxscore payload was synthesized: starters from Bill Mill rotations, the roster from the pinned player logs. The harness stays in private scratch because the project is unlicensed.
- **Not reproducible from the repository.** These figures came from private scratch harnesses, kept out of the repository because they are ad hoc. They are reproducible only by re-running the steps described here:
  - the Bentes adjudication (68 of 68);
  - the deep_rapm flop-game and technical-free-throw counts;
  - every nba-lineup-model figure.
- **References.**
  - **BIL builds:** the revision-2 V3 builds `issue-133-v2`, and the #99 V2 build `issue-99-order-repair-v2-c` for 2017–18.
  - **NBA count:** team `poss` from the pinned NBA.com team logs.
  - **Disagreements:** adjudicated with Bentes `pbp`.

## Results

| 2023–24 regular season, BIL-accepted games | BIL V3 adapter | deep_rapm | nba-lineup-model |
| --- | ---: | ---: | ---: |
| Possessions vs the NBA's count (243,284; 242,904 on the 1,218 games nba-lineup-model ran) | 243,337 (+0.02%) | 246,564 (+1.35%) | 240,347 (−1.05%) |
| Games with exact team points | All, a hard check | 797 / 1,220 | 1,218 / 1,218 |
| Decisive-event ownership agreement with BIL | — | 99.970% (76 disagree) | 99.9996% (1 disagree) |
| Adjudicated by Bentes | — | BIL in 68 of 68 matched | One replay-overturned foul; Bentes has no row |
| Event lineups agree with BIL (10 of 10 players) | — | Rotation lineup at possession start | 99.987% |
| Crashes or rejected games | 0 | 0 | 2 |
| Silent repairs | None; quarantine | 3,951 ownership self-corrections | Reorders, clamps, reconcile fallback |

- **2024–25 replication (deep_rapm).** Ownership agreement was 99.976%, with 59 disagreements. Again nearly all were team turnovers (`teamId` 0) it misassigns or leaves without an owner. Points were exact in 883 of 1,199 games, and the count ran +1.4% over the NBA's.
- **2017–18 (deep_rapm; nba-lineup-model cannot run without liveData).**
  - In the 1,067 regular-season games the #99 build accepted, ownership agreement was 99.964%.
  - In the 163 regular-season games that build quarantines, deep_rapm's team points match the official finals in 119. Its per-game checks are limited to that. It has no period-score, minute or plus-minus check, and it accepts a game when half its possessions have a lineup.

**Families.**
- **Flopping technicals.**
  - BIL's adapter passes the semantic test (r3 protocol §2).
  - nba-lineup-model retains possession after all 78 flops. It leaves 18 unattached to any possession.
  - deep_rapm treats technical free throws as possession-neutral, as the rule requires. But it credits points only to the offense, so it loses the flop point: points are exact in 23 of 73 flop games. Its total points gap, 600, is about half the season's 1,200 made technical free throws. That fits defense-side technical points being dropped (Inferred).
- **Same-clock substitutions at free throws.** nba-lineup-model's lineups agree with BIL on 22,265 of 22,269 such free throws.
- **Period starters.**
  - Neither external engine infers starters: one carries the lineup across the break, the other uses rotation intervals.
  - Against Bill Mill, starters match 1,217/1,215/1,218/66 of 1,218 games, by period 2/3/4/OT, for nba-lineup-model. BIL matches 1,217/1,217/1,218/66.
- **Scoreless possession ownership.** Team turnovers and jump balls are where deep_rapm's heuristic fails. nba-lineup-model's one disagreement is a replay-reversed offensive foul.

## Assessment

- **No replacement.** Neither engine is preferable to BIL's adapter on this evidence (Inferred).
  - BIL matches the NBA's own possession count more closely than either engine.
  - BIL wins every adjudicable ownership disagreement.
  - BIL enforces hard reconciliation with quarantine instead of silent repair, and has an explicit unassigned-points ledger.
  - The translation layer is not the weak link. On 2023–25 the adapter matches canonical V2 quality on C1 and C2 (r3 protocol §2).
- **nba-lineup-model is the strongest corroborator.** It is a separately designed engine that reads a different feed (liveData, not V3). It agrees with BIL to within 1 ownership event and 32 lineups across about 249,000 decisive events. Its possession segments map directly onto BIL's stint-split possessions.
  - Without a license, its code cannot be reused. Even reporting it as a registered corroborator should follow a license clarification from the author.
- **deep_rapm is MIT, but its heuristics are not adoptable.**
  - Its team-turnover and technical-points handling, its 50% game acceptance and its possession-start lineup attribution all conflict with BIL's contracts.
  - Ideas worth keeping: tallying the score from scoring events rather than `scoreHome`/`scoreAway`, and matching "MISS" as a whole word (player Missi).
- **2017–18 (#163).** The V3-only approach is the most useful lead.
  - BIL's adapter needs liveData, which the archive lacks before 2020–21. deep_rapm shows that V3 actions plus GameRotation can reconcile team points in most quarantined 2017–18 games.
  - A registered #163 experiment could add a no-liveData V3 path, with rotation-based period starters, under BIL's unchanged hard checks. It would reuse BIL's adapter rules and only MIT ideas.
- **2025–26 (#133 r3).** Proceed with the frozen revision-2 adapter as registered. This comparison changes no r3 limit.

## Residual risk

- **Shared lineage.** Every engine and adjudicator here reads NBA feeds, so agreement cannot catch upstream NBA errors (ADR-0044 T2).
- **Synthesized boxscore.** nba-lineup-model's boxscore payload was synthesized. Its starters come from the same rotations used to check period starters, so its game-start lineups are not independent of Bill Mill.
