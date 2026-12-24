# Tip-off forecasts with announced starting fives (#915)

**Evidence: Experimental**, on exposed seasons through 2024-25. Nothing here is installed. It needs the maintainer's approval.

## Why

At T−30 the model guesses who starts. Teams announce it 15–30 minutes before tip. In the [M14 forensics](m14-forensics.md), using the five who did start cut game RMSE by 0.019 points [0.009, 0.031] over 2018-19 to 2024-25. Of the leaks a feed could fix, this was the largest. The box score's starters stand in for the announced five. A late change would differ, so the real gain is probably smaller (**Inferred**). In the [locked 2025-26 test](jalen-v2.md) the same step was worth 0.020 on top of v2 [−0.004, 0.044]. It has not been scored there on v1, the model this would run with.

## What was built

1. `python -m bil.data.tipoff_lineups --config FILE --lineups FOLDER` asks cdn.nba.com for the box score of each of today's games that tips within an hour. It writes `FOLDER/<day>.json` and keeps every raw answer that came before tip. Each look replaces the last, so a withdrawn five is not carried over. **Only the maintainer runs it** (ADR-0051).
2. `python -m bil.live.tipoff --config FILE --lineups FOLDER` asks no web site for anything. It puts the fives on the newest finished pass and writes `OUTPUT/tipoff/<day>/<game>-<time>-<digest>.json` with the T−30 and tip-off forecasts side by side. The digest covers the model, the pass and the fives, and a game gets another receipt whenever they differ from its newest one. **Score only the last receipt before tip**, by `made_utc`.

The T−30 forecast stays the official one, and its files are never touched. A game gets a tip-off forecast only if:

- it is before its tip and at most 60 minutes away
- the lineups were seen in the last 20 minutes, checked again just before the receipt is published
- both teams have exactly five different starters

The minutes rule is `bil.models.starting_fives`. The odds that a regular starter left off the five still plays are learned from earlier games only, since 2017-18.

## What was checked

- Offline tests cover each command's parts with stand-in models and web answers. One checks that the forecast step accepts the collector's file. No test runs both commands end to end.
- The odds are learned from the first five on the floor. These matched the recorded starters on all 2,410 team-games in the 2024-25 possession panel (1,205 of the season's 1,230 games). That was a one-off local check.
- A dry run on the real pass of 2026-12-23, with **made-up lineups** and a scratch output, took 14 seconds. It wrote 8 receipts and skipped 7 games as too early. It tested the plumbing, not accuracy, and its output is not archived in the repository.

## What is not known

- No live answer has been captured. That the NBA file marks starters before tip, and how early, is **Inferred**. The first runs must confirm it. If it doesn't, any source that writes the same small file will do. **ESPN's game summary is no such source:** the pregame job (#170) asked it every ten minutes from December 15 to 23, for 72 games, and it listed no starter before any tip.
- It works with every model the live runner can refresh, but not `v10`.

## To turn it on (maintainer)

Run the two commands one after the other every five minutes from 60 minutes before the first tip. Compare the receipts' two forecasts after a few weeks before showing the later one on the site.
