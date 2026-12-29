# Do players back from injury play less than projected? (#1002, step 1)

**No. If they play, they play about as much as projected. But they play more often than projected.** On 2021–22 to 2023–24, `minutes_v2` gives players on their first chance back 1.7 to 2.2 minutes too few on average, and 1.6 to 1.9 too few compared with similar players. Evidence: **Experimental**, diagnostic, because the old reports carry a published time, not a saved time. The tests were [registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1002#issuecomment-8202205125), then [changed once](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1002#issuecomment-8202275644), both before any outcome was looked at. No new source, job or forecast change.

## Result

Differences are actual less projected minutes, less the same for all other listed players of that season with a similar projection. Nobody ruled out today is included. "Overall" counts 0 minutes for those who sat.

| Group | Rows | If he played | Overall | Played, less projected chance |
|---|---:|---|---|---:|
| First chance back after 1–2 games out | 3,590 | +0.5 [+0.2, +0.7] | **+1.6 [+1.4, +1.9]** | +4 points |
| After 3–9 games | 1,782 | +0.2 [−0.1, +0.6] | **+1.8 [+1.4, +2.1]** | +7 |
| After 10 or more | 543 | +0.4 [−0.2, +1.0] | **+1.9 [+1.4, +2.5]** | +11 |
| One appearance since 3 or more out | 2,942 | +0.1 [−0.2, +0.4] | +0.5 [+0.3, +0.7] | +1 |
| Two appearances since | 2,345 | −0.2 [−0.5, +0.1] | +0.4 [+0.2, +0.7] | +2 |
| Injury management | 113 | −0.4 [−1.7, +0.9] | −0.2 [−2.0, +1.6] | +2 |
| Reconditioning | 104 | +0.4 [−0.8, +1.7] | +2.2 [+0.6, +3.8] | +8 |
| Rest | 7 | too few | too few | |

- **Needs a correction by the registered rule:** the three bold results. Each has the same sign in all three seasons and an adjusted p of 0.004.
- **Already right, within one minute:** minutes if he played, after 1–2 and 3–9 games out and at both later appearances; and overall minutes at both later appearances.
- **Unresolved:** minutes if he played after 10 or more games out, and everything about injury management, reconditioning and rest. Reconditioning's overall result does not survive the adjustment for 16 tests (p 0.08), and 91 of its 104 rows are from 2021–22.

## Does correcting it help?

Each season was corrected, for all groups, by the difference from similar players in earlier seasons (from 2018–19), shrunk for small groups. Team minutes were scaled back to 240.

| | Everyone | First chance back: 1–2, 3–9, 10+ |
|---|---|---|
| Absolute error of `min_t30` | 2.721 → 2.739, worse | +0.06, +0.45, +0.45, worse |
| Squared error (added after the result) | 23.47 → 23.33, better | −2.6, −2.7, −4.3, better |

Many of these players sit, and a mean correction moves their forecast further from 0. Absolute error favors the median; squared error favors the mean, which a margin forecast needs. Better squared error in minutes does not show that margins improve; that was not tested.

**A flat number of minutes is probably the wrong repair.** The evidence points mainly to a *chance of playing* that is set too low. After the result, a split by today's status showed it most for players still questionable (54% projected, 64% played) and those no longer on the report (53% and 61%), less for those listed as available (77% and 79%). Only 78 were probable.

## What it means

- An inferred "minutes limit" for returning players is **not** supported: do not add one.
- Raising the chance of playing on the first game back is a sensible small feature. The cause is not shown. One possible cause is that the model sees how long he has been away, but not that he was *out* yesterday and is not today.
- The effect on margins will be small (**Inferred**): 1.7 minutes for a player 4 points per 100 better than his replacement is about 0.15 points, in games that have such a player.
- Limits that a team states outright are not in these reports, so this says nothing about them.

## Run it

```sh
python scripts/m15_injury_minutes.py UPSTREAM OUT.json
```

Ten seconds. `--count-only` prints group sizes without outcomes. GPT-6.3 Astra reviewed the design and the code before the outcomes.
