# PIPM agreement with archived published values (#405)

**Status:** diagnostic only, run after the #332 freeze (`pipm-freeze-v1.json`, `94f426e`). Machine-readable record: [`pipm-agreement-v1.json`](pipm-agreement-v1.json). Code: `bil.models.pipm.agreement`.

**Attribution:** PIPM by Jacob Goldstein, published by BBall Index. The primary tier is the archived `bball-index.com/pipm/` table. The secondary tier is a copy in The Pudding's `nba-player-data` repository. Both were captured under #333 (ADR-0054 amendment). Only aggregate statistics appear here.

**Agreement is not evidence of accuracy** (project plan rule 5). Nothing here was used to fit, select, tune, re-center or relabel any PIPM arm, and the frozen #332 reference is unchanged. All findings are **Experimental** unless labeled otherwise.

## Method

- **Ours:** descriptive season-clock ratings from the frozen `pipm-rating-v2` build. The guard checks the committed freeze record, the build manifest SHA-256 and every output digest. Arms: `pipm-classic` (primary), `classic_tsos`, `classic_tluck`, `classic_toff_centered`, `classic_box` and `refit`.
- **Published:** the secondary copy's O-PIPM, D-PIPM, PIPM and Wins Added. Every raw file is checked against its #333 receipt before it is read.
- **Seasons:** the 11 seasons with both a BIL build and a published table: 2004–05 to 2010–11, 2012–13 and 2014–15 to 2016–17. BIL has no build for 2011–12, 2013–14 or 2017–18 (box-log gaps, #332), so 2017–18 is used only for the source cross-check.
- **Crosswalk (Original):** published names are matched to NBA person IDs through the pinned SportsDataverse roster releases (#217), among the players BIL rated that season. It runs in two passes:
  1. Exact normalized names, then names without a generational suffix.
  2. For rows still unmatched, a unique first-initial-and-surname match whose minutes agree within 10%. Only IDs that pass 1 left unclaimed are eligible.

  A name with several IDs, or an ID claimed by several rows, is ambiguous, and all its claimants are dropped. The result does not depend on row order. Pass 2 compares BIL regular-season minutes with published minutes, which appear to include playoffs (below), so it can miss heavy playoff players.
- **Statistics:** Pearson r, tie-aware Spearman ρ, MAE, RMSE, signed bias (ours minus published), SD ratio (ours over published) and top-20 overlap (per season; the pooled top-20 mixes seasons and is only indicative). They are computed per season and pooled over player-seasons, for all matched rows and for BIL regular-season minutes of at least 500 and of at least 1,000.

## Results

**Source cross-check (2017–18).** Both 2018-10 BBall Index snapshots match the secondary copy's 2017–18 slice by name on all 540 rows. The maximum absolute difference is 0 on O-PIPM, D-PIPM, PIPM and Wins Added, and 0.5 on MP, which is rounding. The secondary copy is therefore faithful to BBall Index for 2017–18. That it is equally faithful for earlier seasons is **Inferred**.

**Crosswalk.**
- 4,970 of 5,088 published player-seasons matched (97.7%; 96.1–99.1% per season).
- 4,863 matched on the exact name, 48 without a suffix and 59 on initial and minutes.
- 1 row was ambiguous and 117 were unmatched. Unmatched rows are mostly low-minute players, likely nickname gaps.

**Minutes check.** BIL minutes track published minutes closely (r = 0.989) but run lower: by 88 minutes on average across all rows, and by 115 at 500+ minutes.
- In each of the 11 compared seasons, BIL's season build totals 594,100–595,750 regular-season minutes. The published copy's MP column totals 632,475–638,820 (`bil_total_mp` and `published_total_mp` in the JSON).
- The extra 38,000–43,000 minutes is about one postseason (roughly 80 games of 480 minutes).
- The gap runs in one direction only. No matched row has BIL minutes more than 50 above published. Published exceeds BIL by more than 50 minutes in 32% of rows, and in 42% at 500+ minutes.
- So the published MP very likely includes playoff minutes (**Inferred**).
- Whether the published ratings also use playoff possessions is **Unknown**. S5 describes regular-season inputs. If they do, that is a structural source of disagreement. Wins Added scales with minutes and both shrinkage steps depend on them, so it would matter most for Wins Added and for low-minute players.

**`pipm-classic`, pooled:**

| Stratum | n | Side | Pearson r | Spearman ρ | Bias | SD ratio | RMSE | Top-20 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| All matched | 4,970 | O-PIPM | 0.917 | 0.859 | −0.22 | 1.07 | 0.72 | 0.65 |
| | | D-PIPM | 0.899 | 0.878 | +0.03 | 1.06 | 0.58 | 0.60 |
| | | PIPM | 0.902 | 0.844 | −0.19 | 1.08 | 0.95 | 0.70 |
| | | Wins Added | 0.961 | 0.927 | −0.15 | 0.93 | 1.03 | 0.65 |
| MP ≥ 500 | 3,690 | O-PIPM | 0.962 | 0.950 | +0.01 | 1.03 | 0.49 | 0.65 |
| | | D-PIPM | 0.910 | 0.899 | +0.07 | 1.07 | 0.61 | 0.60 |
| | | PIPM | 0.942 | 0.928 | +0.08 | 1.04 | 0.76 | 0.70 |
| | | Wins Added | 0.957 | 0.940 | −0.17 | 0.93 | 1.19 | 0.65 |

**By season** (`pipm-classic`, total PIPM):
- Pearson r ranges from 0.886 to 0.921 across all rows, and from 0.929 to 0.951 at 500+ minutes.
- The signed bias is −0.15 to −0.30 across all rows and +0.01 to +0.12 at 500+ minutes.
- At 500+ minutes, defense is the weakest side in all 11 seasons, with r from 0.894 (2009–10) to 0.918 (2014–15). Across all rows, it is the weakest side in 7 seasons and total PIPM in 4.

**Arms (MP ≥ 500, total PIPM r):**

| Arm | r |
| --- | --- |
| `classic` | 0.942 |
| `classic_tsos` | 0.941 |
| `classic_tluck` | 0.930 |
| `classic_toff_centered` | 0.924 |
| `refit` | 0.917 |
| `classic_box` | 0.841 |

- By Pearson r, `classic` agrees best on every side and in every stratum. `T-sos` is indistinguishable from it (a difference of 0.001, with no interval computed).
- On other measures `refit` sometimes agrees more: all-rows O-PIPM MAE 0.53 against 0.54, O-PIPM top-20 0.80 against 0.65, and a smaller offensive bias. `refit` is scored on a different sample, from 2006–07 on (n = 4,083 across all rows), because of its dated parents.
- `refit`'s defense has an SD ratio of 0.57–0.58: its D-PIPM is compressed relative to published values.
- Box-only agreement is much lower on defense (r = 0.76).

## Reading

- **Falsification check (#405).** The issue's threshold is r < 0.90 on O-PIPM or D-PIPM.
  - **The criterion is met across all matched rows:** D-PIPM r = 0.899, below 0.90. O-PIPM is 0.917.
  - At 500+ minutes, D-PIPM rises only to 0.910, so defensive disagreement is not mainly a low-minute effect. Its bias is small (+0.03 to +0.07), so the gap is in ranking and scale, not level.
  - Offense is a different case. Across all rows, BIL's offense sits about 0.2 below published, but it is level at 500+ minutes, so that gap is concentrated in low-minute players.
  - As the issue requires, the divergence is documented here, and the frozen #332 reference is unchanged. Possible causes are listed below as hypotheses.
- **Spec §5 unknowns (Inferred, descriptive only):**
  - `T-raw`, an **Original** BIL reading used by `pipm-classic`, and `T-sos` cannot be told apart by agreement. `T-luck` agrees slightly less.
  - Centering is not isolated. `classic_toff_centered` changes both the team rule and the final centering, and `classic_boxcenter` was not compared, so agreement says nothing about unknown 5.
  - The better possession MSE that `T-luck` and centered `T-off` showed in #332 is not accompanied by closer agreement with published PIPM.
  - None of this changes the frozen reference or the arm grid (ADR-0054).
- **Remaining differences.** Candidate causes, all hypotheses:
  - published inputs that include playoff minutes (Inferred) and possibly playoff possessions (Unknown). Through Wins Added and both shrinkage steps, these would affect low-minute players most.
  - unresolved spec §5 readings: shrinkage form, AVG definition and the team-adjustment detail
  - possible restatement of published history after 2018 (unknown 9).

  None was isolated.

## Deviations from #405

- The issue asked for a 2017–18 box-only fallback comparison. It is not possible, because BIL has no 2017–18 build (box-log gap). 2017–18 is used only for the source cross-check.

## Reproduce

```sh
uv run python -m bil.models.pipm.agreement --out docs/research/pipm-agreement-v1.json
```

It reads private files only: `data/processed/pipm-rating-v2`, `data/raw/external/pipm`, `data/interim/pipm-schema/manifest.json` and the pinned roster releases. A rerun was byte-identical.
