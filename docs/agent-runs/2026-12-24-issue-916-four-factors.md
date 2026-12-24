# Agent run: JALEN's rating as four factors

- **Date:** 2026-12-24
- **Status:** Awaiting review
- **Related issues:** #916, #909, #915
- **Branch / commit / PR:** `claude/issue-916-jalen-v4-ideas`

## Objective and authorized scope

The maintainer asked for a better or clearly more interpretable JALEN v4, without tuning on 2026-27, and approved replacing the first split with the true four factors.

## Work completed

- `bil.models.four_factors`: points by factor, factor ratings and the exact split. `bil.live.factors`: the table of one finished night.
- Profile pages, the assistant's tools and `llms.md` show the split. Site schema 1.12.
- Ten research ideas, their results and the protocol in `docs/research/jalen-v4-*.md`; ADR-0119.

## Key decisions and discoveries

- No idea beat v2 on games. Ratings that know the future would gain only about 0.06 RMSE.
- "Shot quality" and "shot making" of the first split were mislabeled and wrongly scaled, so the split was replaced.
- Skill-based priors improve the factors by 1% and were left out for simplicity.
- The live runner is unchanged. The table is a separate command, not scheduled yet.

## Verification performed

See the pull request.

## Blockers and remaining risks

- The factors have no range. The settings were chosen on the seasons they are judged on.
- Making the table takes about five minutes and 6 GB of memory.

## Next actions

- Schedule `bil.live.factors` after the nightly build, if the maintainer agrees.
- Deploy the site to Render (#874).
