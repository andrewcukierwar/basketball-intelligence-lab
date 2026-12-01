# Retrospective tracking shrinkage for #221, #249 and #250

ADR-0048 approves the retrospective tier used in this trial. The matched inputs come from the four frozen #38 evaluation folds, the #30 box prior and the #28 target and K0 protocols. Team-game RMSE uses realized represented lineups. Eligible official pregame calibration is unavailable for these historical folds. [Aggregate tracking results](../research/defensive-tracking-shrinkage-results.md)

## Replay and recovery

The first fit bundle used object-typed game IDs from DuckDB. The scorer rejected it before reading outcome values because archive loads disable pickle. The fit runner now uses the same canonical string, integer and date key normalization as the final RAPM trials. Replaying in a fresh private v2 directory preserved all six numerical forecasts exactly and gave zero prediction gaps against both archived #38 anchors across all four seasons.

The retained trial directory is `data/processed/tracking_spm/issue-249-shrinkage-v2`. Use the reviewed fit and score execution commits in the report and select fresh output paths. `tracking_shrinkage_run.fit_tracking_trial` produces the private index. `tracking_shrinkage_score.score_tracking_trial` verifies that index and every fold output before it replays the previously scored pooled #38 possession anchors, loads K0 targets and scores the frozen comparison.

Terra independently reviewed the exact fit and score code. The fit review required the archive parity path to filter failed links and preserve full training rate evidence. The score review required the archive MSE check before new scores and per-season linkage coverage. Focused re-reviews verified the fixes and the canonical serialization correction. The fitted and scored raw rows stay in ignored data directories.

The final trial scored 786,200 regular possessions, 56,266 playoff possessions and 1,829 K0 player-seasons. Shrunk tracking passed the possession and linkage gates and materially beat unshrunk tracking for the 231 distinct low-minute players. The low-minute defense interval against box exceeded the +0.05 guardrail, so box stays the reference.

Local lint, format, and type checks passed. The integrated pytest suite reported 805 passed, three skipped and two existing NumPy warnings. The executable serialization and ordering fixes also cleared focused verification.
