# Handoff: PIPM #332 validation results

- **Issue:** #332 (parent #328). **Branch:** `claude/issue-332-pipm-validation`. The freeze is `pipm-freeze-v1.json` (#401, `94f426e`).
- **Run:** `score` (native view, 22 s) and `shared` (M11 `m11_run.run` with 13 canonical adapters, 87 s, 2.3 GB) on clean `main` at `94f426e`. The private outputs are in `data/processed/pipm-validation-v1/`.
- **New:** `bil.models.pipm.report` summarizes the run into `docs/research/pipm-validation-v1.json`. It is not part of the frozen code. Write-up: `docs/research/pipm-validation.md`.

## Findings (all Experimental)
- **Primary:** `pipm-classic` is worse than LEBRON v2 on Gold possessions (+6.07 [+2.85, +9.43]), almost entirely in days 0–14. After day 14 the difference is inconclusive in Gold and worse in Silver. Refit is worse than classic.
- **Ablations that help:** the luck adjustment, the box term, the plus-minus terms, the first shrinkage and carry.
- **Team rules that beat `T-raw`:** `T-pad`, `T-sos` and `T-luck`. Final centering of `T-off` beats `T-raw`, though that comparison is descriptive only.
- **Falsification, reported:** the registered `team_off` pair shows the team adjustment worsens days 0–14 (Gold −55.6, Silver −54.5). The drift reading is descriptive only.
- **Secondary:**
  - Most PIPM arms beat the non-PIPM comparators on next-season RAPM r, with the arms without the team adjustment highest.
  - On games, `T-raw` is worse than `team_daily`. `T-pad` and `T-off` are inconclusive in Gold. In Silver, `T-off` beats DARKO and EI, and `T-pad`'s log loss is worse than `team_daily`'s.

- **Review:** an Opus subagent found four overclaims, all now fixed.

## Not done
- #333 (blocked), so there is no agreement diagnostic.
- `lebron-2026` is not in the M11 cache.

## Next
- Close #332 and #328 if the reviewer accepts. #333 stays blocked.
- For #348, PIPM's canonical exports are ready (`--adapter`).
