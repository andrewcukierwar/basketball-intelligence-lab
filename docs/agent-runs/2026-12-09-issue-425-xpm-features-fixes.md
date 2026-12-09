# Agent run: xPM demographics, daily schedule end and returning-veteran fixes (#425)

- **Date:** 2026-12-09 (the code and builds are from 2026-12-08)
- **Status:** Awaiting review
- **Related issues:** #425 (parent #350); feeds #428
- **Branch / commit / PR:** `claude/issue-425-xpm-features-fixes`, build code commit `7e8ca61`

## Objective and authorized scope

Fix the three #425 bugs in `features.py` and `rolling.py`, add synthetic tests, rebuild `xpm-prior-v4` and `xpm-rolling-v3` using pre-2023 selection only, and record the development-fold demographics falsification before any v2 freeze.

## Work completed

- `AttributeTable.demographics` imputes the age terms and height independently.
- `rolling.cutoff_schedule` runs daily to the last regular-season date in the box logs.
- `rolling_box` adds a 1,825-day box-minutes term to the universe. It reads only games strictly before the cutoff.
- Four synthetic tests cover the three bugs, a strict as-of membership check and the horizon boundary.
- Private builds `xpm-prior-v4` and `xpm-rolling-v3` were made at `7e8ca61`. The v3 prior and v2 rolling builds are untouched.
- `docs/research/xpm-features.md` has a new "#425 revision" section.

The previous session wrote the code and made the builds but did not record a handoff. This run checked the builds and wrote up the documentation.

## Key decisions and discoveries

- **Universe term.** The new term matches R's exposure horizon (`rapm.MAX_AGE_DAYS`), so membership tracks R's horizon. It counts box minutes rather than possession rows, so in 2011, 2013 and 2017, which have no possession rows, a member can have R = 0 while P and B90 still rate him. At the boundary, membership and R's weekly cutoff can differ by up to six days. The three players who remain unrated were all away for more than 1,825 days.
- **Defense alpha.** The defense box-mapping alpha moved from 100 to 1. This follows from the rerun of the same pre-2023 selection; the grid is flat.
- **Falsification.** It still triggers: no total interval excludes zero, and rookie offense is significantly worse with demographics. Low-experience defense now significantly favors demographics.

## Verification performed

An independent Opus review (fresh read-only context) found no blockers. Its wording nits N1 and N4 are fixed.

| Check | Actual result |
| --- | --- |
| `pytest tests/test_xpm_features.py tests/test_xpm_validation.py` | 36 passed |
| `ruff check .`, `ruff format --check .`, `mypy src` | Clean |
| Membership check script (`load_box` and the `box_rolling` parquets, v2 against v3) | Games after the last cutoff went from 43/45/43 to 0/0/0. Unrated returning veterans went from 19/18/15 to 0/2/1. |
| Freeze hashes | Only the historical `xpm-freeze-v1` hashes these files |

No 2023+ outcome was scored.

## Blockers and remaining risks

- `xpm-stack-v2` and `xpm-validation-v1` still read the superseded builds. #428 rebuilds the stack on v4/v3.

## Next actions

- Review N2 (non-blocking, out of scope): veterans whose birth date is unknown still get the rookie-mean age. Imputing age by experience would be a possible follow-up.

- Independent review, PR and merge.
- #428 consumes `xpm-prior-v4` and `xpm-rolling-v3`.
