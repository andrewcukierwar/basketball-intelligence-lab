# Agent run: the maintainer's decisions of December 28

- **Date:** 2026-12-28 to 2026-12-29
- **Status:** Decisions 1 to 5 built and running; enrollment prepared separately and not done
- **Related issues:** #1001, #1003–#1008, #1020, #934. All stay open
- **PRs merged:** #1027 (trial, inputs, sealing job), #1028 (Tier 1 bundle and the ratio at tip)

## Objective and authorized scope

Land the five decisions before January 1, then continue #1001–#1007 under the two-tier policy (ADR-0145). No spending, no enrollment, no change of a production model.

## Work completed

| Decision | What was done |
| --- | --- |
| 1. Receipt rule | Each group of tips is sealed on its own, 45 to 29 minutes before tip, so the window of 25 to 60 minutes holds. The store is read once |
| 2. Trial gate | Non-inferiority with a better RMSE for the blend, then for H2 (ADR-0146). The 1% gain and the home-win limit are gone |
| 3. Daily sealing | Job `apex-live` installed on December 28 at `c60d03fd`. T−30 receipts also hold `m12_totals_full` |
| 4. Live runner | Swapped on December 29 at 00:15 Eastern from `3728702b` to `e776a872`, which holds #1020. It had reproduced the nightly of December 28 without one differing file |
| 5. Data gaps | 2026 draft class, combine and heights; hustle and shot-clock files made new each morning |

Tier 1 results: the [bundle](../research/m15-context-bundle.md) of refits, schedule, incentives and referees passes. The [ratio at tip](../research/m15-tip-bundle.md) passes alone and not together with the bundle.

## Key discoveries

- **The rehearsal found what the tests hid.** The state for T−0 could not be saved, because a test had replaced the real object with a string. Two games of December 28 lost their T−0 receipt. A test now goes from a wave to a receipt with real objects.
- All four games of December 28 have a T−30 receipt, signed about 42 minutes before tip. The last was made by the installed job alone, and so was its T−0 receipt.
- A morning bundle needs up to 40 minutes. If the nightly is late, early tips are missed.
- The line logger polls since December 29, 00:03 Eastern, without a failure. At first the feed listed the games of December 31 without any line.
- **First morning, December 29:** the source published late again. The first nightly on the new runner started at 10:38 Eastern and was exported by 11:05. The sealing job then built its bundle by itself in 33 minutes, with no player unrated and no gap in its sources.
- The referee channel has no morning source of crew assignments yet.

## Enrollment, practised and not done

A signed schedule pin and a dry-run freeze were made in scratch from the job's worktree: 725 games, 15 weeks, 26 modules verified. On the day:

1. `python -m bil.evaluation.m12_preregistration_v2 repin --source-dir <availability-55/schedule/DAY> --out-dir <new pin>`
2. `scripts/apex_enroll_freeze.sh --repo-root <apex-live/runtime> --denominator-dir <pin of 2026-12-14> --repin-dir <new pin> --last-inspected-date <last game looked at>`. The default of that date is December 26 and is too early.
3. Point `schedule` in the job's `config.json` to the new pin. Two games of January 12 have swapped their tips since the old one.

## Limits

- The four receipts come from one evening with four separate tips. A slate with many games at once has not been seen live.
- While reviewing #1028, the reviewer printed the later seasons for referees alone, against the plan. The numbers were not passed on.

## To go back

- **Live runner:** boot out `live-865` and `tipoff`, move `runtime` away and `rollback-3728702b` back to `runtime` with `git worktree move`, run `uv sync --locked --all-extras` there, load both jobs.
- **Sealing job:** `launchctl bootout gui/$(id -u)/com.basketball-intelligence-lab.apex-live`.

## Next, for the maintainer

1. Adopt the receipt rule in writing (#1004).
2. Say whether to enroll APEX on December 31.
3. Say whether the Tier 1 bundle should become a new APEX version beside the trial.
