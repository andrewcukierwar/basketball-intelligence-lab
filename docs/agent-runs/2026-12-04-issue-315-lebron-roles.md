# Agent run: LEBRON offensive role proxy (#315)

- **Date:** 2026-12-04
- **Status:** Awaiting review
- **Related issues:** #46, #315; feeds #316 and #318
- **Branch / commit / PR:** `claude/issue-315-lebron-roles`. The PR is linked from #315.

## Objective and authorized scope

The maintainer asked for the open LEBRON issues to be worked autonomously, one by one, with subagents used only for independent review. #315 asks for:
- an as-of offensive role proxy: `lebron-classic` threshold rules and `lebron-2026` k-means with fixed-centroid GMM membership
- dated parents refit only on ended seasons
- season and as-of clocks
- coverage, stability and face-validity reporting

## Work completed

- **`src/bil/models/lebron/roles.py`:**
  - Verified inputs: shot detail, V3, box logs and rosters.
  - 22 features and dated parents.
  - Classic rules, k-means with Hungarian label matching, and GMM membership.
  - The as-of window and padding.
  - Deterministic Parquet output with a manifest, plus a `--summary` mode.
- **`tests/test_lebron_roles.py`:**
  - Height parsing.
  - k-means determinism and recovery.
  - Label persistence across a refit.
  - Classic rule order.
  - As-of strictness and append invariance.
  - Padding.
- **Docs:**
  - `docs/research/lebron-roles.md` and `lebron-roles-v1.json`.
  - Spec §3.3's feature list amended to match the build.
- **Private build:** `data/processed/lebron-roles-v3/`, manifest SHA-256 `7dfa280f…93ed`. Its outputs are identical to the reviewed v2; the manifest adds `z_clip`, the game prefixes and contract v2.

## Key decisions and discoveries

- **Loader speed:** DuckDB `executemany` took about 16 minutes per build. Loading through a temporary CSV brought it to about 75 seconds.
- **Determinism:** parallel float sums differed at about 1e-12 between runs. The aggregates are now ordered, and a replay gives a byte-identical manifest.
- **Classic rules:** they were revised once, for face validity. The note discloses this as a deviation from §7's "rules fixed before 2023-07-01", because the face-validity review looked at seasons through 2025–26. No outcome metric was used.
- **Pre-2010 shot detail:** pull-up and step-back labels are absent or sparse, so Off Screen Shooter is empty in 2004–10.
- **Review round (fresh Opus subagent, high effort):** it found no blockers and five should-fix items.
  - **Fixed in code:**
    - Clipping z at ±4 removed archetypes that held 0.1–0.5% of a parent's pool. The smallest is now 1.7%.
    - Play-in games are excluded, because shot detail has none.
    - A reverse check now compares shot rows with box FGA.
    - Heights are chosen deterministically.
    - `parent_window` was factored out and tested.
  - **Disclosed:**
    - Near-hard GMM membership.
    - Approximate label persistence.
    - The §7 deviation, now also recorded in the spec.
    - The §3.3 omissions: distance and position.
    - Label availability by era.
    - Missing heights.
    - The resumed 2007 Heat–Hawks game.
- **Box-rate separation R²:** it is in-sample and partly circular, because some box rates are also inputs. The real test is #318's padding ablation.

## Verification performed

| Check | Actual result |
| --- | --- |
| `pytest -q`, `ruff check`, `ruff format --check`, `mypy src` | 1102 passed, 3 skipped; ruff and mypy pass |
| `pytest tests/test_lebron_roles.py` | 8 passed |
| Full build | 22 seasons, 11,068 descriptive rows and 565,594 as-of rows |
| Replay into `/tmp` | Byte-identical manifest, so all output SHAs match |
| Independent review | A fresh Opus subagent at high effort found no blockers and five should-fix items, all fixed or disclosed. The re-review at bbb7cbf was clean, and both of its optional nits were taken. |

## Blockers and remaining risks

- Some role assignments remain questionable (Shaq, Dirk and Jokić); the note lists them.
- The proxy role names do not measure the same things as Synergy-based roles. Two examples are Movement Shooter and Off Screen Shooter.

## Next actions

- #316 must carry the latest membership forward for play-in games, which have no as-of rows.
- #316, the box prior, consumes the `asof.parquet` memberships (`c*` for classic, `p*` for 2026) and the descriptive memberships for the archetype means μ_k.
