# #497 — Substitution-split (stint-split) ledgers for the `regular_season_continuous` cohort

Experimental, data-pipeline evidence only. Labels follow `docs/PROJECT_PLAN.md`: **Documented** (in a cited source or pinned build), **Inferred** (reasoned from documented evidence), **Experimental** (produced by this run; private outputs stay in local `data/` storage and only aggregate counts and digests are recorded here).

## Verdict

| AC | Verdict | Basis |
| --- | --- | --- |
| `regular_season_sources()` from the continuous registration only (2002, 2003, 2011, 2013); default unchanged | **Done (Experimental)** | `bil.data.stint_split.regular_season_sources()` builds `SeasonSource`s solely from the SHA-pinned `docs/research/regular-season-continuous-v1.json` (pin shared with `bil.models.rapm.continuous_inputs`); `season_sources()` and the expanded registration are untouched and disjoint from the four years. |
| `materialize`/`verify` restricted to `season_type='regular'`; receipt `season_types:["regular"]`; new output dir | **Done (Experimental)** | All four ledgers (`possession_segment`, `stint_ledger`, `attempt_ledger`, `score_ledger`) are scoped through `scoped_games`; receipts stamp `season_types` from the built segments and `cohort: "regular_season_continuous"`. Emitted under `data/processed/stint-split-v1-issue490/`. |
| Validator accounting/diagnostics over the four seasons incl. the 2002 box pin; build-internal `verify()` passes | **Pass (Experimental)** | Accounting 26/26 checks with zero violations per season; diagnostics box FTA/FG3A match exactly in all four seasons (2002 verified against the registration-local pin, below); `verify()` passed inside every build. |
| No existing stint-split outputs or pins modified | **Pass** | New output directory only. No frozen-closure file is touched (`luck.py`, pulse/xpm/bpm/pipm loaders unchanged — see box-pin section); expanded receipts gain only additive fields on future builds. |

## Design

- **Registry.** `regular_season_sources()` in `src/bil/data/stint_split.py` verifies the continuous registration against the pin in `continuous_inputs` (SHA-256 `1f3e24f2…bedc`), requires cohort `regular_season_continuous` with seasons exactly `[2002, 2003, 2011, 2013]`, requires each record's `season_types == ["regular"]`, and cross-checks each record's box pin against `BOX_PINS[year]` wherever that dict pins the year (2003, 2011, 2013). It returns plain `SeasonSource` objects; the regular-only scope is carried by the builder/validator entry points, not by a new field on the shared dataclass. The expanded cohort is never consulted: the two registries' year sets are disjoint.
- **Scoping.** `materialize(db, season_types=None)` and `verify(db, season_types=None)` accept an optional scope. When set, a `scoped_games` temp table (game streams joined to `game` on the official game revision, filtered by `season_type`) scopes `stint_ledger`, `score_ledger`, and `attempt_ledger`, and the `bounds` CTE filters `g.season_type`; `verify` reconciles segments against accepted possessions of the scoped games only and refuses segment `season_type`s outside the scope. `build_season` takes the scope explicitly (the CLI passes `("regular",)` in regular-continuous mode), refuses an empty segment build, and requires the built `season_types` to equal the requested scope. With `season_types=None` (the default CLI path) the canonical both-types build is byte-for-byte the previous logic apart from the receipt gaining `season_types` (read from the built segments) — critically, past receipts on disk are not rewritten.
- **CLI.** `python -m bil.data.stint_split --regular-continuous` selects the continuous registry, stamps `cohort`, and defaults to the four seasons; `--seasons` must be a subset. Without the flag, behaviour is the previous expanded-cohort build.
- **Validator.** `scripts/stint_split_validate.py --regular-continuous` runs `--accounting`/`--diagnostics` over `regular_season_sources()`. Diagnostics asserts each ledger preserves the canonical ledger *restricted to the source scope*, checks the receipt stamp against the source scope, restricts the box FTA/FG3A comparison to accepted games of the scoped types, and restricts shooter/league box rates to the matching game-id prefixes (`002` for regular). The developmental `compare()` benchmark remains expanded-cohort-only and refuses the flag.

## Box pins: why 2002 is registration-local, not a new `BOX_PINS` entry

The #490 A7 sketch suggested adding `BOX_PINS[2002]` for diagnostics. Investigation during implementation showed that the global dict is load-bearing in frozen code: live freeze records bind SHA-256 code closures that include `bil.models.lebron.luck`, `bil.models.pulse.features`, `bil.models.xpm.features`, `bil.models.xpm.stack_data`, `bil.models.bpm.rating`, and `bil.models.pipm.rating` (e.g. `bpm-freeze-v3` from #505, whose live test `test_live_v3_freeze_record_matches_head_code_and_repo_inputs` requires the record to match the checked-out tree). Adding a `BOX_PINS` key plus >=2003 guards in those loaders would have changed frozen-closure files and forced mechanical freeze rebinds across several model families — far beyond this issue's scope, and semantically unnecessary.

