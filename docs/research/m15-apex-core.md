# M15 · APEX core: joint rating engine, head bundle and the EPM gap (#1031–#1035)

**Nothing is adopted. The maintainer put the head bundle on hold on December 29, and work moved to [#1038](m15-skills-challenger-plan.md).** Evidence: **Experimental**, on exposed seasons. Plans were posted on the issues before the first fits. Choices were made jointly with an independent reviewer (Gemini Neon) under ADR-0145. EPM and market lines appear only in the last section, which describes finished forecasts and chose nothing.

Differences are the new version less today's APEX, so negative is better. Brackets are 95% intervals from redrawing whole weeks. The limits for the upper ends are +0.02 margin RMSE, +0.05 total RMSE and +0.001 log loss.

## Decisions

| Candidate | Margin RMSE | Total RMSE | Log loss | Joint decision |
|---|---|---|---|---|
| **Head bundle, 2021–24** (3,690 games) | −0.0014 [−0.0141, +0.0110] | −0.050 [−0.080, −0.021] | +0.0002 [−0.0005, +0.0008] | Passed; on hold by the maintainer |
| Same bundle, 2024–26, one look (2,460 games) | −0.0117 [−0.0207, −0.0029] | −0.051 [−0.102, −0.002] | 0.0000 [−0.0006, +0.0006] | Passes |
| Engine with position and matchup inputs | −0.0118 [−0.0337, +0.0118] | +0.027 [−0.024, +0.084] | −0.0004 [−0.0016, +0.0010] | Hold: fails total and log loss |
| The same with the head bundle | −0.0129 [−0.0377, +0.0124] | −0.028 [−0.086, +0.037] | −0.0002 [−0.0016, +0.0012] | Hold: fails log loss |
| Engine without plus-minus inputs | −0.0006 [−0.0244, +0.0235] | +0.026 [−0.022, +0.079] | +0.0007 [−0.0006, +0.0020] | Drop |
| The same, games trusted less (noise × 1.25) | +0.0008 [−0.0244, +0.0266] | +0.028 [−0.021, +0.081] | +0.0008 [−0.0007, +0.0022] | Drop |

2024–26 is a description, not an independent test: APEX was developed with those seasons visible. In its 169 playoff games margin changed by −0.036 [−0.078, +0.002] and total by +0.075 [−0.008, +0.174].

## The head bundle (#1033, #1034)

The bundle is the one of [#1006](m15-context-bundle.md) (monthly refits, schedule, incentives, referees) with two additions:

- **A recent home edge.** The mean of earlier misses at home, fading by half in two years and shrunk with 200 games. It enters the head with a starting weight of one. The home bias falls from +0.35 to +0.10 points in 2021–24 and from +0.54 to +0.39 in 2024–26, so part of it remains.
- **Lineup usage.** The minutes-weighted shot and turnover share of the expected lineup. It moves totals by about 0.5–0.8 points in a typical case.

All weights kept their sign. What was tested and left out or kept:

- **The nine matchup terms stay.** Dropping them alone changes nothing (−0.0003 [−0.0061, +0.0053]), but the bundle without them reaches the log-loss limit (+0.0010) and misses it. We had first agreed to drop them and reversed that when the bundle was scored. The limit was not moved.
- **The pressure terms stay.** Without them margin RMSE rises by 0.0215 [+0.0002, +0.0422].
- **The 2026 draft class** was already live (#1027). It changed none of 1,466,992 earlier ratings. On 477 games of 2026–27 the rebuilt forecasts score 14.218 against 14.211, so it recovers nothing measurable yet.
- **Stars who are out (#1034).** APEX shows no systematic miss: −0.03 ± 0.08 points per ten star minutes. Real minutes in place of T−30 minutes would change margin RMSE by −0.037 [−0.094, +0.018]. Terms for absent creators, absent rim protectors and returning players gained nothing, and a learned minutes cascade made minutes worse by 0.36 per team.

## The rating engine (#1031, #1032)

**Diagnosis on 1.6 million possessions, 2017–24.** Ratings were somewhat too wide: a point of rating was worth 0.95 ± 0.02 on offense and 0.87 ± 0.02 on defense. Bigs were **not** overrated on defense against real points: a lineup with one more big allowed 0.37 ± 0.16 *fewer* points per 100 than its ratings said. The big-versus-guard tilt against EPM is therefore no reason to recenter positions, and that arm was dropped.

**Designs.** `m15_engine_lab.py` copies the engine in weekly steps and scores real points. About 50 designs were tried, chosen on 2017–18 to 2020–21 and checked on 2021–22 to 2023–24. Learning all inputs together, with older seasons fading, beat today's chain of five stages by 0.6–1.0 squared points, where today's engine explains 33.4. Looser penalties helped and a tighter defensive penalty did not. Curved inputs (192 hinges) added at most 0.1.

**Games.** Three finalists were replayed in the full daily engine. The slopes became 0.99 and 0.93–0.97, but games hardly moved, as the table shows. Even the best engine changes forecasts by only 0.77 points RMS. Winning 0.31 RMSE would take changes of about 2.8 points RMS, all aimed perfectly.

- The matchup engine was added as a finalist after its 2021–24 lab score was known, so those seasons are not a clean check for it.
- The daily matchup inputs of #1031 were tested only inside that engine. Hustle and shot-clock inputs were not refreshed here.

## The EPM gap in 2026–27

**Corrected on December 29.** The first version called the cause of this season's gap unknown, listed late information on EPM's site as a possible cause, and proposed saving its forecasts before tip-off. It overlooked two facts already in this repository. That proposal is withdrawn.

EPM's own archived forecasts against APEX, regular season. Diagnostic only (ADR-0001, ADR-0084).

| Season | Games | APEX | EPM | Close | APEX less EPM | EPM less close |
|---|---:|---:|---:|---:|---|---|
| 2024–25 | 1,225 | 13.373 | 13.657 | 13.509 | −0.284 [−0.420, −0.146] | +0.149 [−0.014, +0.306] |
| 2025–26 | 1,225 | 13.899 | 14.071 | 13.898 | −0.172 [−0.385, +0.019] | +0.173 [+0.030, +0.317] |
| 2026–27 to December 27 | 477 | 14.211 | 13.920 | 14.109 | +0.291 [+0.103, +0.466] | −0.189 [−0.397, −0.003] |

- **The seasons compare different things.** 2026–27 is the first live season of EPM's remodeled game prediction ([methodology](epm-methodology.md), **Documented**). The two earlier seasons set the old EPM against an APEX developed with those seasons visible ([APEX](apex-m16.md)). They are no evidence that APEX's design is as good as today's EPM.
- **Minutes actually played were already ruled out** as an input of EPM's displayed forecasts: weight −0.002 ± 0.059 beyond the close, and 171 of 171 archived forecasts unchanged ([JALEN v4](jalen-v4-results.md)).
- **Working explanation (Inferred):** the remodel gave EPM two things that APEX and JALEN lack, skills estimated stat by stat and ratings conditioned on tonight's players. #1038 builds both and tests them on game results.
- **What this study does and does not show.** Changes inside APEX's present filter and head stop at about 0.01 RMSE. That says nothing about another architecture. The one usage term tested here is not the player-level conditioning that #1034 asks for.
- **In-season tracking can be used live.** The plan on #1031 said that it could not. The public GitHub mirror has per-game tracking, hustle and matchups for 482 games of 2026–27.

## Limits

- Referee crews need a morning source before the bundle can run live.
- The home edge learns from the yearly head's misses. A live version should learn from its own.
- A replay that stops early must keep every birth date. A first version lost those of players whom the age table lists late (Victor Wembanyama among them), which moved ratings by up to 0.95. All replays were repeated, and the baseline then equaled the existing ratings in all 1,184,674 rows. The weekly sums of the lab still have this flaw from 2021–22 on, for every design alike.

```sh
.venv/bin/python scripts/m15_head_bundle.py BUNDLE CREWS PICKS OUT.json          # 2021-24, decides
.venv/bin/python scripts/m15_head_bundle.py BUNDLE CREWS PICKS OUT.json 2026     # the one later look
.venv/bin/python scripts/m15_prior_sums.py BUNDLE SUMS 2024
.venv/bin/python scripts/m15_engine_lab.py SUMS OUT.json [DESIGN ...]
.venv/bin/python scripts/m15_rating_arms.py BUNDLE BASE base 2024                # about 40 minutes
.venv/bin/python scripts/m15_joint_replay.py BUNDLE REPLAY asym_pos_matchup 2024 # about 40 minutes
.venv/bin/python scripts/m15_rating_score.py BUNDLE OUT.json 2024 base=BASE new=REPLAY
.venv/bin/python scripts/m15_epm_gap.py FORECASTS.csv
```
