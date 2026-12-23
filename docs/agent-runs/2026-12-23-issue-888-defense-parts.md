# 2026-12-23: One role bar in the defense breakdown (#888)

- **Objective.** Stop showing minutes, scoring, threes and passing as separate defensive skills. They mostly cancel out.
- **Done.** The site build joins them into "Role and playing time", on defense only. JALEN, `bil.live.explain` and the offense bars are unchanged. Defense bars are rounded to tenths that add up to the rating as shown (each moves by less than 0.1).
- **Check on the December 23 data.** All 514 players' defense bars add up. Defense rating and role bar:

| Player | Kind | Rating | Role and playing time |
| --- | --- | ---: | ---: |
| Stephen Curry | star guard | −1.1 | −0.2 (was minutes +1.2 and three bars that took back 1.4) |
| Luguentz Dort | wing defender | +0.6 | +0.9 |
| Kris Dunn | low-usage defender | +2.3 | +1.3 |
| Rudy Gobert | rim protector | +5.2 | +1.7 |
| Kevon Looney | few minutes | +1.6 | +0.9 |

- **Limit.** The bar describes the model's bookkeeping, not a skill.