Instead the 2002 box pin (`issue-105-v1`, player `4df5091b…3965`, team `c2fdc099…8137` — exactly the continuous registration's 2002 artifacts, verified against the files on disk at build time) lives where it is already pinned: the SHA-256-pinned continuous registration. `bil.data.stint_split.continuous_box_pin(year)` / `continuous_box_paths(data, year)` expose it (verifying file digests on use), `regular_season_sources()` cross-checks it against `BOX_PINS[year]` wherever that dict has the year, and the validator's scoped diagnostics uses `continuous_box_paths` while the expanded path keeps `_box_paths`/`BOX_PINS` untouched. Test coverage pins both facts: `2002 not in BOX_PINS` and `continuous_box_pin(2002)` equal to the registration values. If a future issue deliberately rebinds the freezes, promoting the pin into `BOX_PINS` is a mechanical follow-up.

## Emission results (Experimental)

Built at this branch's code from the main checkout's `data/` tree (the worktree has no `data/`; the builder was pointed at it with `--data`). Receipts live in `data/processed/stint-split-v1-issue490/<label>/manifest.json`; digests below are truncated to 12 hex characters except where the full value is short to state.

| Season | `possession_segment` | `stint_ledger` | `attempt_ledger` | `score_ledger` | Diagnostics full / stable |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2002–03 | 257,988 | 47,222 | 246,571 | 127,092 | 215,724 / 188,234 |
| 2003–04 | 256,525 | 48,408 | 243,273 | 124,429 | 213,025 / 185,418 |
| 2011–12 | 219,200 | 43,396 | 203,412 | 104,503 | 179,997 / 156,703 |
| 2013–14 | 279,798 | 54,669 | 259,625 | 135,319 | 230,302 / 200,672 |

- `score_ledger` counts equal the registration's regular `score_reconciliation` row counts per season (127,092 / 124,429 / 104,503 / 135,319), and diagnostics `stable` equals the registered usable rows (188,234 / 185,418 / 156,703 / 200,672) — the scope joins line up with the derived `issue-490-rows-v1` sets.
- Output SHA-256 (`possession_segment` / `stint_ledger` / `attempt_ledger` / `score_ledger`):
  - 2002–03: `d8da0d56e12a…`, `478871106bec…`, `27f70d855d69…`, `111619a42bc5…`
  - 2003–04: `ad7343b6282e…`, `81a25806fbc4…`, `0ee8b047bc86…`, `f9d65698b9be…`
  - 2011–12: `315d860d6320…`, `5603c8abbcf8…`, `f22160fc4692…`, `d9a2b4441bf6…`
  - 2013–14: `ec933ba1e8ba…`, `6a4fb15878ba…`, `11c33b68433c…`, `79154f81c45f…`
- Diagnostics `box_and_observed_fta_fg3a` match exactly per season (box FTA = observed FTA, box FG3A = observed FG3A): 2002–03 57,191 / 34,455; 2003–04 56,547 / 34,927; 2011–12 43,996 / 36,006; 2013–14 57,429 / 52,490. Luck shifts (stable / full, points per 100): 2002–03 −0.758 / −0.312; 2003–04 −0.789 / −0.286; 2011–12 −0.933 / −0.307; 2013–14 −0.940 / −0.284.
- Accounting (`check_build` on each pinned pilot): 26 checks, all zero violations, every season. Build-internal `verify()` passed in all four builds (segment ranges/weights reconcile; attempts carry class and stint; segment points/attempts re-derive from the ledgers).

## Reproduction

```sh
# Emit (new output directory; refuses to overwrite existing season dirs)
uv run python -m bil.data.stint_split --data data \
  --output data/processed/stint-split-v1-issue490 \
  --regular-continuous --seasons 2002 2003 2011 2013

# Validate
uv run python scripts/stint_split_validate.py --data data \
  --split data/processed/stint-split-v1-issue490 \
  --output data/processed/stint-split-v1-issue490/accounting.json \
  --accounting --regular-continuous
uv run python scripts/stint_split_validate.py --data data \
  --split data/processed/stint-split-v1-issue490 \
  --output data/processed/stint-split-v1-issue490/diagnostics.json \
  --diagnostics --regular-continuous
```

## Limitations and consequences

- **Not canonical promotion.** ADR-0022 eligibility is unchanged; these are ADR-0045 experimental regular-only ledgers over the same pinned pilots. Playoff possessions are excluded at emission (their denominators remain in the #490 registration's coverage reporting), and 2002–03 stays history-only for downstream RAPM use.
- **Artifacts are private.** As with the existing stint-split builds, the parquets stay in local `data/`; this document records counts and digests only. Reproduction requires the pinned pilots, the `issue-490-rows-v1` row sets, and the raw archives on disk.
- **Receipts are additive.** New expanded-cohort builds will also carry `season_types` (both types) read from their segments; existing receipts on disk are untouched, and the validator reads the stamp only for scoped sources. The empty-build refusal in `build_season` also applies to degenerate unscoped builds (previously an empty season would emit empty ledgers); no canonical season is empty.
- **Scoped verify fails closed on unclassifiable possessions.** The scope joins in `verify` are LEFT JOINs: an accepted possession whose stream/game row is missing cannot be classified into or out of the scope and counts as a reconciliation mismatch, instead of dropping out of the scoped count (regression-tested with deleted `game`/`game_stream` rows). The four pinned pilots are FK-complete, so this changes no real build; it closes the masking path independent review identified.
- **Unchanged.** `season_sources()` and every SHA-pinned registration file; `canonical_views`/`raw_context` signatures (other callers in `bil.features.pbp` and `features_v2_validate.py` are unaffected — scoping lives in `materialize`/`verify`, and `raw_context` remains an internal both-types join whose rows are filtered at ledger emission).
