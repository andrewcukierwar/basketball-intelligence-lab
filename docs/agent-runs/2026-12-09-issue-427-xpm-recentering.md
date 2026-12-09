# Agent run: xPM luck recentering without double counting (#427)

- **Date:** 2026-12-09
- **Status:** Awaiting review
- **Related issues:** #427 (parent #350); feeds #428
- **Branch / commit / PR:** `claude/issue-427-xpm-recentering`, build code commit `b560266`

## Objective and authorized scope

Replace v2's cumulative league recentering with a strictly as-of rule that does not double count, specify it (Original, spec §3.2), test it, build `xpm-possessions-v3` and falsify it on 2004–2022 only.

## Work completed

- `possessions.py`: `RECENTER_MODES` (`cumulative` for v2, `trailing` as the default, `prior`), a 30-day `RECENTER_WINDOW_DAYS`, a `--recenter` flag and the mode recorded in the manifest. `falsify` now adds monthly drift by season and the mean |monthly drift|. The contract is `xpm-possessions-issue-427-v3`. `p_prior` and `w_prior` are computed in the intermediate `rated` table; the output schema is unchanged.
- Tests:
  - overshoot of the cumulative rule under a constant shift;
  - an early slump, where `trailing` beats `cumulative`, which beats no recentering;
  - trailing-window bounds and prior-mode arithmetic;
  - no lookahead in every mode;
  - an unknown mode raises.
- Builds: `xpm-possessions-v3` (trailing) and `xpm-possessions-v3-prior` (sensitivity). v2 was re-falsified with the new code. Spec §3.2 is amended, `xpm-possessions.md` has a v3 section, and `xpm-possessions-v3{,-prior}.json` are added.

## Key decisions and discoveries

- The primary rule, the sensitivity and the selection criterion were all declared before building. The result: `trailing` has 2 failing seasons at w25, against 8 for v2 and 11 for the prior-weighted rule.
- The falsification still triggers in 2019-20 and 2021-22, and October drift is untouched. The remaining early-season gap comes from the prior padding and is reported, not tuned.
- `raw` RAPM is unaffected (y_raw), but all arms are rebuilt in #428 for clean provenance.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest tests/test_xpm_possessions.py` | 24 passed |
| ruff, ruff format, mypy src | Clean |
| Builds | 4,038,031 rows each, 444 s, about 0.95 GB |
| Freeze hashes | Only the historical `xpm-freeze-v1` hashes `possessions.py` |

## Review

An independent Opus review found no blockers, and its doc nits are fixed. Two non-blocking `falsify` nits are deferred to avoid changing the hash of the code the v3 builds bind: `.get("recenter")` for v1 manifests, and echoing the build's contract.

## Next actions

- Review and merge. `xpm-rapm-v3` (seven arms, including `gt-weight` and `foul-wide`) is building on `xpm-possessions-v3` for #428.
