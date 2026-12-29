# M15 · Plan for a pre-game news and minutes-limit recorder (#1002)

**Status: draft for the maintainer. Nothing here is built, installed or collected.** It must not delay #1038.

## Goal

Know, with proof of when, what was said before a game about how much a player will play. Then test whether it improves APEX's T−30 minutes and margins. Record format and cutoff rules exist already in `bil.data.player_news` ([note](m15-player-news.md)).

## How much it can gain

Suppose a limit takes 10 minutes from a player 4 points per 100 better than his replacement, and the projection missed all of it. The margin moves by about 0.8 points. If that happens in one game out of ten, margin RMSE falls by roughly **0.003**. That is an **Inferred** estimate, not a measurement. News on limits is worth having for minutes and for single games. It will not close the gap to EPM by itself.

## Three steps, each needing its own approval

**1. Use what is already saved. No new source, no job.**
A script reads the injury reports that existing jobs save every 15 minutes and writes bulletins for: status changes, a first game back after an absence, and the reasons the report itself gives, such as reconditioning or injury management. None of these is a minutes limit; they are marked as inferred.
First a study on the old reports, 2021–22 to 2023–24: do players in these groups play less than `minutes_v2` projects? These reports carry a published time only, so the study is diagnostic. **If the projection already gets their minutes right, stop here.**

**2. Notes typed by hand.**
A small command, `news add`, for limits the maintainer reads anywhere: player, game, stated minutes if any, exact words, source and link. It stamps the time of saving, hashes the record and never overwrites; a correction is a new record. No page is fetched. A week costs a few minutes and shows how often a limit is stated at all.

**3. A licensed feed, only if step 2 finds enough.**
X's paid API or a licensed news feed. Both need a decision on cost and terms first. X's guidelines list AI/ML training as prohibited, and RotoWire is suing over scraping, so neither may be scraped.

## Record

Player and game ids, kind (limit, return, rotation, rest), stated minutes or none, exact words, source and its rank, time published, **time saved**, hash, and what it replaces. Only what was saved before the cutoff counts. Missing is not the same as no news.

## Test, fixed before the first forecast that uses it

- **Minutes:** absolute error of the T−30 projection for players with a bulletin, with and without it, on games after the start date.
- **Margins:** the same APEX forecast with changed minutes, paired by game. At a gain of 0.003 a season cannot prove it, so the margin result is a check for harm. Under ADR-0145 this is a sensible feature, judged by non-inferiority.
- Both forecasts are sealed before tip. Neither enters the registered January 1 trial.

## Not included

No scraping, no new job, no change to the live jobs, the trial or APEX. No market data (ADR-0084) and no EPM output (ADR-0001). The record stays private under `data/`.

## Decisions for the maintainer

1. Run the step 1 study on the old reports?
2. Build the `news add` command, and would you type the notes?
3. Leave step 3 closed until step 2 has two weeks of notes?
