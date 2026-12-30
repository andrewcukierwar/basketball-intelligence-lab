# Skills package of the EPM replica (#1047, gaps 3 and 4)

**The new skills are better, and stay.** On next games of 2018–21 the 29 skills that feed our ratings lose 1.4% less [0.9, 1.8], measured in what the present skills gain on the plain league rate. The gain is small for most skills and large for a few. Whether it reaches game margins is not tested here. Evidence: **Experimental**, retrospective. [Registered](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/1047#issuecomment-8211501519) before the score, scored once. No EPM value and no market data entered a fit or a score.

## What changed

1. **Context** (**Documented** for EPM). Past games are corrected for home, a second game in two days and expected teammates, beside the opponent as before.
2. **Related skills** (**Inferred**). A player is still pulled to what players like him do. "Like him" now also covers his free-throw %, shot volume, assists, offensive rebounds and blocks.
3. **Rim and other twos** are separate skills, for the prior to use.

**Why related skills.** The [audit](m15-epm-audit.md) found three-point % to be the one skill where we differ from EPM. A player's own shots, size and age match EPM's value with r 0.962. Adding his free-throw % and three-point volume gives 0.984. That is a reading of form in 2023–24 exports. Our weights come from our own games.

## Result

Change in next-game loss, negative is better. Both sides know the same opponent and surroundings.

| | 2018–21, decides | 2021–24, check |
|---|---|---|
| **Full against present skills** | **−1.4% [−1.8, −0.9]** | −1.1% [−1.6, −0.6] |
| Context alone against present | −0.3% [−0.6, −0.0] | −0.4% [−0.7, −0.1] |
| Full against context alone | −1.1% [−1.5, −0.7] | −0.7% [−1.1, −0.3] |

Most of the gain comes from related skills. The full version met the rule: better than both others on 2018–21. The check agrees and decided nothing.

## By skill

Full against present. The four in italics are new; their control is the present engine on the same shots.

| Skill | 2018–21 | 2021–24 |
|---|---|---|
| Three-point % | −16.2% [−25.9, −7.4] | −5.2% [−15.2, +4.9] |
| Secondary assists | −6.0% [−7.5, −4.5] | −5.6% [−6.9, −4.3] |
| Rim % allowed | −3.8% [−5.6, −1.9] | −2.4% [−3.9, −0.9] |
| Turnovers of players guarded | −3.3% [−5.1, −1.6] | −2.8% [−4.3, −1.4] |
| Turnovers | −2.9% [−3.5, −2.3] | −3.2% [−3.9, −2.5] |
| Two-point % of players guarded | −1.8% [−10.2, +5.8] | −4.3% [−14.2, +5.4] |
| Two-point % | −1.5% [−2.7, −0.3] | −1.4% [−2.7, +0.0] |
| Steals | −1.0% [−1.7, −0.2] | −1.2% [−1.9, −0.4] |
| Free throws attempted | −0.9% [−1.2, −0.7] | −1.0% [−1.3, −0.8] |
| Deflections | −0.5% [−0.9, −0.1] | −0.4% [−0.8, −0.1] |
| Offensive rebounds | −0.5% [−0.6, −0.4] | −0.2% [−0.3, −0.0] |
| Box-outs | −0.4% [−0.6, −0.2] | −0.2% [−0.4, −0.1] |
| Threes attempted | −0.2% [−0.3, −0.1] | −0.2% [−0.3, −0.1] |
| Assists | −0.2% [−0.3, −0.1] | −0.3% [−0.5, −0.2] |
| Defensive rebounds per chance | −0.2% [−1.2, +0.8] | −1.0% [−1.9, −0.1] |
| Screen assists | −0.2% [−0.3, −0.1] | −0.2% [−0.3, −0.1] |
| Rim shots defended | −0.2% [−0.3, −0.0] | −0.2% [−0.3, −0.1] |
| Free-throw % | −0.2% [−0.7, +0.3] | −0.4% [−1.0, +0.2] |
| Usage of players guarded | −0.2% [−0.8, +0.6] | −0.4% [−0.7, −0.2] |
| Defensive rebound chances | −0.2% [−0.3, −0.0] | −0.0% [−0.2, +0.1] |
| Contested shots | −0.1% [−0.3, −0.0] | +0.2% [+0.0, +0.3] |
| Blocks | −0.1% [−0.3, +0.0] | −0.3% [−0.4, −0.1] |
| Touches | −0.1% [−0.2, −0.0] | −0.0% [−0.2, +0.1] |
| Defensive rebounds | −0.1% [−0.3, +0.1] | −0.2% [−0.3, −0.1] |
| Twos attempted | −0.1% [−0.2, −0.0] | −0.2% [−0.3, −0.1] |
| Fouls | −0.0% [−0.4, +0.4] | −0.0% [−0.2, +0.2] |
| Offensive rebound chances | +0.1% [−0.1, +0.2] | +0.1% [−0.0, +0.2] |
| Passes | +0.1% [−0.1, +0.3] | +0.1% [−0.0, +0.2] |
| Offensive rebounds per chance | +1.1% [−1.9, +4.3] | −1.2% [−3.7, +1.2] |
| *Other two-point %* | −2.2% [−4.7, +0.2] | +0.3% [−1.2, +1.7] |
| *Rim %* | −1.2% [−2.6, +0.2] | −0.3% [−2.1, +1.4] |
| *Other twos* | −0.1% [−0.2, +0.1] | −0.3% [−0.4, −0.1] |
| *Rim shots* | +0.1% [−0.0, +0.3] | −0.1% [−0.2, +0.1] |

- **Three-point % gains most.** Read it with care: knowing the opponent and surroundings makes the *present* skill's three-point forecasts worse (+10.5% in 2018–21), so part of the gain is that the new skill copes better with them.
- **Clearly worse in one period:** contested shots.

## What the fits say

- A free-throw % ten points higher raises the three-point % a player is pulled to by two points. A teammate-heavy load lowers assists; home raises them by about 5%.
- With a better target, three-point % is remembered longer and pulled harder than before: about 180 to 250 attempts.
- **Knowing tonight** (opponent, home, rest, teammates) is worth far more to a forecast than a better skill: 5.0% and 6.5%. That is the raw material of the game layer.

## Limits

- Expected teammates come from the T−30 table from 2016–17 on, before that from a team's last ten games.
- The league rate, updated daily, stands in for time of season.
- A better next-game skill is not yet a better rating. In [JALEN v4](jalen-v4-results.md) better skills did not improve games.
- Rim shots come from season shot files. A live run would need them each morning; no such source is set up.

## Checks

- Later games altered: earlier skills and forecasts stay the same. Made-up slopes and related skills are recovered.
- GPT-6.3 Astra reviewed the design and code three times before the score. It found that who really played before 2016–17 had leaked into the teammates, that some rim splits were impossible, and that the score divided by an unchecked gain. All were fixed first.

## Run it

```sh
python scripts/m15_skills_context.py shots SKILLS OUT
python scripts/m15_skills_context.py lists SKILLS OUT --upstream UPSTREAM
python scripts/m15_skills_context.py fit SKILLS OUT --seasons 2019 2020 2021
python scripts/m15_skills_context.py score SKILLS OUT --seasons 2019 2020 2021
```
