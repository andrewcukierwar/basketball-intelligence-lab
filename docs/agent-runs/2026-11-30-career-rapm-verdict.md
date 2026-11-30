# Career RAPM empirical run for #220 and #230–#232

The run completed the registered career-window comparison on two exposed seasons using the approved local archive and reviewed fit-only and score-only checkpoints. The [aggregate results](../research/final-rapm-history-results.md) record the frozen decisions, provenance, uncertainty, resource use and verdict.

The preflights are stored under `data/processed/final_rapm_history/issue-230-preflight-v1`. The completed trial uses the adjacent private `issue-230-candidate-v1` directory. It contains the eight inner forecasts, `selection.json`, `outer/index.json` and its linked origin artifacts, and the separately scored aggregate receipts. Git contains only implementation, aggregate results and artifact pins.

## Reproduction order

Use one worker and the execution commits in the results report. Each function runs against the private data root on a clean checkout with the protocol checksum pinned. Use a new output path for a replay.

1. Run `final_history_run.fit_inner_block` for each of the eight ordered inner origins, carrying the prior receipt path and digest forward. Score the eight private forecasts from the separately reviewed `final_history_inner_score.score_inner_grid`.
2. Provide the selection receipt and SHA-256 to `final_history_outer.fit_outer_grid`. Capture the emitted index digest, which covers all 30 ordered forecasts and the successful opening replay.
3. Run `final_history_outer_score.score_possessions` against the independently checked outer index. Pass its pin to `final_history_player_score.score_players`, then pass the player receipt pin to `final_history_outer_games.score_games` and its receipt pin to `final_history_coverage.score_coverage`. The scorers accept the reviewed fit commit and carry forward the cumulative resource charge.

## Review and verification

Independent Terra review covered the executable fit, possession, player, game and coverage gates before their archive stages. The game review found a missing deadline check after freezing forecasts. Commit `a711238` checks the cumulative deadline after restoring the frozen predictions and immediately before opening the official outcomes. The exact fix cleared focused re-review. The fit index and chronological digests cleared separate review before the score run.

The archive score stages completed in order. The 418,479 regular possessions produced career-minus-W2 MSE of −1.435 and career-minus-matched-W5 MSE of −0.050. The preregistered breadth gate failed. The strict regular-season game and centered K0 guardrails passed. The 84-game strict playoff contrast was unfavorable and is preserved in the report. Dated age strata were unavailable. Searches used the frozen tuning results throughout.

[PR #234](https://github.com/andrewcukierwar/basketball-intelligence-lab/pull/234) connects the fit, score, and verdict issues. This candidate leaves #226's confirmation pathway available to other qualifying experiments.

Revalidated the integration against main `7e714e1`. Ruff lint and format, mypy for 107 source files, and pytest passed with 798 passed and three skipped. Pytest reported two NumPy warnings from the existing skill-bundle test.
