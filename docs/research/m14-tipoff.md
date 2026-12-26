# Tip-off forecasts with announced starting fives (#915)

**Evidence: Experimental**, on exposed seasons through 2024-25. The maintainer approved the job on 2026-12-25 (ADR-0134).

## Why

At T−30 the model guesses who starts. Teams announce it 15–30 minutes before tip. In the [M14 forensics](m14-forensics.md), using the five who did start cut game RMSE by 0.019 points [0.009, 0.031] over 2018-19 to 2024-25. Of the leaks a feed could fix, this was the largest. The box score's starters stand in for the announced five. A late change would differ, so the real gain is probably smaller (**Inferred**). In the [locked 2025-26 test](jalen-v2.md) the same step was worth 0.020 on top of v2 [−0.004, 0.044]. It has not been scored there on v1, the model this would run with.

## What was built

1. `python -m bil.data.tipoff_lineups --config FILE --lineups FOLDER` asks cdn.nba.com for the box score of each of today's games that tips within an hour. It writes `FOLDER/<day>.json` and keeps every raw answer that came before tip. Each look replaces the last, so a withdrawn five is not carried over. **Only the maintainer runs it** (ADR-0051).
2. `python -m bil.live.tipoff --config FILE --lineups FOLDER` asks no web site for anything. It puts the fives (and any saved inactive lists) on the newest finished pass and writes `OUTPUT/tipoff/<day>/<game>-<time>-<digest>.json` with the T−30 and tip-off forecasts side by side. The digest covers the model, the pass, the fives and the inactive list, and a game gets another receipt whenever they differ from its newest one. **Score only the last receipt before tip**, by `made_utc`.

The T−30 forecast stays the official one, and its files are never touched. A game gets a tip-off forecast only if:

- it is before its tip and at most 60 minutes away
- the lineups were seen in the last 20 minutes, checked again just before the receipt is published
- both teams have exactly five different starters

The minutes rule is `bil.models.starting_fives`. The odds that a regular starter left off the five still plays are learned from earlier games only, since 2017-18.

## What was checked

- Offline tests cover each command's parts with stand-in models and web answers. One checks that the forecast step accepts the collector's file. `tests/test_tipoff_job.py` tests how the job asks, stops and signs.
- The odds are learned from the first five on the floor. These matched the recorded starters on all 2,410 team-games in the 2024-25 possession panel (1,205 of the season's 1,230 games). That was a one-off local check.
- A dry run on the real pass of 2026-12-23, with **made-up lineups** and a scratch output, took 14 seconds. It wrote 8 receipts and skipped 7 games as too early. It tested the plumbing, not accuracy, and its output is not archived in the repository.
- On 2026-12-25 the whole job ran on that day's pass with a **pretend host, made-up lineups** and a scratch output: 13.5 seconds and 1.8 GB for one game.

## What is not known

- The daily lineups file answered on 2026-12-25, but only games under way had confirmed fives then. That fives can be seen before tip, and how early, is still **Inferred**. The first runs must confirm it. If they don't, any source that writes the same small file will do. **ESPN's game summary is no such source:** the pregame job (#170) asked it every ten minutes from December 15 to 23, for 72 games, and it listed no starter before any tip.
- It works with every model the live runner can refresh, but not `v10`.

## The job (#932)

`scripts/tipoff_job.py` looks every five minutes, but asks nobody unless a game tips within the hour. Since 2026-12-25 it reads the NBA's daily lineups file (ADR-0138), because cdn.nba.com refused it. It takes a game's fives once both teams' lineups are "Confirmed", and keeps the inactive players beside them. Each new receipt's SHA-256 is signed by an outside service before tip (`.tsr` beside the receipt). A receipt without a signature from before tip must not be scored. It uses the live runner's own code and environment, so reinstalling the runner updates it too.

### Pre-tip official inactive lists (#932, Experimental / Inferred live)

Conditioning `Fives.minutes` to set officially inactive non-starters to 0 minutes before renormalizing to 240 team minutes (zero tuned parameters) was evaluated in a one-off local run on JALEN v1 (`joint_context`) using `#670`'s `inactive_list` records as a **retrospective postgame stand-in** (like box-score starters for `Fives`; `#670` is postgame evidence and must never be treated as a pregame capture, late pre-tip status changes would differ, and `2024-25` and `2025-26` have known missing inactive captures — so live gain remains **Inferred**):

- **Design seasons (`2018-19`–`2024-25`, N = 8,284, one-off local run):** team minutes L1/2 error fell from `34.646` to `33.659` min (`-0.987` min; `1.955` min of projected minutes on inactive players removed); margin RMSE improved by `-0.00768` (`95% CI [-0.01458, -0.00122]`, from `13.19066` to `13.18298`), MAE by `-0.00396`, win log-loss by `-0.00050`, and Brier by `-0.00020`.
- **Previously exposed `2025-26` (already opened in `jalen-v2.md`, N = 1,225, one-off local run):** team minutes L1/2 error fell from `33.719` to `33.139` min (`-0.580` min; `1.051` min of inactive mass removed), margin MAE fell by `-0.00669`, win log-loss by `-0.00018`, and Brier by `-0.00009`, while margin RMSE did **not** improve (`+0.00078`, `95% CI [-0.01206, +0.01559]`, spanning zero).

`bil.models.starting_fives.Fives.minutes` and `bil.live.tipoff` now apply the saved `inactive` list alongside confirmed starting fives, record `inactive` in each tip-off receipt, and include it in the receipt digest so late inactive updates trigger a new signed pre-tip receipt. Live production picks this up once the maintainer reinstalls the live runner.

Requests go through `bil.data.local_capture.PoliteClient` using the repository's shared headers (ADR-0051). A missing or failed answer clears stale fives for that look and is retried on the next five-minute tick rather than locking out the job.

```sh
scripts/install_ops_launchd.sh tipoff --runner "$HOME/Library/Application Support/Basketball Intelligence Lab/live-865"  # add --install
```

Compare the receipts' two forecasts after a few weeks before showing the later one on the site.
